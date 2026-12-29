"""Questions over both sources at once. The first tests ask every question in data/truth.json and data/questions.json."""

import pytest

from semlayer import config
from semlayer.benchmark import STEPS
from semlayer.connectors import connect
from semlayer.context.answer import ADMIN, answer, in_words, person, work
from semlayer.context.facts import World
from semlayer.context.sources import open_sources
from semlayer.evaluate import ANSWERED, run, without, wordings, wrong_answers
from semlayer.knowledge.store import system

ASK = "How many Skylark Mobile bills do we have?"
LATE = "Which bills are overdue today?"


@pytest.fixture
def ask(packs, domain):
    """A request in ontology words, straight to the code. No model."""

    def run(about, filters=(), give="count", measure=None, show=(), actor=ADMIN):
        request = {"why": "", "about": about, "give": give, "measure": measure, "show": list(show), "filters": list(filters)}
        return work(domain, packs, request | {"order_by": None, "order": None, "first": 0}, actor, config.today())

    return run


@pytest.fixture(scope="module")
def results(signed):
    return {(r["ask"], r.get("as")): r for r in run(wordings())}


@pytest.mark.parametrize("q", wordings(), ids=lambda q: q["ask"])
def test_question(results, q):
    r = results[q["ask"], q.get("as")]
    if "still_wrong" in q and not r["right"]:
        pytest.xfail(q["still_wrong"])
    assert r["right"], r["answer"]["text"]


def test_every_refusal_names_the_step_that_refused(results):
    for r in results.values():
        assert (r["answer"]["stopped_at"] in STEPS) == (r["answer"]["status"] not in ANSWERED), r["ask"]


# Nothing in the other source shows that something is missing here. The answer says which dates it covers.
UNNOTICED = {
    "paper-bills": {"What did Nimbus Fibernet bill us for December 2026?", "how much is the broadband bill for this month?"},
    "client-db": {
        "What did Nimbus Fibernet bill us for December 2026?",
        "How many bills has Skylark Mobile sent us?",
        "Number of bills from Skylark Mobile so far?",
        "How many bills do I have?",
        "what was the highest Skylark bill?",
        "how many bills are there for account 9118",
        "How many of the Kaveri Volt 0562 bills stayed under 1,000 rupees?",
    },
}


@pytest.mark.parametrize("gone", UNNOTICED)
def test_with_a_source_that_was_never_connected(signed, gone):
    """Where this began: with the payments out of reach every bill looked unpaid, and the sum looked fine."""
    with without(gone):
        wrong = wrong_answers(run(wordings()))
    assert {r["ask"] for r in wrong} <= UNNOTICED[gone], [(r["ask"], r["answer"]["text"]) for r in wrong]


def test_the_model_may_not_make_up_a_name(domain, named):
    from semlayer.context.ask import Unclear, value

    cls, word = named("company.name")
    f = {"word": f"{cls}.{word}", "test": "is", "value": "Skylark"}
    assert value(domain, cls, f, " what do we owe skylark ") == ("is", "Skylark")
    with pytest.raises(Unclear, match="does not write 'Skylark'"):
        value(domain, cls, f, " what do we owe nimbus ")


def test_25_bills_are_25_records_and_3_of_them_come_from_both_sources(packs, domain, named):
    cls, amount = named("bill.amount")
    sources, gaps = open_sources(domain, packs)
    records = World(domain, sources).load(cls, [amount])
    both = [r for r in records if len({p["source"] for p in r["#from"]}) == 2]
    assert (len(records), len(both), gaps) == (25, 3, [])
    assert [set(r["#differs"]) for r in both if r["#differs"]] == [{amount}]


def test_a_bill_typed_in_twice_counts_once(ask, named, owner):
    owner(
        "insert into inv_mst select 9999, conn_id, 'typed again', frm_dt, to_dt, due_dt, amt, curr, created_at from inv_mst where inv_id = 2001",
        "delete from inv_mst where inv_id = 9999",
    )
    cls, _ = named("bill.amount")
    out = ask(cls)
    assert out["total"] == "25"
    assert any("stored more than once in the same source" in n for n in out["notes"])


def test_a_renamed_column_pauses_its_words_and_nothing_else(signed, owner):
    owner("alter table inv_mst rename column due_dt to pay_until", "alter table inv_mst rename column pay_until to due_dt")
    assert answer(ASK)["status"] == "answered"
    late = answer(LATE)
    assert late["status"] == "not_enough" and not late["rows"]
    assert "nv_mst.due_dt is no longer in client-db" in late["text"]


def test_a_word_only_shown_can_be_missing_in_one_source(ask, named, owner):
    owner("alter table inv_mst rename column due_dt to pay_until", "alter table inv_mst rename column pay_until to due_dt")
    cls, due = named("bill.due")
    out = ask(cls, give="list", show=[due])
    assert out["status"] == "answered" and len(out["rows"]) == 25
    assert sum(r["shown"][due] == "unknown" for r in out["rows"]) == 11
    assert any("is not known for 11 of 25" in n for n in out["notes"]) and any("no longer in client-db" in g for g in out["gaps"])


def test_records_that_cannot_be_told_apart_are_not_counted(ask, named, owner):
    """Without the company's name the 3 bills that are in both sources would count twice."""
    owner("alter table vendors rename column vname to title", "alter table vendors rename column title to vname")
    out = ask(named("bill.amount")[0])
    assert out["status"] == "not_enough" and "total" not in out


@pytest.fixture
def down(monkeypatch):
    monkeypatch.setattr(config, "CLIENT_DB", "postgresql://client_reader:reader@127.0.0.1:1/client")


def test_a_source_that_is_down_is_not_a_source_without_records(ask, named, down):
    """The PDFs alone have 14 bills. That is a number, but not the answer."""
    out = ask(named("bill.amount")[0])
    assert out["status"] == "not_enough" and "total" not in out and not out["rows"]
    assert "client-db could not be read just now, and it holds" in out["text"]
    assert any("client-db could not be read" in g for g in out["gaps"])


def test_no_sum_when_the_payments_cannot_be_read(signed, down):
    """Every bill would look unpaid."""
    out = answer("How much is still due to Skylark Mobile?")
    assert out["status"] == "not_enough" and "total" not in out and not out["rows"]
    assert "payments" in out["text"]


def test_a_value_that_cannot_be_read_is_a_gap(signed, owner):
    """Someone changes the amounts to free text, and one of them is no longer a number."""
    owner(
        "alter table inv_mst alter amt type text; update inv_mst set amt = 'ask Anita' where inv_id = 2006",
        "update inv_mst set amt = '589.00' where inv_id = 2006; alter table inv_mst alter amt type numeric(10,2) using amt::numeric",
    )
    out = answer("How much is still due to Skylark Mobile?")
    assert "total" not in out
    assert any("1 value in client-db could not be read" in g for g in out["gaps"])


def test_the_full_account_number_never_leaves_the_clients_database(ask, named):
    cls, word = named("account.number")
    out = ask(cls, give="list", show=[word])
    assert out["rows"] and all(len(r["raw"][word]) == 4 for r in out["rows"])
    assert all("regexp_replace" in q["sql"] for q in out["sql"] if q["class"] == cls)


def test_the_client_database_is_only_read(signed):
    for sql in ("delete from txn", "update inv_mst set amt = 0", "create table x (id int)"):
        with pytest.raises(Exception, match="read-only transaction|permission denied"):
            connect("client-db").run(sql)


def test_a_value_is_never_part_of_the_sql(ask, named):
    cls, word = named("company.name")
    out = ask(cls, [(word, "is", "x'; drop table vendors; --")])
    assert out["status"] == "not_enough"
    assert connect("client-db").run("select count(*) n from vendors")[0]["n"] == 6
    assert all("drop" not in q["sql"] for q in out["sql"])


def test_a_member_sees_only_what_leads_to_them(ask, named):
    cls, amount = named("bill.amount")
    out = ask(cls, give="list", show=[amount], actor=person("Leela Rao"))
    assert len(out["rows"]) == 6
    assert all("Tulsi Gas" in r["name"] or "0562" in r["name"] for r in out["rows"])


def test_a_member_learns_that_a_bill_is_paid_but_not_by_whom(domain, ask, named):
    cls, _ = named("bill.amount")
    metric = next(iter(domain.metrics))
    out = ask(cls, give="list", show=[metric], actor=person("Leela Rao"))
    says = [x["says"] for r in out["rows"] for x in r["linked"]]
    assert any("may not open" in s for s in says) and not any("Anita" in s or "Vikram" in s for s in says)
    everyone = [x["says"] for r in ask(cls, give="list", show=[metric])["rows"] for x in r["linked"]]
    assert any("Anita" in s for s in everyone)


def test_a_bill_nobody_paid_says_so(domain, ask, named):
    """ "On which day was it paid?" got the bill with all of it still open, and not a word about a payment."""
    cls, amount = named("bill.amount")
    metric, payment = next(iter(domain.metrics)), named("payment.amount")[0].lower()
    rows = ask(cls, give="list", show=[amount, metric])["rows"]
    never = [r for r in rows if r["raw"][metric] == r["raw"][amount]]
    assert 0 < len(never) < len(rows) and never == [r for r in rows if r["without"]]
    assert all([*in_words(r)][-1] == f"  no {payment} found" for r in never)
    assert not any(r["without"] for r in ask(cls, give="list", show=[amount])["rows"])  # nobody looked for one


def test_every_answer_leaves_a_receipt_with_the_versions_it_leans_on(signed, packs):
    from semlayer.packs.envelope import fingerprint

    answer(ASK)
    with system() as db:
        r = db.execute("select question, packs from decision_receipts order by id desc limit 1").fetchone()
        read = db.execute("select actor, class, words from fact_reads order by id desc limit 1").fetchone()
    assert r["question"] == ASK and set(r["packs"].values()) == {fingerprint(p) for p in packs.values()}
    assert read["actor"] == "Admin" and read["words"]


def test_units_and_currencies_are_not_mixed(domain, named):
    from semlayer.context.answer import total, writer

    cls, amount = named("bill.amount")
    rows = [{"name": n, "either": {}, "raw": {"used": v, "used#unit": u}} for n, v, u in [("a", 2, "kWh"), ("b", 3, "SCM")]]
    out = total(cls, "used", rows, "", "", writer(domain, cls, "used"))
    assert out["status"] == "units" and "total" not in out and "3 SCM, 2 kWh" in out["text"]
    rows = [{"name": n, "either": {}, "raw": {amount: v, f"{amount}#unit": u}} for n, v, u in [("a", 2, "INR"), ("b", 3, "CHF")]]
    out = total(cls, amount, rows, "", "", writer(domain, cls, amount))
    assert out["status"] == "units" and "CHF 3.00, ₹2.00" in out["text"]
