"""Questions that take several requests: a number for each thing, two numbers side by side, one worked out from others.

A small made-up library, tests/library, where every answer can be worked out by hand. The forms are written by hand too, so
this shows what the code does with a form, not how well a model fills it in."""

import os
import threading
import tomllib
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient

from semlayer import compare, config, evaluate
from semlayer.connectors import connect
from semlayer.context import ask as one_request
from semlayer.context import ask_table, calendar, settle
from semlayer.context.answer import ADMIN, answer
from semlayer.context.ask import NO_WORD
from semlayer.knowledge import store as knowledge
from semlayer.onboarding import dictionary, lifetime
from semlayer.packs.domain import Domain
from semlayer.web.app import app

SERVER = "127.0.0.1:55440"
IN_2025 = {"test": "within", "first_day": "2025-01-01", "last_day": "2025-12-31"}
YEAR = lambda y: {"test": "within", "first_day": f"{y}-01-01", "last_day": f"{y}-12-31"}  # noqa: E731
TODAY = "2026-01-05"


@contextmanager
def signed_from(company):
    """A made-up company from tests/, signed from its data dictionary, in databases of its own."""
    home, names = config.ROOT / "tests" / company, [f"test_{company}_{which}_{os.getpid()}" for which in ("system", "client")]
    try:
        with pytest.MonkeyPatch.context() as m:
            m.setattr(config, "HOME", home)
            m.setattr(config, "WORKSPACE", tomllib.loads((home / "workspace.toml").read_text()))
            m.setattr(config, "SYSTEM_DB", f"postgresql://postgres:postgres@{SERVER}/{names[0]}")
            m.setattr(config, "CLIENT_DB", f"postgresql://client_reader:reader@{SERVER}/{names[1]}")
            m.setattr(config, "CLIENT_DB_OWNER", f"postgresql://postgres:postgres@{SERVER}/{names[1]}")
            m.setenv("TABLES", "only")
            m.setenv("READINGS", "1")  # what comes of several readings has tests of its own
            knowledge.setup()
            yield {p["kind"]: p for p in dictionary.onboard(f"{company}-db", lambda text: None)}
    finally:
        with psycopg.connect(f"postgresql://postgres:postgres@{SERVER}/postgres", autocommit=True) as db:
            for name in names:
                db.execute(f"drop database if exists {name} with (force)")


@pytest.fixture(scope="module")
def library():
    with signed_from("library") as packs:
        yield packs


# ---------- a form, in short ----------


def row(each, *show, only=(), by="itself"):
    return {"each": each, "by": by, "show": list(show), "only": list(only)}


def number(name, give, of, *only, over="each row"):
    return {"name": name, "give": give, "of": of, "only": list(only), "over": over}


def when(word, **more):
    return {"word": word} | (more or IN_2025)


def runs(cls, day):
    return {"word": f"{cls}.runs", "test": "runs on", "value": day}


def filtered(word, test, value):
    return {"word": word, "test": test, "value": value}


def is_(word, *values):
    return filtered(word, "is", list(values))


def form(rows=(), numbers=(), formulas=(), keep=(), order_by="none", order="none", first=0, first_of_each="none", overall=()):
    """Every condition is written where it belongs here. The real form lists them first and then only names them."""
    give, of = overall or ("none", None)
    conditions = []

    def named(entry):
        for test in entry["only"]:
            if test not in conditions:
                conditions.append(test)
        return entry | {"only": [f"c{conditions.index(test)}" for test in entry["only"]]}

    rows, numbers = [named(r) for r in rows], [named(n) for n in numbers]
    return {
        "conditions": [{"name": f"c{n}", "asked_by": "", **test} for n, test in enumerate(conditions)],
        "rows": rows,
        "numbers": numbers,
        "formulas": [dict(zip(("name", "is", "as"), f, strict=True)) for f in formulas],
        "keep": [dict(zip(("what", "test", "than"), k, strict=True)) for k in keep],
        "order_by": order_by,
        "order": order,
        "first": first,
        "first_of_each": first_of_each,
        "over_all_rows": {"give": give} | (of if isinstance(of, dict) else {"of": of or "rows"} if give != "none" else {}),
    }


def small(job, fields, means=(), took_place=False, left_out=()):
    """The replies of the model to everything but the table."""
    if job == "look":
        sure = {"said": dict.fromkeys(fields["said"]["properties"], ask_table.THERE)} if "said" in fields else {}
        return {"left_out": [{"part": p, "reason": NO_WORD} for p in left_out]} | sure
    options = fields["means"]["enum"]
    if job == "state":  # none of them counts, or all of them do
        kinds = {settle.TOOK_PLACE: settle.ALL_MADE, "neither of the two counts": "both count", "it does not count": "it counts"}
        return {"why": "", "means": next(none if took_place else every for none, every in kinds.items() if none in options)}
    last = job == "way" or {settle.BOTH, settle.CAME_TO} & {*options}
    otherwise = options[-1] if last else options[0]
    return {"why": "", "means": next((o for w in means for o in options if w in o), otherwise)}


@pytest.fixture
def ask(library, monkeypatch):
    return asker(monkeypatch)


def asker(monkeypatch):
    """Asks a question with the form the model would fill in, and its replies to the small questions about it."""

    def asked(question, *forms, way=(), took_place=False, means=(), left_out=(), who=ADMIN):
        todo, asked.small = list(forms), []

        def model(job, prompt, schema, data_class="internal", think=True):
            fields = schema["properties"]
            asked.small.append((job, prompt))
            if job == "table":
                table = todo[0] if len(todo) == 1 and isinstance(todo[0], str) else todo.pop(0)
                if isinstance(table, str):  # nothing in the ontology for this, and it stays with that when it is asked again
                    return {"why": "", "table": {"missing": table}}
                conditions = [c | {"asked_by": c["asked_by"] or question} for c in table["conditions"]]
                return {"why": "", "table": table | {"conditions": conditions}}
            return small(job, fields, (*way, *means), took_place, left_out)

        monkeypatch.setattr(ask_table, "ask_model", model)
        monkeypatch.setattr(settle, "ask_model", model)
        return answer(question, who)

    return asked


def shown(out):
    """The cells of every row, without the name that stands next to a member's number."""
    return [tuple(v for k, v in r["shown"].items() if k != "full name" or "member no" not in r["shown"]) for r in out["rows"]]


def raw(out, *names):
    return [tuple(r["raw"][n] for n in names) for r in out["rows"]]


LOANS = number("loans", "count", "Loan", when("Loan.lent_on"))
EVERY_LOAN = number("loans", "count", "Loan")


# ---------- a number for each thing ----------


def test_everybody_has_a_row_also_with_nothing_to_count(ask):
    out = ask("How many loans did each member have in 2025?", form([row("Member", "Member.member_no")], [LOANS]))
    assert shown(out) == [("M1", "3"), ("M2", "2"), ("M3", "1"), ("M4", "1"), ("M5", "0")]
    assert [r["nothing"] for r in out["rows"]] == [False] * 4 + [True]


def test_what_was_counted_is_said_and_can_be_looked_up(ask):
    out = ask("How many loans did each member have in 2025?", form([row("Member", "Member.member_no")], [LOANS]))
    first = out["rows"][0]
    assert [x["says"] for x in first["linked"]] == ["L1", "L2", "L5"]
    assert {(p["table"], p["row"]) for p in first["behind"]["loans"]} == {("loan", "1"), ("loan", "2"), ("loan", "5")}
    assert "loans is the number of Loan records that belong to the row by Loan.member" in out["notes"][0]


def test_two_numbers_of_different_records_do_not_multiply_each_other(ask):
    """Joined first and added up later, two complaints would double the fees of Jon Berg."""
    numbers = [number("fees", "total", "Loan.fee"), number("complaints", "count", "Complaint")]
    out = ask("What did each member pay, and how often did they complain?", form([row("Member", "Member.member_no")], numbers))
    assert raw(out, "member no", "fees", "complaints") == [("M1", 5, 1), ("M2", 7, 2), ("M3", 0, 0), ("M4", 1, 0), ("M5", 0, 0)]


def test_every_number_has_its_own_conditions(ask):
    late = number("late", "count", "Loan", when("Loan.returned_on", test="after", value="Loan.due_on"))
    out = ask(
        "How many loans did each member have, and what share came back late?",
        form([row("Member", "Member.member_no")], [EVERY_LOAN, late], [("share", "late / loans", "percent")]),
    )
    assert shown(out)[:2] == [("M1", "3", "1", "33.33%"), ("M2", "3", "1", "33.33%")]
    assert shown(out)[-1] == ("M5", "0", "0", "none")  # nothing divided by nothing


def test_one_row_for_every_value_of_a_word(ask):
    out = ask("How many loans are there per genre?", form([row("Book.genre")], [EVERY_LOAN]))
    assert sorted(shown(out)) == [("cooking", "2"), ("nature", "2"), ("novel", "4")]


def test_a_month_is_a_value_too_and_two_kinds_of_records_share_it(ask):
    rows = [row("Loan.lent_on", by="month"), row("Complaint.made_on", by="month")]
    numbers = [LOANS, number("complaints", "count", "Complaint")]
    out = ask("How many loans and complaints were there each month of 2025?", form(rows, numbers))
    assert shown(out) == [
        ("Jan 2025", "1", "0"),
        ("Feb 2025", "2", "0"),
        ("Mar 2025", "1", "1"),
        ("Apr 2025", "0", "1"),
        ("May 2025", "0", "1"),
        *((f"{month} 2025", "0", "0") for month in ("Jun", "Jul", "Aug", "Sep", "Oct", "Nov")),
        ("Dec 2025", "3", "0"),
    ]
    assert [r["nothing"] for r in out["rows"]] == [False] * 5 + [True] * 6 + [False]


def test_a_running_total(ask):
    numbers, formulas = [number("fees", "total", "Loan.fee", when("Loan.lent_on"))], [("so_far", "fees", "running total")]
    out = ask("What did we take in each month of 2025, added up?", form([row("Loan.lent_on", by="month")], numbers, formulas))
    assert raw(out, "fees", "so far") == [(1, 1), (4, 5), (5, 10), *[(0, 10)] * 8, (2, 12)]


def test_the_change_from_month_to_month(ask):
    numbers = [number("fees", "total", "Loan.fee", when("Loan.lent_on"))]
    formulas = [("more", "fees", "change"), ("growth", "fees", "change in percent")]
    table = form([row("Loan.lent_on", by="month")], numbers, formulas)
    out = ask("What did we take in each month of 2025, and how much more is that than the month before?", table)
    changes = raw(out, "fees", "more", "growth")
    assert changes[:4] == [(1, None, None), (4, 3, 300), (5, 1, 25), (0, -5, -100)]
    assert changes[4:] == [(0, 0, None)] * 7 + [(2, 2, None)]  # there is no percentage of nothing
    out = ask("Which month of 2025 grew the most?", table | {"order_by": "more", "order": "largest first", "first": 1})
    assert shown(out) == [("Feb 2025", "€4.00", "€3.00", "300%")]  # sorted afterwards, it is still the change from January


def test_the_change_is_that_of_the_same_branch(ask):
    rows = [row("Loan.lent_at", "Loan.lent_at.name"), row("Loan.lent_on", by="quarter")]
    out = ask("How did the loans of each branch change in 2025, by quarter?", form(rows, [LOANS], [("more", "loans", "change")]))
    by_quarter = {
        name: [(n, more) for b, n, more in raw(out, "name", "loans", "more") if b == name] for name in ("North", "South")
    }
    assert by_quarter == {"North": [(2, None), (0, -2), (0, 0), (2, 2)], "South": [(2, None), (0, -2), (0, 0), (1, 1)]}


def test_people_are_counted_for_the_person_who_brought_them(ask):
    out = ask(
        "How many members did each member invite?",
        form([row("Member", "Member.member_no")], [number("invited", "count", "Member")]),
    )
    assert shown(out) == [("M1", "2"), ("M2", "1"), ("M3", "0"), ("M4", "0"), ("M5", "0")]


# ---------- which rows there are ----------


def test_only_the_rows_that_a_number_allows(ask):
    never = form([row("Member", "Member.full_name")], [EVERY_LOAN], keep=[("loans", "is", "0")])
    assert raw(ask("Which members never borrowed anything?", never), "full name", "loans") == [("Ole Krag", 0)]


def test_the_first_few_with_equal_ones_together(ask):
    top = form([row("Member", "Member.member_no")], [EVERY_LOAN], order_by="loans", order="largest first", first=1)
    assert shown(ask("Who has the most loans?", top)) == [("M1", "3"), ("M2", "3")]


def test_the_best_one_of_each_group(ask):
    rows = [row("Loan.lent_at", "Loan.lent_at.name"), row("Book", "Book.title")]
    best = form(rows, [EVERY_LOAN], order_by="loans", order="largest first", first=1, first_of_each="Loan.lent_at")
    out = ask("What is the most borrowed book of each branch?", best)
    assert shown(out)[0] == ("North", "The Long Winter", "3")
    assert sorted(shown(out)[1:]) == [("South", "Bees", "1"), ("South", "Bread", "1"), ("South", "The Long Winter", "1")]


def test_the_books_somebody_has_now_are_not_those_they_ever_had(ask):
    only = [is_("Loan.state", "open"), is_("Member.full_name", "Eva Lind")]
    out = ask(
        "Which books does Eva Lind have now, and who wrote them?", form([row("Book", "Book.title", only=only), row("Author")])
    )
    assert shown(out) == [("Bees", "Per Lund")]


def test_two_people_with_one_name_stay_two(ask):
    out = ask(
        "How many loans does each member called Eva Lind have?",
        form([row("Member.full_name", only=[is_("Member.full_name", "Eva Lind")])], [EVERY_LOAN]),
    )
    assert raw(out, "member no", "full name", "loans") == [("M1", "Eva Lind", 3), ("M3", "Eva Lind", 1)]


def test_what_runs_today_has_begun_and_is_not_over(ask):
    not_over = {"word": "Branch.closed_on", "test": "after, or empty", "value": TODAY}  # nor is one that opens next month
    for test in (runs("Branch", TODAY), not_over):
        out = ask("Which branches are open today?", form([row("Branch", only=[test])]))
        assert shown(out) == [("North",), ("South",)]
        assert f"running on {TODAY}, from Branch.opened_on to Branch.closed_on" in out["request"]["table"]


def test_the_last_day_still_counts_if_the_ontology_says_so(ask, monkeypatch):
    """Siv Dahl was a member until 31 December, that day included."""
    who = lambda test: form([row("Member", "Member.member_no", only=[test])])  # noqa: E731
    everybody, without_her = [("M1",), ("M2",), ("M3",), ("M4",), ("M5",)], [("M1",), ("M2",), ("M3",), ("M5",)]
    assert shown(ask("Who was a member on 31 December 2025?", who(runs("Member", "2025-12-31")))) == everybody
    assert shown(ask("Who was a member on 1 January 2026?", who(runs("Member", "2026-01-01")))) == without_her
    after = {"word": "Member.left_on", "test": "after, or empty", "value": "2025-12-31"}
    assert shown(ask("Who stays a member after 31 December 2025?", who(after))) == without_her
    monkeypatch.setattr(config, "today", lambda: date(2025, 12, 31))
    assert shown(ask("Who is a member today?", who(after))) == everybody  # "ends after today, or never" would lose her


def test_since_ends_today_unless_the_question_looks_ahead(ask):
    """South closes in March. "Which branches have closed since 2024" is not about it, "will have closed" is."""
    closed = form([row("Branch", only=[filtered("Branch.closed_on", "after", "2023-12-31")])])
    assert shown(ask("Which branches have closed since the start of 2024?", closed)) == [("Old Mill",)]
    out = ask("Which branches close after 2023?", closed, means=[settle.YES])
    assert shown(out) == [("South",), ("Old Mill",)]


def test_ends_later_and_has_no_end_can_only_mean_one_of_the_two(ask):
    only = [filtered("Branch.closed_on", "after", TODAY), {"word": "Branch.closed_on", "test": "is empty"}]
    assert shown(ask("Which branches are open today?", form([row("Branch", only=only)]))) == [("North",), ("South",)]


def test_how_far_two_days_are_apart(ask):
    def loans(question, test, n, value="Loan.due_on"):
        apart = {"word": "Loan.returned_on", "test": test, "value": value, "n": n}
        return shown(ask(question, form([row("Loan", "Loan.loan_no", only=[apart])])))

    assert loans("Which loans came back more than 7 days late?", "more than n days after", "7") == [("L4",)]
    assert loans("Which loans came back at most 7 days late?", "at most n days after", "7") == [("L2",), ("L3",)]
    assert loans("Which loans came back at least 10 days early?", "at least n days before", "10") == [("L8",)]
    assert loans("What came back in the last 365 days?", "at most n days before", "365", "today") == [
        (f"L{n}",) for n in (1, 2, 3, 4, 8)
    ]


def test_two_words_of_one_record_are_compared(ask):
    late = [filtered("Loan.returned_on", "after", "Loan.due_on")]
    assert shown(ask("Which loans came back late?", form([row("Loan", "Loan.loan_no", only=late)]))) == [("L2",), ("L4",)]


# ---------- what the question leaves open ----------

JANUARY, FEBRUARY, MARCH = (
    {"word": "Loan.lent_on", "test": "within", "first_day": f"2025-0{m}-01", "last_day": f"2025-0{m}-{last}"}
    for m, last in ((1, 31), (2, 28), (3, 31))
)


def test_two_months_of_one_loan_mean_either_of_them(ask):
    def lent_in(*months):
        return Decimal(ask("How many loans were there?", form(numbers=[number("loans", "count", "Loan", *months)]))["total"])

    assert lent_in(JANUARY, FEBRUARY, MARCH) == 4
    assert lent_in(MARCH, JANUARY) == 2


def test_two_months_of_one_member_can_mean_a_loan_in_each(ask):
    both = form([row("Member", "Member.member_no", only=[FEBRUARY, MARCH])])
    assert shown(ask("Who borrowed something in February or in March?", both)) == [("M1",), ("M2",)]
    out = ask("Who borrowed something in February and again in March?", both, means=[settle.ONE_OF_EACH])
    assert shown(out) == [("M2",)]


def test_every_other_test_goes_with_each_of_them(ask):
    """Jon borrowed a book in February and one in March, and only the second one came back late."""
    late = when("Loan.returned_on", test="after", value="Loan.due_on")
    both = form([row("Member", "Member.member_no", only=[late, FEBRUARY, MARCH])])
    assert ask("Who was late with a loan of February and one of March?", both, means=[settle.ONE_OF_EACH])["rows"] == []


def test_a_number_goes_with_one_of_two_loans(ask):
    """The late loan does not have to be the one of the cookbook. So how late it was has nothing to do with cookbooks."""
    late, cookbook = when("Loan.returned_on", test="after", value="Loan.due_on"), is_("Book.genre", "cooking")
    late, cookbook = late | {"asked_by": "was late with one"}, cookbook | {"asked_by": "borrowed a cookbook"}
    days = number("days", "total", "Loan.returned_on - Loan.due_on", late)
    both = form([row("Member", "Member.member_no", only=[cookbook, late])], [days])
    out = ask("Who borrowed a cookbook and was late with one, and how many days?", both, means=[settle.IT_CAN])
    assert out["status"] == "answered", out["text"]
    assert not [p for job, p in ask.small if "or only from those where Book.genre is cooking" in p]


def test_who_came_back_has_two_at_least(ask):
    """Whoever has a first loan has a loan. So "at least 1" cannot be what "borrowed again" means."""
    first, loans = number("first_loan", "smallest", "Loan.lent_on"), number("loans_after_first", "count", "Loan")
    share = {"what": "loans_after_first", "test": "at least", "than": "1"}
    in_2025 = {"what": "first_loan", "test": "within", "first_day": "2025-01-01", "last_day": "2025-12-31"}

    def table(keep=(), overall=()):
        out = form([row("Member", "Member.member_no")], [first, loans], keep=keep, overall=overall)
        return out | {"keep": [*out["keep"], in_2025]}

    said = [("loans_after_first", "at least", "1")]
    again = "Of the members whose first loan was in 2025, what share has borrowed again?"
    for keep in ((), said):  # the test of the share stands in keep as well, or it does not
        out = ask(again, table(keep, ("share", share)), means=[settle.YES])
        assert out["text"].startswith("33.33%"), out["text"]
    out = ask("Who had their first loan in 2025 and has borrowed again?", table(said), means=[settle.YES])
    assert [r[0] for r in shown(out)] == ["M1"]
    assert len(ask("Who had their very first loan in 2025?", table(said))["rows"]) == 3
    assert "for a second loan of the same member" in next(p for job, p in ask.small if job == "counted")


def test_a_test_that_every_record_passes_is_sent_back(ask):
    often = form([row("Member")], [number("loans", "count", "Loan", is_("Loan.state", "open", "returned", "cancelled"))])
    ask("Who borrowed more than once?", often, form([row("Member")], [EVERY_LOAN], keep=[("loans", "above", "1")]))
    assert "which holds for every loan" in [prompt for job, prompt in ask.small if job == "table"][1]


def test_a_detail_that_no_record_shows_is_done_elsewhere(ask):
    often = {"done_in": "keep"}
    table = form([row("Member", "Member.member_no", only=[often])], [EVERY_LOAN], keep=[("loans", "above", "2")])
    assert shown(ask("Who borrowed more than twice?", table)) == [("M1", "3"), ("M2", "3")]
    ask("Who borrowed more than twice?", table | {"keep": []}, table)
    assert "is to be done in keep, and there is nothing in there" in [p for job, p in ask.small if job == "table"][1]


def test_a_share_is_one_of_the_row_or_of_everything(ask):
    late = number("late", "count", "Loan", when("Loan.returned_on", test="after", value="Loan.due_on"))
    table = form([row("Loan.lent_at")], [late, EVERY_LOAN | {"over": "everything"}], [("share", "late / loans", "percent")])
    of_the_row = raw(ask("What share of the loans of each branch came back late?", table), "name", "share")
    assert [(name, share and round(share)) for name, share in of_the_row] == [("North", 20), ("South", 33), ("Old Mill", None)]
    of_all = raw(ask("How much of all loans are the late ones of each branch?", table, means=[settle.OF_ALL]), "share")
    assert {share for (share,) in of_all[:2]} == {Decimal("12.5")}


def test_a_share_of_the_same_thing_can_only_be_one_of_everything(ask):
    """Otherwise it is 100% in every row."""
    table = form([row("Loan.lent_at")], [EVERY_LOAN, EVERY_LOAN | {"name": "all"}], [("share", "loans / all", "percent")])
    out = ask("What share of the loans begins at each branch?", table)
    assert {share for (share,) in raw(out, "share")[:2]} == {Decimal("62.5"), Decimal("37.5")}


def test_the_share_of_the_cancelled_ones_is_one_of_all_that_were_made(ask):
    gone = number("gone", "count", "Loan", is_("Loan.state", "cancelled"))
    table = form(numbers=[gone, EVERY_LOAN], formulas=[("share", "gone / loans", "percent")])
    out = ask("What share of the loans gets cancelled?", table, took_place=True)
    assert raw(out, "share") == [(Decimal("12.5"),)]


def test_one_state_that_is_left_out_says_nothing_about_the_others(ask):
    """ "Not returned" may be a loan that was cancelled, so there is still something to ask."""
    out_now = [filtered("Loan.state", "is not", ["returned"])]
    table = form(numbers=[number("loans", "count", "Loan", *out_now)])
    assert Decimal(ask("How many loans are out?", table, took_place=True)["total"]) == 2


def test_of_two_readings_of_the_same_words_one_can_be_made_up(ask):
    open_ones = [{"word": "Loan.returned_on", "test": "is empty"}, {"word": "Loan.returned_at", "test": "is not empty"}]
    table = form([row("Loan", "Loan.loan_no", only=open_ones)])
    assert ask("Which loans are not back yet?", table)["rows"] == []
    assert shown(ask("Which loans are not back yet?", table, means=[settle.FIRST])) == [("L5",), ("L6",), ("L7",)]


def test_not_over_yet_includes_an_end_that_is_still_to_come(ask):
    """South closes in March, and today is in January."""
    still = form([row("Branch", only=[{"word": "Branch.closed_on", "test": "is empty"}])])
    assert shown(ask("Which branches are still open?", still)) == [("North",), ("South",)]
    assert shown(ask("Which branches have no closing day?", still, means=[settle.NOTHING_THERE])) == [("North",)]


def test_how_many_there_are_means_those_of_today(ask):
    members = form(numbers=[number("members", "count", "Member")])
    assert Decimal(ask("How many members are there?", members, means=[settle.THOSE_OF_TODAY])["total"]) == 4
    assert Decimal(ask("How many members were there ever?", members)["total"]) == 5
    siv = form([row("Member", "Member.level", only=[is_("Member.full_name", "Siv Dahl")])])
    assert raw(ask("What kind of member was Siv Dahl?", siv, means=[settle.THOSE_OF_TODAY]), "level") == [("student",)]


def test_a_number_that_nothing_uses_is_sent_back_once(ask):
    top = lambda first: form([row("Member", "Member.member_no")], [EVERY_LOAN], [], [], "loans", "largest first", first)  # noqa: E731
    assert len(ask("Who are the two busiest members?", top(1), top(2))["rows"]) == 2
    assert 'the question says "two"' in [prompt for job, prompt in ask.small if job == "table"][1]
    both = form([row("Member", "Member.member_no")], [EVERY_LOAN], keep=[("loans", "above", "2")])
    assert shown(ask("Two of us wonder who borrowed the most.", both, "nothing fits")) == [("M1", "3"), ("M2", "3")]


def test_a_number_in_the_words_of_a_condition_has_to_be_used(ask):
    """ "At least three times" is quoted, it says that keep takes care of it, and keep has something else in it."""
    often = {"done_in": "keep", "asked_by": "at least three times"}
    some = form([row("Member", "Member.member_no", only=[often])], [EVERY_LOAN], keep=[("loans", "at least", "1")])
    three = some | {"keep": [{"what": "loans", "test": "at least", "than": "3"}]}
    assert shown(ask("Who borrowed at least three times?", some, three)) == [("M1", "3"), ("M2", "3")]


def test_the_latest_of_all_is_there_to_choose_the_rows(ask):
    latest = number("latest", "largest", "Loan.lent_on", over="everything")
    rows = [row("Loan", "Loan.loan_no")]
    out = ask("What was lent last?", form(rows, [latest]), form(rows, [latest], keep=[("Loan.lent_on", "is", "latest")]))
    assert [r["raw"]["loan no"] for r in out["rows"]] == ["L7"]
    assert "latest is the same in every row, and nothing uses it" in [p for job, p in ask.small if job == "table"][1]


def test_a_formula_takes_the_place_of_a_number_with_its_name(ask):
    late = when("Loan.returned_on", test="after", value="Loan.due_on")
    days = [number("days", "count", "Loan.due_on", late)], [("days", "Loan.returned_on - Loan.due_on", "number")]
    out = ask("How many days late was each loan?", form([row("Loan", "Loan.loan_no", only=[late])], *days))
    assert shown(out) == [("L2", "7 days"), ("L4", "20 days")]


def test_a_condition_is_about_the_word_of_the_thing_itself(library):
    """A longer word would only lead astray, code finds the way. It says which way only where there are two."""
    domain = Domain(library["domain"])
    words = ask_table.for_conditions(domain)
    assert {"Member.level", "Loan.lent_at.name", "Loan.returned_at.name", "Member.invited_by.full_name"} <= words.keys()
    assert not {"Loan.member.level", "Book.author.name"} & words.keys()
    tests = ask_table.form(domain)["properties"]["table"]["anyOf"][0]["properties"]["conditions"]["items"]["anyOf"]
    empty = next(t["properties"]["word"]["enum"] for t in tests if "is empty" in t["properties"].get("test", {}).get("enum", []))
    assert {"Loan.returned_on", "Book.pages", "Member.invited_by"} <= {*empty}
    assert not {"Loan.lent_on", "Loan.member", "Book.title"} & {*empty}


def test_two_numbers_that_are_the_same_have_lost_what_tells_them_apart(ask):
    both = [number("adults", "count", "Member"), number("children", "count", "Member")]
    right = [n | {"only": [is_("Member.level", kind)]} for n, kind in zip(both, ("adult", "child"), strict=True)]
    out = ask("How many adults and how many children are members?", form(numbers=both), form(numbers=right))
    assert raw(out, "adults", "children") == [(3, 1)]
    assert "adults and children are the same number" in [prompt for job, prompt in ask.small if job == "table"][1]


def test_nothing_begins_after_its_own_end(ask):
    again = {"word": "Member.joined_on", "test": "at most n days after", "value": "Member.left_on", "n": "30"}
    ask("Who joined again within 30 days after they had left?", form([row("Member", only=[again])]), "two members")
    assert "That can only be about two of them" in [prompt for job, prompt in ask.small if job == "table"][1]


def test_code_knows_what_the_second_quarter_is(ask):
    def lent(first_day, last_day):
        days = when("Loan.lent_on", test="within", first_day=first_day, last_day=last_day)
        return form(numbers=[number("loans", "count", "Loan", days | {"asked_by": "first quarter of last year"})])

    question = "How many loans were there in the first quarter of last year?"
    assert Decimal(ask(question, lent("2025-04-01", "2025-06-30"), lent("2025-01-01", "2025-03-31"))["total"]) == 4
    assert "is 2025-01-01 to 2025-03-31, not" in [prompt for job, prompt in ask.small if job == "table"][1]


@pytest.mark.parametrize(
    "words, first, last, right",
    [
        ("the second quarter", "2025-04-01", "2025-06-30", True),
        ("the second quarter", "2025-07-01", "2025-09-30", False),
        ("the same quarter last year", "2024-04-01", "2024-06-30", True),  # which quarter is said elsewhere
        ("last month", "2025-12-01", "2025-12-31", True),
        ("last month", "2026-01-01", "2026-01-31", False),
        ("over the last month", "2025-12-05", "2026-01-05", True),  # or the one before this one
        ("the last three months", "2025-10-05", "2026-01-05", True),
        ("this year", "2026-01-01", "2026-01-05", True),  # up to today
        ("in June", "2025-06-01", "2025-06-30", True),
        ("in June", "2025-05-01", "2025-05-31", False),
        ("since June", "2025-06-01", "2026-01-05", True),  # only one end of the time
        ("on 3 June", "2025-06-03", "2025-06-03", True),
        ("the first week of June", "2025-06-01", "2025-06-07", True),
        ("June and July", "2025-06-01", "2025-07-31", True),
        ("in February 2024", "2024-02-01", "2024-02-29", True),
        ("Q4 2025", "2025-10-01", "2025-12-31", True),
        ("the first half of last year", "2025-01-01", "2025-12-31", False),
    ],
)
def test_the_days_that_a_few_words_name(words, first, last, right):
    days = (date.fromisoformat(d) for d in (first, last, TODAY))
    assert (calendar.other_days(words, *days) is None) == right


# ---------- one number over the rows ----------


def test_an_average_per_member_counts_those_with_none_and_says_so(ask):
    out = ask("How many loans does a member have on average?", form([row("Member")], [EVERY_LOAN], overall=("average", "loans")))
    assert Decimal(out["total"]) == Decimal("1.6")
    assert "1 of the 5 have 0. Without them the average is 2" in out["notes"]


def test_a_share_of_the_rows(ask):
    late = number("late", "count", "Loan", when("Loan.returned_on", test="after", value="Loan.due_on"))
    out = ask(
        "What share of the members was ever late?",
        form([row("Member")], [late], keep=[("late", "above", "0")], overall=("share", None)),
    )
    assert Decimal(out["total"]) == 40


def test_a_record_in_two_rows_is_in_the_total_once(ask):
    """A book that two members borrowed is on both rows, and the library bought it once."""
    prices = number("worth", "total", "Book.price")
    out = ask(
        "What are the books worth that each member borrowed, and all of them?",
        form([row("Member", "Member.member_no")], [prices], overall=("total", "worth")),
    )
    assert raw(out, "member no", "worth")[:2] == [("M1", 75), ("M2", 45)]
    assert Decimal(out["total"]) == 75


def test_a_part_of_everything(ask):
    whole = number("every_loan", "count", "Loan", over="everything")
    out = ask(
        "What share of all loans is each genre?",
        form([row("Book.genre")], [EVERY_LOAN, whole], [("share", "loans / every_loan", "percent")]),
    )
    assert sorted(raw(out, "genre", "share")) == [("cooking", 25), ("nature", 25), ("novel", 50)]


def test_a_few_numbers_without_rows(ask):
    numbers = [number("first", "smallest", "Loan.lent_on"), EVERY_LOAN, number("members", "count", "Loan.member")]
    out = ask(
        "How many loans did how many members have, and when was the first?",
        form([], numbers, [("each", "loans / members", "number")]),
    )
    assert shown(out) == [("30 Dec 2024", "8", "4", "2")]
    assert out["text"].startswith("Each: 2.")


# ---------- what nobody knows ----------


def test_an_unknown_value_makes_only_its_own_number_unknown(ask):
    out = ask(
        "How many pages did each member borrow?",
        form([row("Member", "Member.member_no")], [number("pages", "total", "Book.pages")]),
    )
    assert out["status"] == "answered"
    assert raw(out, "member no", "pages") == [("M1", "unknown"), ("M2", 420), ("M3", "unknown"), ("M4", 300), ("M5", 0)]


def test_no_answer_if_the_unknown_one_could_be_the_first(ask):
    most = form(
        [row("Member", "Member.member_no")],
        [number("pages", "total", "Book.pages")],
        order_by="pages",
        order="largest first",
        first=1,
    )
    out = ask("Who borrowed the most pages?", most)
    assert out["status"] == "not_enough" and out["rows"] == []
    assert "The pages is not known for Bread." in out["text"]


def test_not_back_yet_is_not_the_same_as_unknown(ask):
    days = number("days", "average", "Loan.returned_on - Loan.lent_on", is_("Loan.state", "open", "returned"))
    out = ask("How many days is a book out on average per member?", form([row("Member", "Member.member_no")], [days]))
    assert shown(out)[0] == ("M1", "21.5 days") and shown(out)[3] == ("M4", "none")
    assert (
        "3 loans have nothing to work out the days from" in " ".join(out["notes"])
        or "1 loan has nothing to work out the days from" in out["notes"]
    )


# ---------- what the model is asked about its form ----------


def test_two_links_to_one_class_are_asked_about_for_every_number(ask):
    numbers = [number("went_out", "count", "Loan"), number("came_back", "count", "Loan", is_("Loan.state", "returned"))]
    table = form([row("Branch")], numbers)
    out = ask("How many loans began and ended at each branch?", table, way=["Loan.lent_at"])
    assert [job for job, _ in ask.small].count("way") == 2
    assert shown(out) == [("North", "5", "3"), ("South", "3", "2"), ("Old Mill", "0", "0")]


def test_no_answer_if_two_things_have_no_tie(ask):
    """A complaint and a loan have the same member. Which loan it is about, nobody wrote down."""
    table = form([row("Complaint", "Complaint.complaint_no")], [EVERY_LOAN])
    out = ask("How many loans is each complaint about?", table, table)
    assert out["status"] == "cannot"
    asked = "every loan of a member would count for every complaint of the same member"
    assert asked in next(prompt for job, prompt in ask.small if job == "way")
    out = ask("How many loans does the member behind each complaint have?", table, way=[settle.YES])
    assert shown(out) == [("C1", "3"), ("C2", "3"), ("C3", "3")]


def test_the_same_quarter_a_year_before(ask):
    """Two quarters that no loan can be in at once: a row for each, and its number is not limited to both of them."""

    def quarters(first, last):
        days = [{"first_day": f"{y}-{first}", "last_day": f"{y}-{last}"} for y in (2025, 2024)]
        only = [{"word": "Loan.lent_on", "test": "within"} | some for some in days]
        table = form([row("Loan.lent_on", by="quarter", only=only)], [number("loans", "count", "Loan")])
        return ask("How many loans were there in that quarter of 2025 and of 2024?", table, means=[settle.BOTH, settle.FEWER])

    assert shown(quarters("10-01", "12-31")) == [("Q4 2024", "1"), ("Q4 2025", "3")]
    out = quarters("01-01", "03-31")
    assert shown(out) == [("Q1 2025", "4")]
    assert "The first loan here is of 30 Dec 2024, so nothing is known of the time before" in out["notes"]


def test_this_month_is_not_over(ask):
    """Today is 5 January 2026. Who leaves on the 20th has a last day in this month, and has not left."""
    january = {"word": "Branch.closed_on", "test": "within", "first_day": "2026-01-01", "last_day": "2026-01-31"}
    for only_until in ("2026-01-31", "2026-01-05"):
        closed = form([row("Branch", only=[january | {"last_day": only_until}])])
        ask("Which branches closed this month?", closed)
        about = next(prompt for job, prompt in ask.small if job == "until")
        assert "Say there is a branch with 2026-01-31 as its Branch.closed_on" in about  # a day that is still in this month
    ask("Which branches closed this month so far?", form([row("Branch", only=[january | {"last_day": "2026-01-05"}])]))
    assert not [prompt for job, prompt in ask.small if job == "until"]


def test_a_row_for_each_of_what_the_question_names(ask):
    """ "Which kinds" has a row for each kind, and not for each member with the kind in it."""
    table = form([row("Member", "Member.level")], [EVERY_LOAN])
    right = form([row("Member.level")], [EVERY_LOAN])
    out = ask("Which age groups lend how much?", table, right, means=["one level"])
    assert sorted(shown(out)) == [("adult", "6"), ("child", "1"), ("student", "1")]
    assert "each is Member.level" in [prompt for job, prompt in ask.small if job == "table"][1]
    out = ask("Which members lend how much, and what age group are they?", table)
    assert len(out["rows"]) == 5 and not [p for _, p in ask.small if "What is one row of the answer?" in p]


def test_a_quote_does_not_take_care_of_a_word_that_it_is_not_about(ask):
    """The "page count" of a book is not the day of a loan, even if a condition on that day quotes these words."""
    january = when("Loan.lent_on") | {"asked_by": "pages"}
    ask("How many pages did we lend?", form([], [number("loans", "count", "Loan", january)]))
    looks = [prompt for job, prompt in ask.small if job == "look"]
    assert "the question writes these words" in looks[0]


def test_what_was_cancelled_counts_only_if_the_question_says_so(ask):
    table = form([row("Member", "Member.member_no")], [LOANS])
    out = ask("How many books did each member take home in 2025?", table, took_place=True, means=[settle.EVERY_TIME])
    assert shown(out) == [("M1", "3"), ("M2", "2"), ("M3", "0"), ("M4", "1"), ("M5", "0")]
    assert "Loan.state is not cancelled" in out["notes"][0]
    asked = next(prompt for job, prompt in ask.small if job == "state")
    assert 'Of some nothing came, they are "cancelled".' in asked and "still to come" not in asked  # no loan is only planned


def test_how_many_of_a_thing_counts_that_thing(ask):
    """Loans are not books: the same book can be on many of them."""
    table = form([], [EVERY_LOAN])
    assert Decimal(ask("How many books were ever lent?", table, means=[settle.ONLY_ONCE])["total"]) == 3
    assert Decimal(ask("How many books were ever lent?", table, means=[settle.EVERY_TIME])["total"]) == 8
    wrong, better = form([], [number("n", "count", "Complaint")]), form([], [number("n", "count", "Book")])
    out = ask("How many books do we have?", wrong, better)
    assert Decimal(out["total"]) == 4
    assert "nothing in the table counts them" in [prompt for job, prompt in ask.small if job == "table"][1]


def test_a_number_over_the_row_itself_is_sent_back(ask):
    """Loans that show only their genre: one row was meant to be a genre."""
    wrong = form([row("Loan", "Loan.book.genre")], [number("fees", "total", "Loan.fee")])
    out = ask("What did we earn per genre?", wrong, form([row("Loan.book.genre")], [number("fees", "total", "Loan.fee")]))
    assert sorted(raw(out, "genre", "fees")) == [("cooking", 3), ("nature", 6), ("novel", 4)]
    assert "each is that word: Loan.book.genre" in [prompt for job, prompt in ask.small if job == "table"][1]


def test_no_words_for_it_is_no_answer(ask):
    out = ask("What is the shoe size of our members?", "there is no word for a shoe size")
    assert out["status"] == "cannot" or out["status"] == "not_enough"
    assert out["rows"] == [] and "total" not in out


def test_a_remark_is_put_aside_before_it_gives_up(ask):
    """The ontology has no word for umbrellas, and nobody asked for one."""
    table = form([row("Member", "Member.level", only=[is_("Member.full_name", "Jon Berg")])])
    out = ask("Jon Berg left an umbrella here. What kind of member is that?", "there is no word for umbrellas", table)
    assert raw(out, "level") == [("adult",)]
    assert [prompt for job, prompt in ask.small if job == "table"][1].endswith(ask_table.SURE)


def test_there_is_nothing_to_keep_without_rows(ask):
    """Loans above 2 is true for all loans together, and that says nothing about how many members have so many."""
    more, count = [("loans", "above", "2")], ("count", None)
    good = form([row("Member", "Member.member_no")], [EVERY_LOAN], keep=more, overall=count)
    out = ask("How many members borrowed more than two books?", form([], [EVERY_LOAN], keep=more, overall=count), good)
    assert Decimal(out["total"]) == 2
    assert "keep chooses between rows, and there are none" in [p for job, p in ask.small if job == "table"][1]


def test_a_word_of_the_rows_can_be_added_up_over_all_of_them(ask):
    late = when("Loan.returned_on", test="after", value="Loan.due_on")
    rows = [row("Loan", "Loan.loan_no", "Loan.fee", only=[late])]
    question = "Which loans came back late, and what did they cost together?"
    out = ask(question, form(rows, overall=("total", "fee")))
    assert Decimal(out["total"]) == 8 and raw(out, "loan no", "fee") == [("L2", 3), ("L4", 5)]
    assert "total" not in ask(question, form(rows, overall=("total", "none")))  # no name at all is nothing to add up


def test_only_what_adds_up_is_added_up(ask):
    """Of the loans that began at one branch 80% are done, of those at the other one 100%. That is not 180% of anything."""
    back = number("back", "count", "Loan", {"word": "Loan.returned_on", "test": "is not empty"})
    rows, all_loans = [row("Loan.lent_at")], number("all_loans", "count", "Loan", over="everything")

    def total(numbers, of, *formulas, give="total"):
        out = ask("How are the loans spread?", form(rows, numbers, formulas, overall=(give, of)))
        assert len(out["rows"]) == 3
        return "total" in out and Decimal(out["total"])

    assert total([EVERY_LOAN], "loans") == 8
    assert total([back, EVERY_LOAN], "share", ("share", "back / loans", "percent")) is False
    assert total([EVERY_LOAN, all_loans], "share", ("share", "loans / all_loans", "percent")) == 100
    fee = [number("fee", "average", "Loan.fee")]
    assert total(fee, "fee") is False and total(fee, "fee", give="average") is False
    assert total([number("fee", "total", "Loan.fee")], "fee", give="average") == Decimal(13) / 3
    assert total([back, EVERY_LOAN], "out", ("out", "loans - back", "number")) == 3
    assert total([number("members", "count", "Loan.member")], "members") is False  # Jon Berg was at both


def test_what_is_counted_is_no_row_of_its_own(ask):
    """The loans of each member. With a row for each loan every count would be 1. What limits those rows limits the count."""
    out = ask("How many loans did each member have in 2025?", form([row("Member", "Member.member_no"), row("Loan")], [LOANS]))
    assert raw(out, "loans") == [(3,), (2,), (1,), (1,), (0,)]
    rows = [row("Member", "Member.member_no"), row("Loan", only=[when("Loan.lent_on")])]
    out = ask("How many loans did each member have in 2025?", form(rows, [EVERY_LOAN]))
    assert raw(out, "loans") == [(3,), (2,), (1,), (1,), (0,)]


def test_the_number_of_days_is_counted_already(ask):
    days = number("days", "count", "Loan.returned_on - Loan.lent_on")
    out = ask("How many days did each loan take?", form([row("Loan", "Loan.loan_no")], [days]))
    assert raw(out, "loan no", "days")[:2] == [("L1", 15), ("L2", 28)]


def test_a_row_that_shows_an_amount_or_a_day_is_the_thing_itself(ask):
    """Not every thing has a number that the ontology calls its own. Its kind alone would mean one row for all of a kind."""
    fee = [number("fee", "total", "Loan.fee")]
    assert len(ask("What did each loan cost, and when was it due?", form([row("Loan", "Loan.due_on")], fee))["rows"]) == 8
    ask("What did the loans cost, by state?", form([row("Loan", "Loan.state")], fee), form([row("Loan.state")], fee))
    assert "For one row that stands for all loans with the same value" in [p for job, p in ask.small if job == "table"][1]


def test_things_that_have_nothing_to_do_with_each_other_make_no_row(ask):
    """Each loan of a member next to each of their complaints: three loans and two complaints would be six rows."""
    numbers = [number("fees", "total", "Loan.fee"), number("complaints", "count", "Complaint")]
    rows = [row("Member", "Member.member_no"), row("Loan", "Loan.loan_no"), row("Complaint", "Complaint.complaint_no")]
    out = ask("Who paid how much, and how many complaints do they have?", form(rows, numbers[:1]), form(rows[:1], numbers))
    assert len(out["rows"]) == 5
    says = [p for job, p in ask.small if job == "table"][1]
    assert "the data does not say which Loan belongs to which Complaint" in says and "has no entry in rows" in says


def test_two_of_a_member_can_be_compared(ask):
    """Then the pair is what the question is about."""
    rows = [row("Member", "Member.member_no"), row("Loan", "Loan.loan_no"), row("Complaint", "Complaint.complaint_no")]
    days = [("days", "Complaint.made_on - Loan.returned_on", "number")]
    table = form(rows, formulas=days, keep=[("days", "at least", "0"), ("days", "at most", "7")])
    ask("Who complained within 7 days after bringing a book back?", table)
    assert len([1 for job, _ in ask.small if job == "table"]) == 1  # and nothing is sent back


def test_the_change_is_of_the_only_number_there_is(ask):
    months, loans = [row("Loan.lent_on", by="month")], [number("loans", "count", "Loan")]
    named = form(months, loans, formulas=[("change", "change_in_percent", "percent")])
    right = form(months, loans, formulas=[("change", "loans", "change in percent")])
    question = "How many loans in each month, and the change in percent?"
    assert ask(question, named)["rows"] == ask(question, right)["rows"]


def test_a_link_can_be_called_by_its_name_or_its_number(ask):
    """Loan.member is Eva Lind. The names say which of two links is meant, too: lent at North, or brought back there."""
    count = lambda word, *names: form([], [number("loans", "count", "Loan", is_(word, *names))])  # noqa: E731
    assert Decimal(ask("How many loans did Jon Berg have?", count("Loan.member", "Jon Berg"))["total"]) == 3
    assert Decimal(ask("How many loans did M1 have?", count("Loan.member", "M1"))["total"]) == 3
    assert Decimal(ask("How many loans began at North?", count("Loan.lent_at", "North"))["total"]) == 5
    assert Decimal(ask("How many loans came back to North?", count("Loan.returned_at", "North"))["total"]) == 3
    # A value that the ontology lists is no name. What it is a value of can be looked up, here or one link further.
    assert Decimal(ask("How many loans did a student make?", count("Loan.member", "student"))["total"]) == 1
    assert Decimal(ask("How many loans did an adult make?", count("Loan.member", "adult"))["total"]) == 6
    no_way = count("Loan.member", "novel"), count("Book.genre", "novel")
    assert Decimal(ask("How many loans of a novel were there?", *no_way)["total"]) == 4
    assert "'novel' is no name, it is a value of Book.genre" in [p for job, p in ask.small if job == "table"][1]


def test_two_names_have_to_go_together(ask):
    """L1 is a loan of Eva Lind. Nothing of it would be open for Jon Berg, and that sounds as if he had it."""

    def paid(who):
        loan = row("Loan", "Loan.loan_no", only=[is_("Loan.loan_no", "L1")])
        rows = [row("Member", "Member.member_no", only=[is_("Member.full_name", who)]), loan]
        return ask(f"What did {who} pay for loan L1?", form(rows, [number("fee", "total", "Loan.fee")], overall=("total", "fee")))

    assert Decimal(paid("Eva Lind")["total"]) == 1
    out = paid("Jon Berg")
    assert out["status"] == "not_enough"
    assert "No loan with the loan no L1 goes with a member with the full name Jon Berg." in out["text"]
    # Which books somebody borrows is not fixed. He never had this one, so it is 0 times.
    rows = [row("Member", "Member.member_no", only=[is_("Member.full_name", "Ole Krag")])]
    bees = number("loans", "count", "Loan", is_("Book.title", "Bees"))
    assert raw(ask("How often did Ole Krag borrow Bees?", form(rows, [bees])), "loans") == [(0,)]


def test_what_is_wrong_with_a_number_is_said(ask):
    """A small model needs to hear what to write instead. "That is unknown" gets the same form back."""
    says = lambda: [p for job, p in ask.small if job == "table"][1]  # noqa: E731
    question, members = "Which members have no loans?", [row("Member", "Member.member_no")]
    out = ask(question, *(form(members, [EVERY_LOAN], keep=[("loans", "is", than)]) for than in ("value", "0")))
    assert raw(out, "loans") == [(0,)] and "Than is a number such as 0" in says()
    loans = [number(f"in_{y}", "count", "Loan", when("Loan.lent_on", **YEAR(y))) for y in (2024, 2025)]
    change = lambda text, how: form([], loans, [("change", text, how)])  # noqa: E731
    question = "By how many percent did the loans grow from 2024 to 2025?"
    out = ask(question, change("in_2025", "change in percent"), change("(in_2025 - in_2024) / in_2024", "percent"))
    assert raw(out, "change") == [(600,)] and "there is only one row" in says()


def test_a_state_that_nobody_asked_for(ask):
    """ "Out" was read as open or cancelled. The question names one of them at most."""
    either = form([], [number("loans", "count", "Loan", is_("Loan.state", "open", "cancelled"))])
    assert Decimal(ask("How many books are out?", either, took_place=True)["total"]) == 2
    assert Decimal(ask("How many loans are open or cancelled?", either, took_place=True)["total"]) == 3
    assert not [job for job, _ in ask.small if job == "state"]


def test_a_loan_of_no_days_is_not_nothing(ask):
    """Lent and brought back on the same day would be 0 days, and today - today is 0 as well. A member without a loan is
    something else."""
    days = number("days", "total", "Loan.due_on - Loan.due_on")
    out = ask("How many days did each loan take?", form([row("Loan", "Loan.loan_no")], [days]))
    assert len(out["rows"]) == 8 and not any(r["nothing"] for r in out["rows"])
    out = ask("How many loans did each member have?", form([row("Member", "Member.member_no")], [EVERY_LOAN]))
    assert [r["nothing"] for r in out["rows"]] == [False, False, False, False, True]


def test_a_name_has_to_be_looked_for(ask):
    """ "Jon Berg" stands next to a condition that only looks whether there is any name at all."""
    anybody = {"word": "Member.invited_by", "test": "is not empty", "asked_by": "Jon Berg"}
    found = form([row("Member", "Member.level", only=[is_("Member.full_name", "Jon Berg")])])
    out = ask("What kind of member is Jon Berg?", form([row("Member", "Member.level", only=[anybody])]), found)
    assert len(out["rows"]) == 1
    assert "The question names 'Jon Berg', so the test is 'is'" in [p for job, p in ask.small if job == "table"][1]


def test_so_does_a_number(ask):
    """ "The call from 555 0102" is not one from anybody who has a phone."""
    anybody = {"word": "Member.phone", "test": "is not empty", "asked_by": "the call from 555 0102"}
    out = ask("Who was the call from 555 0102?", form([row("Member", "Member.full_name", only=[anybody])]))
    assert raw(out, "full name") == [("Jon Berg",)]


def test_a_part_that_is_left_out_is_no_answer(ask):
    table = form([row("Member", "Member.member_no")], [LOANS])
    out = ask(
        "How many loans did each member have in the rain?", table, table, left_out=["in the rain"], means=[settle.IS_MISSING]
    )
    assert out["status"] == "not_enough" and out["rows"] == []
    assert "in the rain" in out["text"]


def test_what_the_second_look_misses_is_looked_at_more_closely(ask):
    """It is wrong about that as often as it is right, so every part gets a question of its own."""
    table = form([], [number("members", "count", "Member", is_("Member.level", "adult") | {"asked_by": "grown-ups"})])
    question = "How many grown-ups are members?"
    assert Decimal(ask(question, table, left_out=["grown-ups"])["total"]) == 3
    assert [prompt for job, prompt in ask.small if job == "counted"][-1].count('Is "grown-ups" taken care of in there?') == 1
    assert ask(question, table, table, left_out=["grown-ups"], means=[settle.IS_MISSING])["status"] == "not_enough"


def test_the_second_look_hears_which_way_was_chosen(ask):
    table = form([row("Branch", "Branch.name")], [EVERY_LOAN])
    ask("How many loans came back to each branch?", table, way=["Loan.returned_at"])
    look = next(prompt for job, prompt in ask.small if job == "look")
    assert "by Loan.returned_at (The branch where the book was brought back)" in look


def test_amounts_that_go_both_ways_are_not_simply_added_up(ask):
    """The till has 16.00 paid in and 4.00 paid back. The amounts alone make 20.00, which nobody asks for."""
    table = form([], [number("money", "total", "Till.amount")])
    total = lambda *means: Decimal(ask("How much did we take in with the till?", table, means=means)["total"])  # noqa: E731
    assert total("with paid back taken off") == 12
    assert total("only paid in") == 16
    assert total("only paid back") == 4
    rows = form([row("Member", "Member.member_no")], [number("money", "total", "Till.amount")])
    out = ask("How much did each member bring in?", rows, means=["with paid back taken off"])
    assert raw(out, "money")[:3] == [(6,), (6,), (0,)]
    assert "with paid back taken off" in out["notes"][0]
    paid = form([], [number("money", "total", "Till.amount", is_("Till.way", "paid in"))])
    assert Decimal(ask("How much was paid in?", paid)["total"]) == 16  # says which way, so there is nothing to ask
    assert not [prompt for job, prompt in ask.small if "both ways" in prompt]


def test_rows_of_what_never_happened_are_asked_about_too(ask):
    """A list of loans with a number next to each: the cancelled one is in it only if the question means it."""
    days = number("days", "total", "Loan.due_on - Loan.lent_on")
    table = form([row("Loan", "Loan.loan_no", only=[when("Loan.lent_on")])], [days])
    out = ask("For how long was each book lent in 2025?", table, took_place=True)
    assert [r["raw"]["loan no"] for r in out["rows"]] == ["L1", "L2", "L3", "L4", "L5", "L6"]


def test_a_number_that_the_question_does_not_say_is_refused(ask):
    table = form([row("Member")], [EVERY_LOAN], keep=[("loans", "above", "5")])
    assert ask("Which members have many loans?", table, table)["rows"] == []


# ---------- is one request enough? ----------


@pytest.fixture
def lacks(library, monkeypatch):
    """What one simple request has nothing of. The replies are to the small questions, if there are any."""
    domain = Domain(library["domain"])

    def asked(question, about, *filters, give="list", measure=None, show=(), means=(), took_place=False, missing=()):
        def model(job, prompt, schema, *_, think=True):
            asked.jobs.append(job)
            if job == "said":
                return {w: ask_table.MISSING if w in missing else ask_table.THERE for w in schema["properties"]}
            return small(job, schema["properties"], means, took_place)

        asked.jobs = []
        monkeypatch.setattr(ask_table, "ask_model", model)
        monkeypatch.setattr(settle, "ask_model", model)
        request = {"about": about, "give": give, "measure": measure, "show": list(show), "filters": list(filters)}
        return ask_table.lacks(question, domain, request | {"order_by": None, "first": 0}, ADMIN, date.fromisoformat(TODAY))

    return asked


def test_one_request_that_holds_everything_is_enough(lacks):
    member = ("member.member_no", "is", "M1")
    assert lacks("Which complaints did M1 make?", "Complaint", member, show=["complaint_no", "made_on"]) == []
    assert lacks.jobs == []  # nothing to doubt, so the model is not asked


def test_what_one_request_gets_wrong_without_anybody_noticing(lacks):
    """Each of these is a request without a mistake in it, and the answer would be another one than the person wants."""
    assert lacks("How much did we take in with the till?", "Till", give="total", measure="amount") == ["way"]
    assert lacks("How much was paid in?", "Till", ("way", "is", "paid in"), give="total", measure="amount") == []
    in_2025 = ("lent_on", "within", (date(2025, 1, 1), date(2025, 12, 31)))
    assert lacks("How many loans were there in 2025?", "Loan", in_2025, give="count", took_place=True) == ["state"]
    assert lacks("How many books were lent in 2025?", "Loan", in_2025, give="count") == ["books"]
    assert lacks("How many members do we have?", "Member", give="count", means=[settle.THOSE_OF_TODAY]) == ["today"]
    assert lacks("How many members did we ever have?", "Member", give="count", means=[settle.OVER_AS_WELL]) == []
    assert lacks("Which branches close after January?", "Branch", ("closed_on", "after", date(2026, 1, 31))) == ["closed_on"]
    fees = {"show": ["loan_no", "fee"]}  # a part of it may have been paid already
    assert lacks("Which loans still have to be paid?", "Loan", **fees, means=[settle.STILL_OPEN]) == ["what is still open"]
    assert lacks("What did each loan cost?", "Loan", **fees) == []


def test_a_list_with_the_same_name_in_many_rows(lacks):
    """Who paid how much: a list of loans has Jon Berg in it three times, and nobody adds that up."""
    fees = {"show": ["member.full_name", "fee"]}
    assert lacks("Who paid how much in fees?", "Loan", **fees, means=["each member"]) == ["fee of each member"]
    assert lacks("Which loans had a fee, and who paid it?", "Loan", **fees, means=["each loan"]) == []
    assert lacks("Which fees did Jon Berg pay?", "Loan", ("member.full_name", "is", "Jon Berg"), **fees) == []
    assert "counted" not in lacks.jobs  # all rows are his, so there is nothing to ask


def test_a_word_of_the_question_that_the_request_has_nothing_of(lacks):
    member = ("member.member_no", "is", "M1")
    asked = "Which complaints did M1 make, and at which branch?", "Complaint", member
    assert lacks(*asked, show=["complaint_no"], missing=["branch"]) == ["branch"]
    assert lacks(*asked, show=["complaint_no"]) == [] and lacks.jobs == ["said"]


# ---------- a question that is read more than once ----------


@pytest.fixture
def read(library, monkeypatch):
    """Asks a question, with the form of every reading."""
    now, one_reading = threading.local(), ask_table.request

    def request(*given):
        now.turn = given[-1]
        return one_reading(*given)

    def asked(question, *forms):
        asked.prompts = {}

        def model(job, prompt, schema, data_class="internal", think=True):
            if job != "table":
                return small(job, schema["properties"])
            asked.prompts[now.turn], table = prompt, forms[now.turn]
            return {"why": f"reading {now.turn + 1}", "table": {"missing": table} if isinstance(table, str) else table}

        monkeypatch.setenv("READINGS", "3")
        monkeypatch.setattr(ask_table, "request", request)
        monkeypatch.setattr(ask_table, "ask_model", model)
        monkeypatch.setattr(settle, "ask_model", model)
        return answer(question)

    return asked


def test_two_readings_with_the_same_result_are_the_answer(read):
    """They do not have to be the same table. The one that shows more is kept."""
    short, more = (
        form([row("Member", *show)], [EVERY_LOAN]) for show in (["Member.member_no"], ["Member.member_no", "Member.level"])
    )
    out = read("How many loans did each member have?", short, more)
    assert out["request"]["readings"] == 2 and out["request"]["why"] == "reading 2"
    assert raw(out, "member no", "loans")[:2] == [("M1", 3), ("M2", 3)] and not any("less sure" in n for n in out["notes"])


def test_a_third_reading_decides(read):
    members, two_kinds = form([row("Member")], [EVERY_LOAN]), form([row("Member.level")], [EVERY_LOAN])
    out = read("How many loans did each member have?", two_kinds, members, members)
    assert out["request"]["readings"] == 3 and len(out["rows"]) == 5
    assert out["notes"][-1].endswith("one time it took it another way: reading 1")
    first = [read.prompts[turn].split("\n\n")[1].partition(":")[0] for turn in range(3)]
    assert len({*first}) == 3  # every reading gets the classes in another order


def test_three_readings_with_three_results_are_no_answer(read):
    rows = [form([row(each)], [EVERY_LOAN]) for each in ("Member", "Member.level", "Book")]
    out = read("How many loans did each have?", *rows)
    assert (out["status"], out["stopped_at"], out["rows"]) == ("cannot", "compare the readings", [])
    assert "total" not in out and out["text"].endswith("reading 1\nreading 2\nreading 3")


def test_no_answer_twice_is_none(read):
    nothing = "there is no word for a shoe size"
    assert read("What is the shoe size of each member?", nothing, nothing)["request"]["readings"] == 2
    members = form([row("Member", "Member.member_no")])
    assert read("What is the shoe size of each member?", nothing, members, nothing)["status"] == "not_enough"


def test_a_simple_question_is_read_twice_as_well(read, monkeypatch):
    """Two requests, and no mistake in either. If they come to different results, the question was not as simple as it looks."""
    simple = {"why": "", "filters": [], "give": "count", "measure": None, "show": [], "order_by": None, "order": None}
    monkeypatch.setenv("TABLES", "on")
    complaints = form([], [number("complaints", "count", "Complaint")])
    for second in ("Complaint", "Member"):
        both = [simple | {"about": about, "first": 0, "left_out": [], "asked": []} for about in ("Complaint", second)]
        monkeypatch.setattr(one_request, "request", lambda *given, both=both: both[given[-1]])
        out = read("How many complaints were there?", complaints, complaints)
        assert out["text"].startswith("3 complaints") if second == "Complaint" else out["request"]["readings"] == 2
        assert Decimal(out["total"]) == 3


def an_answer(*rows, nothing=(), **more):
    return {"rows": [{"raw": r} | ({"nothing": True} if n in nothing else {}) for n, r in enumerate(rows)]} | more


def test_when_two_results_are_the_same():
    same = compare.same_result
    list_of = an_answer({"name": "Eva", "loans": 3}, {"name": "Jon", "loans": 1}, total="4")
    more = an_answer({"who": "Jon", "n": 1, "city": "Oslo"}, {"who": "Eva", "n": 3, "city": "Bergen"})
    assert same(an_answer({"loans": 4}, total="4"), list_of) is list_of  # a number, and the same number with what is behind it
    assert same(an_answer({"name": "Eva", "loans": 3}, {"name": "Jon", "loans": 1}), more) is more
    assert not same(more, an_answer({"name": "Eva", "loans": 1}, {"name": "Jon", "loans": 3}))  # the same values, swapped
    assert not same(list_of, an_answer({"name": "Eva", "loans": 3}, {"name": "Jon", "loans": 1}, total="2"))
    assert same(an_answer({"share": Decimal("0.4")}), an_answer({"part": Decimal(40), "part#unit": "%"}))
    assert same(an_answer(), an_answer())
    late = an_answer({"name": "Eva", "days": 3, "late": 3}, {"name": "Jon", "days": 5, "late": 5})
    assert same(late, an_answer({"name": "Eva", "due": "1 May", "late": 3}, {"name": "Jon", "due": "2 May", "late": 5}))
    assert not same(late, an_answer({"name": "Eva", "late": 3}, {"name": "Jon", "late": 4}))
    assert same(an_answer({"n": 2, "name": "Eva"}, {"n": 2, "name": "Jon"}, total="2"), an_answer({"x": "Eva"}, {"x": "Jon"}))
    ones = [an_answer({"name": who, "loans": 0}, nothing=[0]) for who in ("Eva", "Jon")]
    assert not same(*ones) and same(ones[0], ones[0])  # who never borrowed anything: only the names tell the two apart


# ---------- how an answer is compared with a known one ----------


def test_a_known_answer_may_be_written_in_another_way():
    found = [{"month": date(2025, m, 1), "month#by": "month", "net": Decimal(v)} for m, v in ((1, "1.005"), (2, "2"))]
    for known in ([["1", "1.01"], ["2", "2"]], [["2025 01", "1.01"], ["2025 02", "2"]], [["january", "1.01"], ["february", "2"]]):
        assert evaluate.same_rows(known, found)
    assert not evaluate.same_rows([["1", "1.02"], ["2", "2"]], found)
    assert not evaluate.same_rows([["1", "1.01"]], found)
    assert evaluate.same_rows([["eva", "0"]], [{"who": "Eva", "claims": None}])


def test_two_years_next_to_each_other_or_one_below_the_other():
    years = [{"year": date(y, 1, 1), "year#by": "year", "fees": n, "change": c} for y, n, c in ((2024, 40, None), (2025, 50, 25))]
    assert evaluate.same_rows([["40", "50", "25"]], years) and evaluate.same_rows([["25", "50", "40"]], years)
    assert not evaluate.same_rows([["40", "50"]], years) and not evaluate.same_rows([["40", "50", "20"]], years)
    assert not evaluate.same_rows([["40", "50"]], [{"who": "Eva", "fees": 40}, {"who": "Jon", "fees": 50}])


# ---------- on the page ----------


def test_with_a_dictionary_there_is_nothing_to_review(library):
    web = TestClient(app)
    assert web.get("/api/state").json()["sources"][0]["stage"] == "signed"
    assert web.post("/api/sources/library-db/suggest").json()["stage"] == "signed"


# ---------- what new companies taught ----------


def test_a_link_is_compared_with_another_one(ask):
    """A loan that came back to another branch than the one it was picked up at."""
    for word, other in (("Loan.returned_at", "Loan.lent_at"), ("Loan.returned_at.name", "Loan.lent_at.name")):
        elsewhere = form([row("Loan", "Loan.loan_no", only=[filtered(word, "is not", [other])])])
        assert shown(ask("Which loans came back to another branch?", elsewhere)) == [("L2",), ("L4",)]
    same = form([row("Loan", "Loan.loan_no", only=[is_("Loan.returned_at", "Loan.lent_at")])])
    assert shown(ask("Which loans came back to the same branch?", same)) == [("L1",), ("L3",), ("L8",)]


def test_only_things_of_one_kind_are_compared(ask):
    odd = form([row("Loan", "Loan.loan_no", only=[is_("Loan.member", "Loan.book")])])
    ask("Which loans are odd?", odd, "no words")
    assert "Loan.member cannot be compared with Loan.book" in [p for job, p in ask.small if job == "table"][1]


def test_the_one_on_the_edge_gets_a_question_of_its_own(ask):
    """L3 came back on the very day it was due. Whether that is late is for the question to say."""
    late = form([row("Loan", "Loan.loan_no", only=[filtered("Loan.returned_on", "after", "Loan.due_on")])])
    assert shown(ask("Which loans came back late?", late)) == [("L2",), ("L4",)]
    assert "Say there is a loan where both are the same day" in next(p for job, p in ask.small if job == "edge")
    out = ask("Which loans came back at the last moment or later?", late, means=[settle.YES])
    assert shown(out) == [("L2",), ("L3",), ("L4",)]


def test_what_was_paid_already_is_taken_off(ask):
    """L2 paid 2 of 3 and L5 nothing. What bounced was not paid, so L4 has paid 5 of 5."""
    fees = form([row("Loan", "Loan.loan_no")], [number("fee", "total", "Loan.fee")], keep=[("fee", "above", "0")])
    out = ask("What does everybody still have to pay for which loan?", fees, means=[settle.STILL_OPEN])
    assert raw(out, "loan no", "fee") == [("L2", 1), ("L5", 1)]
    assert "with the Instalment.amount of the instalments for it taken off" in out["notes"][0]
    assert raw(ask("What do the loans cost?", fees), "loan no", "fee")[:2] == [("L1", 1), ("L2", 3)]


def test_a_payment_is_for_all_lines_together(ask):
    """The amounts stand in the lines of a loan, and the instalments are for the whole loan."""
    by_line = lambda *rows: form([*rows], [number("open", "total", "Charge.amount")])  # noqa: E731
    out = ask("What is still open per loan?", by_line(row("Loan", "Loan.loan_no")), means=[settle.STILL_OPEN])
    assert [(no, n) for no, n in raw(out, "loan no", "open") if n] == [("L2", 1), ("L5", 1)]
    out = ask("What is still open per member?", by_line(row("Member", "Member.member_no")), means=[settle.STILL_OPEN])
    assert raw(out, "member no", "open")[:2] == [("M1", 2), ("M2", 0)]
    assert Decimal(ask("What is still open?", by_line(), means=[settle.STILL_OPEN])["total"]) == 2
    for only_lines in (
        by_line(row("Charge.what")),
        form([], [number("open", "total", "Charge.amount", is_("Charge.what", "delay"))]),
    ):
        out = ask("What is still open for delays?", *[only_lines] * 3, means=[settle.STILL_OPEN])
        assert out["status"] == "cannot"
        assert any("nobody can tell what is still open of only some of its charges" in p for _, p in ask.small)
        assert ask("What did delays come to?", only_lines)["status"] == "answered"


def test_which_amount_pays_off_which_is_asked_once(library, monkeypatch):
    """At onboarding, and not anew for every question. An instalment pays off a fee, or the lines that the fee is made of."""
    asked, body = {}, library["domain"]["body"]

    def model(job, prompt, schema, think=True):
        asked.update({name: p["properties"]["pays_off"]["enum"] for name, p in schema["properties"].items()})
        return {name: {"why": "", "pays_off": "Loan.fee" if "Instalment" in name else lifetime.NOTHING_PAID} for name in asked}

    monkeypatch.setattr(lifetime, "ask", model)
    assert lifetime.pays_off(body, lifetime.can_pay(body)) == {("Instalment", "amount", "loan"): "Loan.fee"}
    assert asked["Instalment.amount and loan"] == ["the Loan, that is all Charge of it", "Loan.fee", "nothing"]
    assert not any(name.startswith("Charge") for name in asked)  # a line of a loan is a part of it, it pays nothing off
    asked.clear()
    lifetime.pays_off(body, lifetime.can_pay(body, lambda *pair: pair[-1] == "Loan.fee"))  # more was paid than that
    assert asked["Instalment.amount and loan"] == ["the Loan, that is all Charge of it", "nothing"]


def test_what_pays_more_than_it_costs_is_for_something_else(library):
    body = library["document_model"]["body"]
    of = {alias: body["tables"][alias] | body["records"][alias] for alias in body["tables"]}
    pays = "Instalment", "amount", "loan"
    assert not lifetime.pays_too_much(connect("library-db"), of, *pays, "Loan.fee")

    class Most:
        def __init__(self, more):
            self.run = lambda query: [{"more": more, "n": 4}]

    assert lifetime.pays_too_much(Most(3), of, *pays, "Loan.fee") and not lifetime.pays_too_much(Most(2), of, *pays, "Loan.fee")


def test_nothing_is_taken_off_twice(ask):
    """The table has the payments already, and a formula that takes them off."""
    numbers = [number("fees", "total", "Loan.fee"), number("paid", "total", "Instalment.amount")]
    out = ask("What is still to be paid?", form([], numbers, [("open", "fees - paid", "number")]), took_place=True)
    assert Decimal(out["total"] if "total" in out else out["rows"][0]["raw"]["open"]) == 2
    assert not any("each with an amount of its own" in p for _, p in ask.small)


def test_the_last_payment_counts_and_days_are_not_added_up(ask):
    days = number("days", "average", "Instalment.paid_on - Instalment.loan.lent_on")
    how_long = form([], [days])
    for which, right in (("last", Decimal(68) / 6), ("first", Decimal(12) / 6)):
        out = ask(
            f"How long does it take until the {which} payment?",
            how_long,
            means=[f"up to the {which} instalment"],
            took_place=True,
        )
        assert Decimal(out["total"]).quantize(Decimal("0.001")) == right.quantize(Decimal("0.001"))
    assert not any("added up for each loan first" in p for _, p in ask.small)


def test_a_share_of_the_rows_that_are_left(ask):
    """Four members borrowed something in 2025, and two of them more than once."""
    more = ("share", {"what": "loans", "test": "at least", "than": "2"})
    table = form([row("Member", "Member.member_no")], [LOANS], keep=[("loans", "at least", "1")], overall=more)
    out = ask("Of the members who borrowed something in 2025, what percentage borrowed more than once?", table)
    assert (out["total"], len(out["rows"])) == ("50", 4)
    assert out["text"].startswith("50%, that is 2 of 4 members.")
    assert "the share of them where loans at least 2" in out["request"]["table"]


def test_two_numbers_about_the_same_things_are_limited_alike(ask):
    """The members with an open loan, how many loans and what fees: one small question, and one answer for both."""
    rows = [row("Member", "Member.member_no", only=[is_("Loan.state", "open")])]
    numbers = [number("loans", "count", "Loan"), number("fees", "total", "Loan.fee")]
    out = ask("Members with open loans, how many loans and fees?", form(rows, numbers), means=[settle.FEWER])
    assert raw(out, "member no", "loans", "fees") == [("M1", 1, 1), ("M4", 1, 1)]
    assert sum("Is that worked out from every loan" in p or "Is that worked out from every Loan" in p for _, p in ask.small) == 1


def test_a_note_stands_there_once(ask):
    out = ask("How many loans came back to each branch?", form([row("Loan.returned_at", "Loan.returned_at.name")], [EVERY_LOAN]))
    assert len(out["notes"]) == len({*out["notes"]})
    assert any("in no row" in note for note in out["notes"])


def test_no_loan_sounds_like_none_of_any_kind(ask):
    """So the small question gives an example: a cancelled one, does it count? L7 is the only loan of M3."""
    never = form([row("Member", "Member.member_no")], [EVERY_LOAN], keep=[("loans", "is", "0")])
    assert shown(ask("Who has no loan?", never, took_place=True)) == [("M3", "0"), ("M5", "0")]
    assert 'Say there is only one such loan, and it was "cancelled". Does it count' in next(
        p for job, p in ask.small if job == "state"
    )
    assert shown(ask("Who never asked for a loan?", never)) == [("M5", "0")]


def test_what_is_worked_out_for_each_thing_first_takes_rows(ask):
    """ "Of the members whose first loan was in 2025": keep without rows is sent back, with what to write instead."""
    first = number("first_loan", "smallest", "Loan.lent_on")
    none = form([], [number("members", "count", "Member")], keep=[("first_loan", "is", "2025")])
    more = ("share", {"what": "loans", "test": "at least", "than": "2"})
    right = form([row("Member", "Member.member_no")], [first, EVERY_LOAN], overall=more)
    right["keep"] = [{"what": "first_loan", "test": "on or after", "day": "2025-01-01"}]
    out = ask("Of the members whose first loan was in 2025, what percentage came back for more?", none, right)
    assert out["total"].startswith("33.33")  # M1 borrowed three times, M3 and M4 once. M2 began in 2024
    assert "rows has each Member" in [p for job, p in ask.small if job == "table"][1]


def test_a_change_goes_from_one_time_to_the_next(ask):
    """From one branch to the next there is no change. From one number of a row to another one there is."""
    numbers = [number(f"in_{y}", "count", "Loan", when("Loan.lent_on", **YEAR(y))) for y in (2024, 2025)]
    branch = row("Loan.lent_at", "Loan.lent_at.name")
    wrong = form([branch], numbers, [("change", "(in_2025 - in_2024) / in_2024", "change in percent")])
    right = form([branch], numbers, [("change", "(in_2025 - in_2024) / in_2024", "percent")])
    out = ask("How did the loans of each branch change from 2024 to 2025?", wrong, right)
    assert shown(out)[0][0] == "North" and raw(out, "in 2024", "in 2025", "change")[0] == (1, 4, 300)
    assert "not one after the other in time" in [p for job, p in ask.small if job == "table"][1]


def test_a_number_is_not_counted(ask):
    """The pages of a book are a number. A count says how many different ones there are, and that is always 1."""
    book = row("Book", "Book.title")
    wrong = form([book], [EVERY_LOAN, number("pages", "count", "Book.pages")], [("per_page", "loans / pages", "number")])
    right = form([book], [EVERY_LOAN], [("per_page", "loans / Book.pages", "number")])
    out = ask("How many loans per page did each book have?", wrong, right)
    assert "Book.pages is a number already" in [p for job, p in ask.small if job == "table"][1]
    assert raw(out, "title", "loans")[0][0] == "The Long Winter"


def test_nothing_was_paid_is_not_nothing(ask):
    """L5 has a fee and no payment. Next to what is still open that row says something."""
    paid = number("paid", "total", "Instalment.amount")
    out = ask(
        "What is open on each loan?",
        form([row("Loan", "Loan.loan_no", "Loan.fee")], [paid], [("open", "Loan.fee - paid", "number")]),
    )
    rows = {r["raw"]["loan no"]: r["nothing"] for r in out["rows"]}
    assert rows["L5"] is False and rows["L7"] is True


@pytest.mark.parametrize(("says", "worth", "gap"), [(True, -12, False), (False, -42, True), (None, -42, True)])
def test_an_empty_number_is_0_only_if_the_ontology_says_so(ask, monkeypatch, says, worth, gap):
    """No discount is a discount of 0, no price yet is a gap. The pages stand for a discount here. "Bread" has none, and
    costs 30."""
    empty, pages = Domain.may_be_empty, ("Book", "pages")
    monkeypatch.setattr(Domain, "may_be_empty", lambda self, *word: word == pages or empty(self, *word))
    monkeypatch.setattr(Domain, "empty_is_zero", lambda self, *word: says if word == pages else None)
    left = number("left", "total", "Book.price - Book.price * Book.pages / 100")
    out = ask("What do all books cost if the pages were a discount, in parts of 100?", form([], [left]))
    assert Decimal(out["total"]) == worth
    assert gap == any("nothing to work out the left from" in note for note in out["notes"])


@pytest.mark.parametrize(("says", "asked"), [(None, True), (True, True), (False, False)])
def test_what_does_not_fall_with_a_cancelled_thing_is_not_asked_about(ask, monkeypatch, says, asked):
    """The charges of a cancelled loan may be void. The hours worked for a cancelled project were worked all the same."""
    monkeypatch.setattr(Domain, "part_of", lambda self, *link: says if link == ("Charge", "loan") else None)
    ask("What did all charges come to?", form([], [number("charged", "total", "Charge.amount")]))
    assert asked == any(job == "state" for job, _ in ask.small)


def test_nothing_due_is_about_what_is_due(ask):
    """The question says the state itself, "due". Then the example of one that bounced stands next to one that is due."""
    none = form([row("Member", "Member.member_no")], [number("due", "count", "Instalment")], keep=[("due", "is", "0")])
    ask("Which members have nothing due?", none, means=['only the one that is "due, not paid yet" counts'])
    asked = next(p for job, p in ask.small if job == "state")
    assert 'it was "bounced, the bank took it back". And say there is only one, and it is "due, not paid yet".' in asked


def test_an_average_over_rows_needs_rows(ask):
    """Without them all loans together were the answer, and nothing said that no average was taken."""
    none = form([], [EVERY_LOAN], overall=("average", "loans"))
    out = ask(
        "How many loans does a member have on average?", none, form([row("Member")], [EVERY_LOAN], overall=("average", "loans"))
    )
    assert out["total"] == "1.6" and "Say in rows what has a number of its own" in [p for j, p in ask.small if j == "table"][1]


def test_an_average_for_each_adds_up_what_each_has(ask):
    """The Long Winter was borrowed four times. For an average per member it counts for every one of them, so nobody asks."""
    members = number("members", "count", "Member")
    out = ask(
        "How many books does a member borrow on average?",
        form([], [EVERY_LOAN, members], [("each", "loans / members", "number")]),
    )
    assert out["rows"][0]["raw"]["each"] == Decimal("1.6")
    assert not [p for job, p in ask.small if job == "counted"]


def test_a_detail_of_the_other_thing_is_no_name(ask):
    """Loan.book is "Book.genre is cooking": code knows what is meant."""
    for says in (["Book.genre is cooking"], ["Book.genre", "cooking"], ["Loan.book.Book.genre is cooking"]):
        cooking = number("loans", "count", "Loan", is_("Loan.book", *says))
        assert ask("How many loans of cooking books were there?", form([], [cooking]))["rows"][0]["raw"]["loans"] == 2


def test_what_is_empty_can_be_said_of_one_of_many(ask):
    """ "Who has a loan that is open and never came back" is about one loan. Alone it would be about all of them."""
    out_now = is_("Loan.state", "open"), filtered("Loan.returned_on", "is empty", None)
    fine = form([row("Member", "Member.member_no", only=out_now)], [])
    assert shown(ask("Who has a loan that is open and did not come back?", fine)) == [("M1",), ("M4",)]
    ask("Who did not bring a book back?", form([row("Member", "Member.member_no", only=out_now[1:])], []), "nothing")
    assert "says nothing about all of them" in [p for job, p in ask.small if job == "table"][1]


def test_so_far_has_no_first_day(ask):
    this_year = number("loans", "count", "Loan", when("Loan.lent_on") | {"asked_by": "so far"})
    out = ask("How many loans did we have so far?", form([], [this_year]), form([], [EVERY_LOAN]))
    assert out["rows"][0]["raw"]["loans"] == 8 and "'so far' is everything" in [p for job, p in ask.small if job == "table"][1]
