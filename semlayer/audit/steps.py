"""The steps behind one question, or behind connecting a source, kept in MLflow so that a miss can be opened and followed to
the step that caused it.

Only this file and benchmark.py know MLflow. Nothing is kept unless MLFLOW_TRACKING_URI is set, and no answer ever
depends on it. The id of a question is always there: every row our own tables get for it has the same one, and so does
its trace.

The full text is kept, with the rows and pages the model was shown. That is fine for made-up data only.
"""

import os
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from urllib.request import urlopen
from uuid import uuid4

QUESTION = ContextVar("question", default=(None, None))  # its id, and MLflow if its steps are kept
MODEL, READ = "CHAT_MODEL", "TOOL"  # the two kinds of step that MLflow has charts for
READY = set()
QUIET = {  # nothing leaves this machine
    "MLFLOW_DISABLE_TELEMETRY": "true",  # it would report to its makers how it is used
    "MLFLOW_MODEL_CATALOG_URI": "",  # it would fetch a list of prices for every model it hears of
}


class Stop(Exception):
    """The question ends here, for a reason the person gets to hear. Nothing broke."""


def keeper():
    """MLflow, if it is switched on and works. If it does not, the question is answered all the same."""
    address = os.getenv("MLFLOW_TRACKING_URI")
    if not address:
        return None
    os.environ |= QUIET
    try:
        if address.startswith("http") and address not in READY:
            urlopen(f"{address}/health", timeout=1).close()
        import mlflow

        if address not in READY:
            mlflow.set_experiment(os.getenv("MLFLOW_EXPERIMENT_NAME", "questions"))
            READY.add(address)
    except Exception as reason:  # not running, not installed or broken: no answer may depend on it
        print(f"These steps are not kept. MLflow on {address}: {reason}")
        return None
    return mlflow


def this_question():
    """The id of the question that is being answered. None outside of one, such as during onboarding."""
    return QUESTION.get()[0]


def question(answer):
    """Around the function that answers: one id, and one trace that holds every step."""

    @wraps(answer)
    def asked(question, *who):
        id, mlflow = str(uuid4()), keeper()
        before = QUESTION.set((id, mlflow))
        try:
            with step("question", question=question):
                if mlflow:
                    mlflow.update_current_trace(client_request_id=id, request_preview=question)
                out = answer(question, *who) | {"id": id}
                note(**{k: out[k] for k in ("text", "status", "stopped_at", "stopped_because", "packs")})
                if mlflow:
                    tags = {k: out[k] for k in ("status", "stopped_at", "stopped_because") if out[k]}
                    mlflow.update_current_trace(tags=tags, user=out["actor"]["name"], response_preview=out["text"])
            return out
        finally:
            QUESTION.reset(before)

    return asked


def connecting(part):
    """Around one part of connecting a source: a trace of its own. A person answers in between, for minutes or days, so the
    parts are not one trace. They share a session, which is the id of the record they all work on."""

    def around(work):
        @wraps(work)
        def worked(*given, **more):
            about = next(x for x in given if isinstance(x, (str, dict)))  # the record, or before there is one the source's name
            source, mlflow = about if isinstance(about, str) else about["source"], keeper()

            def tie(record):
                if mlflow and isinstance(record, dict):
                    mlflow.update_current_trace(session_id=record.get("id"))

            before = QUESTION.set((None, mlflow))
            try:
                with step(part, source=source):
                    if mlflow:
                        mlflow.update_current_trace(tags={"source": source}, request_preview=f"{part}: {source}")
                    tie(about)
                    out = work(*given, **more)
                    tie(out)
                return out
            finally:
                QUESTION.reset(before)

        return worked

    return around


@contextmanager
def step(name, kind="CHAIN", **given):
    """One step, with what it was given. Also works as a decorator. A step inside a step hangs below it."""
    mlflow, stop = QUESTION.get()[1], None
    if not mlflow:
        yield
        return
    with mlflow.start_span(name, kind) as span:
        span.set_inputs(given)
        try:
            yield
        except Stop as reason:  # anything else that is raised marks the step as broken
            note(stopped=str(reason))
            stop = reason
    if stop:
        raise stop


def note(**facts):
    """What came out of the step that is running."""
    mlflow = QUESTION.get()[1]
    if mlflow and (span := mlflow.get_current_active_span()):
        span.set_outputs((span.outputs or {}) | facts)


def model_used(model, tokens_in, tokens_out, **facts):
    """Which model replied and what that took. A reply recorded before these were kept leaves them out."""
    note(model=model, tokens_in=tokens_in, tokens_out=tokens_out, **facts)
    mlflow = QUESTION.get()[1]
    if not mlflow or not (span := mlflow.get_current_active_span()):
        return
    used = {"input_tokens": tokens_in, "output_tokens": tokens_out}
    if tokens_in and tokens_out:
        used["total_tokens"] = tokens_in + tokens_out
    span.set_attribute("mlflow.chat.tokenUsage", {k: v for k, v in used.items() if v})
    if model:
        span.set_attribute("mlflow.llm.model", model)
    if cost := price(tokens_in, tokens_out):
        span.set_attribute("mlflow.llm.cost", cost)


def price(tokens_in, tokens_out):
    """In dollars, from LLM_PRICES: what a million tokens in and a million out cost, such as "0.20,0.80". Our own server has no
    price list, so without it there is no cost, rather than a guess."""
    if not os.getenv("LLM_PRICES") or not (tokens_in and tokens_out):
        return None
    try:
        each_in, each_out = (float(x) / 1_000_000 for x in os.environ["LLM_PRICES"].split(","))
    except ValueError:  # no answer may depend on it
        print("The cost is not kept. LLM_PRICES has to be two numbers, such as 0.20,0.80")
        return None
    cost = {"input_cost": tokens_in * each_in, "output_cost": tokens_out * each_out}
    return cost | {"total_cost": sum(cost.values())}
