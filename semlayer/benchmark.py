"""The test questions, asked through MLflow. It keeps every run, so two of them can be put side by side, and every step
behind every answer, so a miss can be opened and followed.

The questions, the known answers and the checks stay here, in data/ and evaluate.py. MLflow keeps, counts and shows.
"""

import json
import os
import subprocess
import sys
from collections import Counter
from contextlib import nullcontext
from hashlib import sha256

from semlayer import config, evaluate
from semlayer.audit import steps
from semlayer.context.answer import answer, person
from semlayer.knowledge.store import system
from semlayer.packs import store
from semlayer.packs.envelope import fingerprint

HOME, ADDRESS = config.ROOT / ".mlflow", "http://127.0.0.1:5050"
SETTINGS = {
    "MLFLOW_EXPERIMENT_NAME": f"benchmark {config.FOLDER}".strip(),
    "MLFLOW_GENAI_EVAL_MAX_WORKERS": "4",
    "MLFLOW_GENAI_EVAL_PREDICT_RATE_LIMIT": "0",
    "MLFLOW_GENAI_EVAL_MAX_RETRIES": "0",
    "MLFLOW_GENAI_EVAL_SKIP_TRACE_VALIDATION": "true",  # it would ask the first question twice
}
OUTCOMES = {
    "right answer": "the known answer",
    "right to refuse": "there is not enough data, and it says so",
    "missed": "no answer, although all the data together has one",
    "wrong answer": "what must never happen",
}
STEPS = {  # the ones that can stop a question, in order, and their number in the scores
    "pick words": "1",
    "second look": "2",
    "pick words for a table": "2a",
    "second look at the table": "2b",
    "access": "3",
    "find the names": "4",
    "check": "5",
    "compare the readings": "6",
}
QUERY_STEPS = {  # the same for the other way, a query in words of the ontology
    "write the query": "1",
    "check the query": "2",
    "find the names": "4",
    "check": "5",
    "compare the readings": "6",
}


def screen():
    """MLflow's own page. On this machine only, with everything it keeps in one folder here."""
    HOME.mkdir(exist_ok=True)
    options = {
        "--host": "127.0.0.1",
        "--port": ADDRESS.rpartition(":")[2],
        "--workers": "1",
        "--backend-store-uri": f"sqlite:///{HOME}/mlflow.db",
        "--artifacts-destination": str(HOME / "files"),
    }
    command = [sys.executable, "-m", "mlflow", "server", *(part for option in options.items() for part in option)]
    subprocess.run(command, env=os.environ | steps.QUIET | {"MLFLOW_SERVER_ENABLE_JOB_EXECUTION": "false"})


# ---------- the checks ----------


def outcome(known, out):
    if evaluate.right(known, out):
        return "right answer" if out["status"] in evaluate.ANSWERED else "right to refuse"
    return "wrong answer" if evaluate.wrong_answers([{"answer": out, "right": False}]) else "missed"


def did_its_part(known, out):
    """For every step the question got to: did it do its part? If the answer was missed, the step that stopped it did not.

    Nothing stopped a wrong answer, so no step gets the blame. A person has to open it and look."""
    how, last = outcome(known, out), out["stopped_at"]
    if how == "wrong answer":
        return {}
    request = out.get("request") or {}
    if "query" in request:
        reached = [step for step in QUERY_STEPS if step != "compare the readings" or request.get("readings", 1) > 1]
        reached = reached[: reached.index(last) + 1] if last in reached else reached
        return {step: how != "missed" or step != last for step in reached}
    only_with = {"pick words for a table": "table", "second look at the table": "table", "compare the readings": "readings"}
    reached = [step for step in STEPS if step not in only_with or only_with[step] in request]
    reached = reached[: reached.index(last) + 1] if last else reached
    return {step: how != "missed" or step != last for step in reached}


def model_seconds(trace):
    """What the model took for one question. A recorded reply comes back at once, but its time is on record."""
    return round(sum(s.outputs["seconds"] for s in trace.search_spans(span_type=steps.MODEL) if s.outputs), 1)


def checks():
    from mlflow.entities import Feedback
    from mlflow.genai.scorers import scorer

    def each_step(outputs, expectations):
        done = did_its_part(expectations, outputs).items()
        return [Feedback(name=f"step {(STEPS | QUERY_STEPS)[step]}: {step}", value=ok) for step, ok in done]

    return [
        scorer(name="correct")(lambda outputs, expectations: evaluate.right(expectations, outputs)),
        scorer(name="model_seconds")(lambda trace: model_seconds(trace)),
        scorer(name="outcome")(lambda outputs, expectations: outcome(expectations, outputs)),
        scorer(name="step")(each_step),
        scorer(name="stopped_at")(lambda outputs: outputs["stopped_at"] or "answered"),
        scorer(name="stopped_because")(lambda outputs: outputs["stopped_because"]),
    ]


# ---------- one run ----------


def ask(question, who):
    """One question. An answer that breaks counts as wrong. MLflow would leave it out of the score."""
    try:
        return answer(question, person(who))
    except Exception as error:
        broken = {"text": f"{type(error).__name__}: {error}", "status": "error", "stopped_at": None, "stopped_because": None}
        return broken | {"rows": []}


def question_set(mlflow, questions):
    """The questions and their known answers, as MLflow keeps them. Its name holds a fingerprint of them, so two runs with
    the same name were asked the same."""
    ours = ("ask", "as", "group", "main", "also", "unseen")
    records = [
        {
            "inputs": {"question": q["ask"], "who": q.get("as")},
            "expectations": {k: v for k, v in q.items() if k not in ours},
            "tags": {"group": q["group"]},
        }
        for q in questions
    ]
    name = f"{config.WORKSPACE['domain']} {sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()[:8]}"
    known = mlflow.genai.datasets.search_datasets(filter_string=f"name = '{name}'")
    return known[0] if known else mlflow.genai.datasets.create_dataset(name=name).merge_records(records)


def benchmark(questions, name):
    """Returns how often each outcome came up."""
    mlflow = steps.keeper()
    mlflow.openai.autolog(disable=True)  # during a run it would keep every call to the model a second time, next to ours
    with system() as db:
        packs = {f"{kind} {id}": f"{p['version']} {fingerprint(p)[:12]}" for (kind, id), p in store.installed(db).items()}
    with mlflow.start_run(run_name=name, tags=packs):
        found = mlflow.genai.evaluate(data=question_set(mlflow, questions), predict_fn=ask, scorers=checks()).result_df
        counts = Counter(found["outcome/value"])
        mlflow.log_metrics({how.replace(" ", "_"): counts[how] for how in OUTCOMES})
    return counts


def main(gone=None, more=False):
    os.environ |= SETTINGS | {"MLFLOW_TRACKING_URI": os.getenv("MLFLOW_TRACKING_URI") or ADDRESS}
    if not steps.keeper():
        raise SystemExit("Start it first, in another window: uv run --group benchmark semlayer mlflow")
    changed, name = nullcontext(), "both sources" if len(config.WORKSPACE["source"]) == 2 else "as it is"
    if gone:
        changed, name = evaluate.without(gone), f"without {gone}"
    elif more:
        changed, name = evaluate.more_rows(), "with many more rows"
    if os.getenv("FLOW") == "query":
        name += ", with a query in words of the ontology"
    elif os.getenv("TABLES") == "off":
        name += ", one request for each question"
    with changed:
        counts = benchmark(evaluate.with_known(evaluate.wordings()), name)
    for how, says in OUTCOMES.items():
        print(f"{counts[how]:4}  {how}: {says}")
