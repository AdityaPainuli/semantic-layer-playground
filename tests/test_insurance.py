"""The second workspace: a public insurance set, with questions and queries that somebody else wrote.

A stand-in plays the model here, so this shows what the code can do with the set. One is careful, one is useless and leaves
all the work to the reviewer. What the real model makes of it is in insurance/results."""

import copy
import json
import os
import re
import tomllib
from datetime import date, datetime
from decimal import Decimal

import psycopg
import pytest

from semlayer import benchmark, config, evaluate
from semlayer.cli import onboard
from semlayer.context import ask
from semlayer.knowledge import store as knowledge
from semlayer.onboarding import flow, suggest
from semlayer.onboarding.simulated import Admin
from semlayer.packs.domain import Domain
from semlayer.values import pascal, snake

SERVER, HOME = "127.0.0.1:55440", config.ROOT / "insurance"
TRUTH = json.loads((HOME / "data" / "truth.json").read_text())
NONE = suggest.NONE


# ---------- two stand-ins for the model ----------


def careful(job, prompt, schema, data_class="internal", think=True):
    """Gets everything right that can be read off the tables. A row number is a row number, as any model would say."""
    asked = schema["properties"]
    if job == "tables":
        return {
            t: {"why": "", "one_row_is": f"one {TRUTH['tables'][t]}", "class": pascal(TRUTH["tables"][t]), "keep": True}
            for t in asked
        }
    if job == "columns":
        table = re.match(r'One row of the table "(\w+)"', prompt)[1]
        return {c: column(f"{table}.{c}", "codes" in asked[c]["properties"]) for c in asked}
    if job == "links":
        return {at: {"why": "", "target": TRUTH["links"].get(at, NONE)} for at in asked}
    if job == "keys":
        good = [{snake(m.split(".")[-1]) for m in key} for keys in TRUTH["unique"].values() for key in keys]
        options = {cls: asked[cls]["properties"]["key"]["enum"] for cls in asked}
        return {
            cls: {"why": "", "key": next((k for k in some if set(k.split(" + ")) in good), some[0])}
            for cls, some in options.items()
        }
    return no_rule(asked)


def column(at, has_codes):
    meaning, codes = TRUTH["columns"][at], {"codes": {}} if has_codes else {}
    nothing = {"why": "", "word": "", "type": NONE, "meaning": ""} | codes
    if meaning in ("row", "skip") or meaning.endswith("row number"):
        return nothing | {"role": "skip" if meaning == "skip" else "row_id"}
    if at == "premium.policy_amount_identifier":  # the real model gave this link the name of its own table
        return nothing | {"role": "link", "word": "premium"}
    if meaning == "link":
        return nothing | {"role": "link", "word": snake(TRUTH["tables"][TRUTH["links"][at].split(".")[0]])}
    kind = TRUTH["types"].get(meaning, [f"{meaning.rpartition('.')[2]} of a period"])[0]
    word = snake(meaning.split(".")[1])
    known = {"codes": {c: said[0] for c, said in TRUTH["codes"].get(at, {}).items()}} if has_codes else {}
    return nothing | {"role": "fact", "word": word, "type": kind, "meaning": f"The {word}."} | known


def useless(job, prompt, schema, data_class="internal", think=True):
    """Every table is a thing without a name, and no column means anything."""
    asked = schema["properties"]
    if job == "tables":
        return {t: {"why": "", "one_row_is": "a row", "class": "", "keep": True} for t in asked}
    if job == "columns":
        nothing = {"why": "", "role": "skip", "word": "", "type": NONE, "meaning": ""}
        return {c: nothing | ({"codes": {}} if "codes" in asked[c]["properties"] else {}) for c in asked}
    if job == "keys":
        return {cls: {"why": "", "key": asked[cls]["properties"]["key"]["enum"][-1]} for cls in asked}
    return no_rule(asked)


def no_rule(asked):
    """No column is missing a link here, but the form for it has no place to say so."""
    first, second, *_ = asked["left"]["enum"]
    pair = {"left": NONE, "right": NONE}
    said = {"left": first, "right": second, "reference": pair, "agree": [], "amount": pair, "in_parts": False}
    return dict.fromkeys(asked, "") | said | {"left_date": NONE, "right_date": NONE}


# ---------- the right form for each question that has one, by meaning ----------

AMOUNT = ["claim amount > claim > claim.number", "claim amount > claim amount.amount"]
PREMIUM = "policy amount > policy > policy.number"
WHO = ["policy > policy.number", "party role.party id"]
FORMS = {
    "How many claims do we have?": ("claim", None, {}),
    "How many policies do we have?": ("policy", None, {}),
    "Return all the claims by claim number that were closed in 2019": ("claim", ["claim.number"], {"claim.close date": 2019}),
    "Return all the claims we have by claim number, open date and close date?": (
        "claim",
        ["claim.number", "claim.open date", "claim.close date"],
        {},
    ),
    "Return all the policies and the agents that sold them by policy number and agent id": (
        "party role",
        WHO,
        {"party role.role": "agent"},
    ),
    "Return all the policies and their policy holder by id": ("party role", WHO, {"party role.role": "policy holder"}),
    "Return all the policies we have by policy number, effective date and expiration date?": (
        "policy",
        ["policy.number", "policy.term"],
        {},
    ),
    "What are all our policies that have a claim associated to them by policy and claim number?": (
        "claim coverage",
        ["coverage > policy > policy.number", "claim > claim.number"],
        {},
    ),
    "What are the expense payment amount of all claims by claim number?": ("expense payment", AMOUNT, {}),
    "What are the expense reserve amount of all claims by claim number?": ("expense reserve", AMOUNT, {}),
    "What are the loss payment amount of all claims by claim number?": ("loss payment", AMOUNT, {}),
    "What are the loss reserve amount of all claims by claim number?": ("loss reserve", AMOUNT, {}),
    "What is the premium amount of all policies by policy number, coverage effective date and coverage expiration date": (
        "premium",
        [PREMIUM, "policy amount > coverage > coverage.term", "policy amount > policy amount.amount"],
        {},
    ),
    "What is the premium amount of all policies by policy number?": (
        "premium",
        [PREMIUM, "policy amount > policy amount.amount"],
        {},
    ),
}


def fills_in(packs, forms):
    """A model that puts every question in the right form, in the words of this ontology."""
    domain, known = Domain(packs["domain"]), Admin({(p["kind"], p["id"]): p for p in packs.values()}).words()
    mapping = packs["document_model"]["body"]
    classes = {TRUTH["tables"][t["from"]]: mapping["records"][a]["class"] for a, t in mapping["tables"].items()}

    def word(kind, chain):
        at, out = classes[kind], [classes[kind]]
        for meaning in chain.split(" > "):
            out.append(next(w for (cls, w), means in known.items() if cls == at and means == meaning))
            at = domain.refs(at).get(out[-1])
        return ".".join(out)

    def test(kind, chain, value):
        if isinstance(value, int):
            return {"word": word(kind, chain), "test": "within", "first_day": f"{value}-01-01", "last_day": f"{value}-12-31"}
        return {"word": word(kind, chain), "test": "is", "value": value}

    def reply(job, prompt, schema, data_class="internal", think=True):
        if job == "question":
            kind, show, filters = forms[re.search(r"(?m)^Question: (.*)$", prompt)[1]]
            request = {"about": classes[kind], "give": "count" if show is None else "list", "measure": NONE, "first": 0}
            request |= {"show": [word(kind, s) for s in show or []], "order_by": NONE, "order": NONE}
            return {"why": "", "request": request | {"filters": [test(kind, *f) for f in filters.items()]}}
        parts = {"meant": ask.SAME, "shown": ask.WANTED}
        looks = {
            p: dict.fromkeys(schema["properties"][p]["properties"], ok) for p, ok in parts.items() if p in schema["properties"]
        }
        return {"left_out": []} | looks

    return reply


# ---------- the tests ----------


@pytest.fixture(scope="module", params=[careful, useless], ids=["careful", "useless"])
def insurance(request):
    """The insurance workspace, onboarded in databases of its own: (record, gates, {kind: pack})."""
    names = [f"test_insurance_{which}_{os.getpid()}" for which in ("system", "client")]
    try:
        with pytest.MonkeyPatch.context() as m:
            m.setattr(config, "HOME", HOME)
            m.setattr(config, "WORKSPACE", tomllib.loads((HOME / "workspace.toml").read_text()))
            m.setattr(config, "SYSTEM_DB", f"postgresql://postgres:postgres@{SERVER}/{names[0]}")
            m.setattr(config, "CLIENT_DB", f"postgresql://client_reader:reader@{SERVER}/{names[1]}")
            m.setattr(config, "CLIENT_DB_OWNER", f"postgresql://postgres:postgres@{SERVER}/{names[1]}")
            m.setattr(suggest, "ask", request.param)
            knowledge.setup()
            record, gates, packs = onboard("insurance-db", lambda text: None)
            yield record, gates, {p["kind"]: p for p in packs}
    finally:  # also when the onboarding breaks
        with psycopg.connect(f"postgresql://postgres:postgres@{SERVER}/postgres", autocommit=True) as db:
            for name in names:
                db.execute(f"drop database if exists {name} with (force)")


def questions(group):
    return [q for q in evaluate.wordings() if q["group"] == group]


def missed(results):
    return [(r["ask"], r["answer"]["text"]) for r in results if not r["right"]]


def test_whatever_the_model_suggests_the_reviewer_can_put_it_right(insurance):
    record, gates, _ = insurance
    assert all(g["ok"] for g in gates)
    found = Admin({}).compared(record)
    assert len(found) == 28
    assert [word for word, _, there in found if not there] == ["premiumAmountMonthly"]  # a calculation, no column has it


def test_every_column_behind_a_word_of_theirs_is_in_the_signed_mapping(insurance):
    mapping, mapped = insurance[2]["document_model"]["body"], set()
    for alias, t in mapping["tables"].items():
        links = mapping["records"][alias]["links"].values()
        columns = [c for part in [*t["columns"].values(), *(link["on"] for link in links)] for c in part]
        mapped |= {f"{t['from']}.{c}" for c in columns}
    assert {c for columns in TRUTH["theirs"].values() for c in columns} <= mapped


def test_the_model_only_gets_credit_for_what_it_suggested_itself(insurance, request):
    by_itself = sum(suggested for _, suggested, _ in Admin({}).compared(insurance[0]))
    assert by_itself == {"careful": 27, "useless": 0}[request.node.callspec.id]


def test_an_answer_can_open_up_another_question(insurance):
    record, at = copy.deepcopy(insurance[0]), "claim.insurable_object_identifier"  # no model gave it a word
    key = next(d for d in record["decisions"] if d["id"].startswith("key:") and d["table"] == "claim")
    options = lambda: sorted(key["options"])  # noqa: E731
    before = options()

    def say(**answer):
        record["answers"][f"column:{at}"] = answer
        flow.follow_ups(record)
        return next((d for d in record["decisions"] if d["id"] == f"link:{at}"), None)

    asked = say(role="link", word="object")
    assert "policy.policy_identifier" in asked["options"] and "premium.policy_amount_identifier" not in asked["options"]
    gates, _ = flow.check(record, {})
    assert [g["gate"] for g in gates if not g["ok"]] == ["Every question is answered"]
    fact = {"role": "fact", "type": "string", "part": None, "meaning": ""}
    assert say(**fact, word="object") is None and options() == sorted([*before, ["object"]])
    assert say(**fact, word="thing") is None and options() == sorted([*before, ["thing"]])
    assert say(role="skip") is None and options() == before


def test_what_fits_the_form_is_answered_as_their_own_queries_say(insurance, monkeypatch):
    monkeypatch.setattr(ask, "ask", fills_in(insurance[2], FORMS))
    asked = questions("fits")
    assert {q["ask"] for q in asked} == set(FORMS)
    assert not missed(evaluate.run(evaluate.with_known(asked)))
    with evaluate.more_rows():
        assert not missed(evaluate.run(evaluate.with_known(asked)))


def test_an_answer_that_is_right_by_luck_shows_with_more_rows(insurance, monkeypatch):
    """Both claims of the set were closed in 2019. Forget the year, and the answer is still right."""
    (asked,) = [q for q in questions("fits") if "closed in 2019" in q["ask"]]
    monkeypatch.setattr(ask, "ask", fills_in(insurance[2], {asked["ask"]: ("claim", ["claim.number"], {})}))
    assert not missed(evaluate.run(evaluate.with_known([asked])))
    with evaluate.more_rows():
        results = evaluate.run(evaluate.with_known([asked]))
        assert missed(results) and evaluate.wrong_answers(results)


def test_a_table_scores_the_same_in_mlflow(insurance, monkeypatch, tmp_path):
    pytest.importorskip("mlflow", reason="it comes with: uv sync --group benchmark")
    here = benchmark.SETTINGS | {"MLFLOW_TRACKING_URI": f"sqlite:///{tmp_path}/mlflow.db"}
    monkeypatch.setattr(benchmark.os, "environ", benchmark.os.environ | here)
    monkeypatch.setattr(ask, "ask", fills_in(insurance[2], FORMS))
    counts = benchmark.benchmark(evaluate.with_known(questions("fits")), "what fits")
    assert counts["right answer"] == sum(counts.values()) == 14


def test_every_group_is_there_and_every_known_answer_comes_from_their_query(insurance):
    groups = {name: questions(name) for name in ("fits", "in one row", "per thing", "worked out")}
    assert [len(some) for some in groups.values()] == [14, 11, 13, 6]
    for q in evaluate.with_known([q for some in groups.values() for q in some]):
        assert q.get("total") or q["table"]


def test_rows_are_the_same_in_any_order_but_not_with_a_column_or_a_row_less():
    rows = lambda *some: [dict(zip("abc", row, strict=False)) for row in some]  # noqa: E731
    known = [["12312701", "1000"], ["12312702", "1000"]]
    assert evaluate.same_rows(known, rows(["12312702", 1000.0], ["12312701", Decimal("1000.00")]))
    assert evaluate.same_rows(known, rows([1000, "12312701", "Fire"], [1000, "12312702", "Flood"]))
    assert not evaluate.same_rows(known, rows(["12312701", 1000]))
    assert not evaluate.same_rows(known, rows(["12312701", 1000], ["12312701", 1000]))
    assert not evaluate.same_rows(known, rows(["12312701"], ["12312702"]))
    assert not evaluate.same_rows(known, rows(["12312701", 1000], ["12312702", 1000], ["12312703", 1000]))
    assert not evaluate.same_rows(known, [])
    assert not evaluate.same_rows([["1", "1"]], rows([1]))  # two equal columns are not one


def test_the_right_values_next_to_the_wrong_ones_are_not_the_same_rows():
    known = [["12312701", "1000"], ["12312702", "2000"]]
    assert not evaluate.same_rows(known, [{"claim": "12312701", "amount": 2000}, {"claim": "12312702", "amount": 1000}])


def test_a_period_counts_as_its_two_days():
    first, last = date(2018, 1, 1), date(2020, 12, 31)
    known = evaluate.known([("31003000336", datetime(2018, 1, 1), datetime(2020, 12, 31))])["table"]
    assert evaluate.same_rows(known, [{"policy": "31003000336", "term": (first, last)}])
    assert evaluate.same_rows(known, [{"policy": "31003000336", "from": first, "to": last}])
    assert not evaluate.same_rows(known, [{"policy": "31003000336", "term": (first, date(2019, 12, 31))}])
