"""The query way on the bills: two sources, an approved rule, and people who may not see everything. The queries are written
by hand, see test_query.py."""

import pytest
from fastapi.testclient import TestClient

from semlayer.context.answer import answer, person
from semlayer.query import write
from semlayer.web.app import app
from tests.test_query import query


@pytest.fixture
def ask(signed, monkeypatch):
    monkeypatch.setenv("READINGS", "1")

    def asked(sql, who=None, page=False):
        monkeypatch.setattr(write, "ask_model", lambda *a, **k: query(sql))
        if page:
            return TestClient(app).post("/api/ask", json={"question": "as written", "way": "query"}).json()
        return answer("as written", person(who), "query")

    return asked


OPEN = """select sum(i.open_amount) as open from invoice i join connection c on c.id = i.connection_id
    join vendor v on v.id = c.vendor_id where v.vendor_name = '{}'"""


def test_the_rule_and_both_sources_are_behind_a_number(ask):
    out = ask(OPEN.format("Skylark"))
    assert (out["status"], out["total"]) == ("answered", "1041.50")
    assert out["notes"][0] == "'Skylark' was read as Skylark Mobile"
    assert {"client-db", "paper-bills"} <= {s for p in out["places"] for s, v in p["sources"].items() if v}


def test_sources_that_disagree_give_no_number(ask):
    out = ask(OPEN.format("Nimbus Fibernet"))
    assert out["status"] == "not_enough" and "total" not in out
    assert "disagree" in out["text"]


def test_a_person_only_counts_what_leads_to_them(ask):
    sql = "select count(*) as n from invoice"
    everybody, one = ask(sql), ask(sql, "Leela Rao")
    assert 0 < int(one["total"]) < int(everybody["total"]) == 25
    assert one["scope"] == "only what leads to Leela Rao"


def test_a_name_that_a_person_may_not_see_is_not_given_away(ask):
    out = ask(
        "select count(*) as n from payment p join member m on m.id = p.member_id where m.full_name = 'Anita Rao'", "Leela Rao"
    )
    assert out["status"] in ("not_enough", "cannot") and "total" not in out


def test_the_page_can_ask_either_way(ask):
    out = ask("select count(*) as n from vendor", page=True)
    assert out["status"] == "answered" and "select" in out["request"]["query"].lower()
    refused = TestClient(app).post("/api/ask", json={"question": "as written", "way": "guess"})
    assert refused.status_code == 409 and "only these ways" in refused.json()["error"]


def test_an_empty_cell_is_not_the_answer(ask):
    out = ask("select m.mobile_number from member m where m.full_name = 'Leela Rao'")
    assert out["status"] == "not_enough" and "not known" in out["text"]


def test_a_number_that_is_missing_for_some_gives_no_sum(ask):
    sql = """select sum(i.units_used) as units from invoice i
        where i.billing_period_start >= '2026-09-01' and i.billing_period_end <= '2026-09-30'"""
    out = ask(sql)
    assert out["status"] == "not_enough" and "units" not in out.get("sums", {})


def test_only_the_accounts_that_are_asked_for_have_to_be_complete(ask):
    """Other accounts start later. That says nothing about the water bills."""
    sql = """select sum(i.amount) as cost from invoice i join connection c on c.id = i.connection_id
        join vendor v on v.id = c.vendor_id where v.service_category = '{}'
        and i.billing_period_start >= '2026-{}-16' and i.billing_period_end <= '2026-12-15'"""
    assert ask(sql.format("water", "06"))["total"] == "1963.00"
    assert ask(sql.format("water", "01"))["status"] == "not_enough"


def test_a_dispute_only_matters_for_the_largest_if_it_could_be_the_largest(ask):
    assert ask("select max(i.amount) as highest from invoice i")["total"] == "1888.00"
    network = """select max(i.amount) as highest from invoice i join connection c on c.id = i.connection_id
        join vendor v on v.id = c.vendor_id where v.service_category = 'network'"""
    out = ask(network)
    assert out["status"] == "not_enough" and "disagree" in out["text"]


def test_two_accounts_can_be_asked_for_at_once(ask):
    sql = """select sum(i.amount) as total from invoice i join connection c on c.id = i.connection_id
        where right(c.account_number, 4) = '1907' or c.account_number like '%2277'"""
    assert ask(sql)["total"] == "3749.10"


def heard(out):
    return " ".join(said["heard"] for said in out["request"]["sent_back"])


def test_a_payment_belongs_to_an_account_by_the_signed_rule(ask):
    out = ask("""select sum(p.amount) as paid from payment p
        join connection c on c.member_id = p.member_id and c.vendor_id = p.vendor_id where c.account_number like '%1882'""")
    assert "payment.settles_id -> invoice.connection_id" in heard(out)


def test_a_number_from_the_question_is_never_an_id(ask):
    out = ask("select count(*) as n from invoice i join connection c on c.id = i.connection_id where c.vendor_id = 4417")
    assert out["status"] == "cannot" and "never an id" in heard(out)


def test_a_sum_of_nothing_is_none_if_everything_was_looked_at(ask):
    sql = """select sum(p.amount) as paid from payment p join vendor v on v.id = p.vendor_id
        where v.vendor_name = 'Sahya Water' and p.payment_method = 'card'"""
    assert ask(sql)["text"] == "None. Nothing here is like that."


def test_a_sum_of_nothing_is_no_answer_if_the_list_starts_later(ask):
    for amount in ("sum(p.amount)", "coalesce(sum(p.amount), 0)", "count(*)"):
        out = ask(f"select {amount} as paid from payment p where p.paid_on >= '2026-06-01' and p.paid_on <= '2026-06-30'")
        assert out["status"] == "not_enough" and "only start on" in out["text"], amount


def test_a_bill_that_is_only_partly_in_the_time_gives_no_sum(ask):
    sql = """select sum(i.amount) as cost from invoice i join connection c on c.id = i.connection_id
        join vendor v on v.id = c.vendor_id where v.vendor_name = 'Skylark Mobile'
        and i.billing_period_start >= '2026-10-01' and i.billing_period_start <= '2026-10-31'"""
    assert ask(sql)["status"] == "not_enough"


def test_the_model_hears_which_days_there_are(ask):
    out = ask("select i.amount from invoice i where i.billing_period_start = '2025-09-01'")
    assert "invoice.billing_period_start goes from 2026-06-16 to 2026-12-01" in heard(out)


@pytest.fixture
def replies(signed, monkeypatch):
    """One reply after the other. The last one is given again."""
    monkeypatch.setenv("READINGS", "1")

    def asked(question, *todo):
        todo, asked.prompts = list(todo), []

        def model(job, prompt, *more, **options):
            asked.prompts.append(prompt)
            return todo.pop(0) if len(todo) > 1 else todo[0]

        monkeypatch.setattr(write, "ask_model", model)
        return answer(question, person(None), "query")

    return asked


def test_a_yes_or_no_keeps_its_own_name(replies):
    """This one is paid. "unpaid" shown as "is paid" said no."""
    question, sql = "Is SW-1015-8213 paid?", "select {} from invoice where invoice_number = 'SW-1015-8213'"
    out = replies(question, query(sql.format("unpaid as is_paid")), query(sql.format("unpaid as is_unpaid")))
    assert "Show it as unpaid" in replies.prompts[1]
    assert out["rows"][0]["shown"] == {"is unpaid": "no"}
    out = replies(question, query(sql.format("not unpaid as is_paid")))
    assert len(replies.prompts) == 1 and out["rows"][0]["shown"] == {"is paid": "yes"}


def test_a_number_that_is_there_may_still_be_the_number_of_something_else(replies):
    missing = {"cannot": "No column holds a bank account, so 2277 cannot be found"}
    out = replies("How much money is on the bank account ending in 2277?", missing)
    assert "2277 is there, in connection.account_number. If the question means that" in replies.prompts[1]
    assert out["status"] == "not_enough"


def test_a_part_of_a_longer_number_is_not_looked_up(replies):
    replies("What was the amount of KV-2612-9118?", {"cannot": "There is no invoice KV-2612-9118"})
    assert "is there, in" not in str(replies.prompts)
