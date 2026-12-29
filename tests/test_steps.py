"""The steps behind a question: one id in our own tables and in MLflow, and a refusal that names its step.

The tests with MLflow use a file of their own, no server. They are skipped if it is not installed."""

import json
import sys

import pytest

from semlayer import benchmark
from semlayer.audit import steps
from semlayer.benchmark import STEPS
from semlayer.connectors import connect
from semlayer.context import twice
from semlayer.context.answer import answer, person
from semlayer.context.facts import World
from semlayer.evaluate import run, wordings, wrong_answers
from semlayer.governance import policy
from semlayer.knowledge.store import system
from semlayer.models import router
from semlayer.onboarding import flow

ASK = "How much is still due to Skylark Mobile?"
OURS = ("model_runs", "fact_reads", "decision_receipts")
WHO = {q["ask"]: q.get("as") for q in wordings()}


def kept(id):
    with system() as db:
        return [db.execute(f"select * from {table} where question_id = %s", [id]).fetchall() for table in OURS]


def test_one_id_ties_everything_about_a_question_together(signed):
    out, again = answer(ASK), answer(ASK)
    assert out["id"] != again["id"]
    models, reads, (receipt,) = kept(out["id"])
    assert [r["job"] for r in models] == ["question", "look"] and len(reads) == 1
    assert receipt["question"] == ASK and receipt["answer"]["stopped_at"] is None


def test_onboarding_is_not_part_of_a_question(signed):
    with system() as db:
        jobs = db.execute("select distinct job from model_runs where question_id is null").fetchall()
    assert jobs and not {r["job"] for r in jobs} & {"question", "look", "twice"}


@pytest.mark.parametrize("address", ["http://127.0.0.1:9", "sqlite:///not-installed.db"])
def test_an_answer_does_not_need_mlflow(signed, monkeypatch, capsys, address):
    without = answer(ASK)
    monkeypatch.setitem(sys.modules, "mlflow", None)  # as if it was never installed
    monkeypatch.setenv("MLFLOW_TRACKING_URI", address)
    out = answer(ASK)
    assert out["text"] == without["text"] and "These steps are not kept" in capsys.readouterr().out


def test_a_missed_answer_is_down_to_the_step_that_stopped_it():
    known, no = {"total": "5"}, {"status": "not_enough", "stopped_at": "second look", "rows": []}
    assert benchmark.outcome(known, no) == "missed"
    assert benchmark.did_its_part(known, no) == {"pick words": True, "second look": False}
    assert benchmark.outcome({"refuse": ""}, no) == "right to refuse"
    assert benchmark.did_its_part({"refuse": ""}, no) == {"pick words": True, "second look": True}
    no |= {"stopped_at": "second look at the table", "request": {"table": "one row for each member"}}
    assert benchmark.did_its_part(known, no) == dict.fromkeys([*STEPS][:3], True) | {"second look at the table": False}
    no |= {"stopped_at": "compare the readings", "request": {"table": "one row for each member", "readings": 3}}
    assert benchmark.did_its_part(known, no) == dict.fromkeys(STEPS, True) | {"compare the readings": False}


def test_the_query_way_has_steps_of_its_own():
    no = {"status": "not_enough", "stopped_at": "check", "rows": [], "request": {"query": "", "readings": 1}}
    wrote = {"write the query": True, "check the query": True, "find the names": True}
    assert benchmark.did_its_part({"total": "5"}, no) == wrote | {"check": False}
    no |= {"stopped_at": None, "request": {"query": "", "readings": 2}}
    assert benchmark.did_its_part({"refuse": ""}, no) == wrote | {"check": True, "compare the readings": True}


def test_an_answer_that_breaks_counts_as_wrong(monkeypatch):
    def fail(*_):
        raise RuntimeError("no such table")

    monkeypatch.setattr(benchmark, "answer", fail)
    out = benchmark.ask(ASK, None)
    for known in ({"total": "5"}, {"refuse": ""}):
        assert benchmark.outcome(known, out) == "wrong answer" and benchmark.did_its_part(known, out) == {}


# ---------- with MLflow ----------


@pytest.fixture(scope="module")
def mlflow(signed, tmp_path_factory):
    found = pytest.importorskip("mlflow", reason="it comes with: uv sync --group benchmark")
    with pytest.MonkeyPatch.context() as m:
        folder = tmp_path_factory.mktemp("mlflow")
        m.chdir(folder)  # it puts its files next to whoever runs it
        m.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{folder}/mlflow.db")
        yield found


@pytest.fixture
def look_inside(mlflow):
    """Asks, and returns the answer, its trace and the steps as (depth, name, step)."""

    def ask(question):
        out = answer(question, person(WHO[question]))
        trace = mlflow.get_trace(mlflow.get_last_active_trace_id(), flush=True)
        spans = sorted(trace.data.spans, key=lambda s: s.start_time_ns)

        def below(parent, depth=0):
            for s in spans:
                if s.parent_id == parent:
                    yield depth, s.name, s
                    yield from below(s.span_id, depth + 1)

        return out, trace, list(below(None))

    return ask


def test_a_trace_holds_every_step(look_inside):
    out, trace, tree = look_inside(ASK)
    assert trace.info.client_request_id == out["id"] and trace.info.request_preview == ASK
    main = [name for depth, name, _ in tree if depth == 1]
    assert main == ["pick words", "access", "open the sources", "find the names", "read and combine", "check"]
    reads = [s for _, name, s in tree if name.startswith("read ") and s.span_type == steps.READ]
    assert [s.inputs["sql"] for s in reads] == [q["sql"] for q in out["sql"]]
    assert [s.outputs["rows"] for s in reads] == [q["rows"] for q in out["sql"]]


def test_readings_at_the_same_time_stay_with_their_question(mlflow, monkeypatch):
    monkeypatch.setenv("READINGS", "3")

    @steps.question
    def two(question):
        def reading(turn):
            with steps.step("a reading", turn=turn), steps.step("pick words for a table"):
                steps.note(id=steps.this_question())
            return {"status": "answered", "rows": [], "total": "5"}

        rest = {"text": "5", "stopped_at": None, "stopped_because": None, "packs": {}, "actor": {"name": "Admin"}}
        return twice.agreed(reading)[0] | rest

    id = two("How many?")["id"]
    spans = mlflow.get_trace(mlflow.get_last_active_trace_id(), flush=True).data.spans
    name = {s.span_id: s.name for s in spans}
    assert sorted((name.get(s.parent_id), s.name) for s in spans if s.parent_id) == [
        *[("a reading", "pick words for a table")] * 2,
        *[("question", "a reading")] * 2,
    ]
    assert {s.outputs["id"] for s in spans if s.name == "pick words for a table"} == {id}


STOPPED = {
    "pick words": "WHO PAYS IN CASH IN THIS FAMILY",
    "second look": "Which of Leela's bills did Anita pay?",
    "find the names": "1907 is how the number ends. Since September 2026, did any bill go above 1,000 rupees?",
    "check": "How much gas did Leela Rao use from September to November 2026?",
}


@pytest.mark.parametrize("where", STOPPED)
def test_a_refusal_ends_at_the_step_that_refused(look_inside, where):
    out, trace, tree = look_inside(STOPPED[where])
    assert out["stopped_at"] == where == trace.info.tags["stopped_at"]
    order = [*STEPS]
    names, later = {name for _, name, _ in tree}, {*order[order.index(where) + 1 :]}
    assert where in names and not names & later - {"second look"}  # the first of two tries may have got that far
    assert {s.status.status_code.value for *_, s in tree} == {"OK"}  # no answer is not a failure


def test_a_question_nobody_may_ask_ends_at_access(look_inside, monkeypatch):
    def deny(*_):
        raise policy.Denied("member may not read this")

    monkeypatch.setattr(policy, "scope", deny)
    out, _, tree = look_inside(next(ask for ask, who in WHO.items() if who))
    *_, (_, name, last) = tree
    assert (out["stopped_at"], name, last.outputs) == ("access", "access", {"stopped": "member may not read this"})


def test_a_source_that_is_down_is_a_failure(look_inside, monkeypatch):
    once = World.once

    def down(self, source, cls, *query):
        def fail(*_):
            raise OSError("connection refused")

        if source.id == "client-db":
            source.run = fail
        return once(self, source, cls, *query)

    monkeypatch.setattr(World, "once", down)
    out, trace, tree = look_inside(ASK)
    assert out["status"] == "not_enough" and trace.info.state == "OK"
    broken = {name for _, name, s in tree if s.status.status_code.value == "ERROR"}
    assert broken == {"read client-db"}


def test_a_model_call_shows_which_model_and_what_it_took(mlflow, monkeypatch, tmp_path):
    monkeypatch.setattr(router.config, "RECORDINGS", tmp_path)
    monkeypatch.setattr(router, "send", lambda *_: ('{"a": "yes"}', 5, 90))
    for name, value in {"LLM_API_KEY": "x", "LLM_MODEL": "qwen", "LLM_PRICES": "1,10"}.items():
        monkeypatch.setenv(name, value)

    @steps.connecting("a try")
    def one_call(source):
        router.ask("a job", "hello", router.shape({"a": router.TEXT}))

    for _ in ("new", "recorded"):
        one_call("client-db")
        info = mlflow.get_trace(mlflow.get_last_active_trace_id(), flush=True)
        (call,) = info.search_spans(span_type=steps.MODEL)
        assert call.model_name == "qwen" and call.llm_cost["total_cost"] == pytest.approx(0.00014)
        assert info.info.token_usage == {"input_tokens": 90, "output_tokens": 5, "total_tokens": 95}
    with system() as db:
        row = db.execute("select model, tokens_in, tokens_out from model_runs order by id desc limit 1").fetchone()
    assert [*row.values()] == ["qwen", 90, 5]


def test_no_price_means_no_cost(monkeypatch):
    assert steps.price(90, 5) is None
    monkeypatch.setenv("LLM_PRICES", "1,10")
    assert steps.price(None, 5) is None  # a reply recorded before the tokens in were kept
    monkeypatch.setenv("LLM_PRICES", "cheap")
    assert steps.price(90, 5) is None


@pytest.mark.parametrize(("name", "stops"), [("client-db", ["name", "link"]), ("paper-bills", ["name", "compare"])])
def test_connecting_a_source_is_kept_part_by_part(mlflow, signed, name, stops):
    installed = {}
    if name == "paper-bills":  # as Postgres gives them back. It has an order of its own, and the recorded reply is found by it
        with system() as db:
            for p in signed["client-db"][2]:
                back = db.execute("select %s::jsonb as pack", [json.dumps(p)]).fetchone()
                installed[(p["kind"], p["id"])] = back["pack"]
    seen = []

    def last():
        trace = mlflow.get_trace(mlflow.get_last_active_trace_id(), flush=True)
        seen.append((trace.data.spans[0].name, trace.info.trace_metadata["mlflow.trace.session"], trace.info.tags["source"]))
        return trace

    record = flow.start(name)
    last()
    flow.suggestions(record, installed)
    trace = last()
    root, *rest = trace.data.spans
    assert [s.name for s in rest if s.parent_id == root.span_id] == stops
    named = next(s for s in rest if s.name == "name")
    calls = trace.search_spans(span_type=steps.MODEL)
    assert len(calls) > 1 and {s.parent_id for s in calls} <= {s.span_id for s in rest}  # also those sent side by side
    assert named.outputs["found"] and root.outputs["suggestions"] == len(record["decisions"])
    gates, _ = flow.check(record, installed)
    assert last().data.spans[0].outputs["gates"] == gates
    assert seen == [(part, record["id"], name) for part in ("read the source", "suggest", "check")]


def test_a_source_that_cannot_be_read_shows_up_as_a_failure(mlflow, monkeypatch):
    def fail(*_):
        raise OSError("connection refused")

    monkeypatch.setattr(type(connect("client-db")), "profile", fail)
    with pytest.raises(OSError):
        flow.start("client-db")
    trace = mlflow.get_trace(mlflow.get_last_active_trace_id(), flush=True)
    assert trace.info.state == "ERROR" and trace.info.tags["source"] == "client-db"


def test_a_run_counts_the_same_as_ours(mlflow, monkeypatch):
    monkeypatch.setattr(benchmark.os, "environ", benchmark.os.environ | benchmark.SETTINGS)
    some = [q for q in wordings() if q["group"] == "who"]
    ours = run(some)
    counts = benchmark.benchmark(some, "a few")
    assert counts["right answer"] + counts["right to refuse"] == sum(r["right"] for r in ours)
    assert counts["wrong answer"] == len(wrong_answers(ours)) and sum(counts.values()) == len(some)
