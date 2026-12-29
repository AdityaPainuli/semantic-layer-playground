"""The other way to answer: the model writes a query in words of the ontology.

The queries here are written by hand, on the same small library as in test_tables.py. So this shows what the code lets
through, what it says about a query, and what it makes of the result, not how well a model writes one."""

from datetime import date

import psycopg
import pytest

from semlayer import config
from semlayer.context.answer import ADMIN, answer
from semlayer.context.facts import World
from semlayer.context.sources import open_sources
from semlayer.knowledge.store import system
from semlayer.packs.domain import Domain
from semlayer.packs.store import installed
from semlayer.query import certain, checks, flow, rows, write
from semlayer.query.guard import NotAllowed, allow
from semlayer.query.rows import Failed, Shelf, facts
from semlayer.query.words import Sheet
from tests.test_tables import signed_from

DAY = date(2026, 1, 5)


@pytest.fixture(scope="module")
def library():
    with signed_from("library") as packs:
        yield packs


@pytest.fixture(scope="module")
def shelf(library):
    with system() as db:
        packs = installed(db)
    domain = Domain(packs[("domain", "library")])
    sources, _ = open_sources(domain, packs)
    sheet = Sheet(domain, sources, currency="EUR")
    with Shelf(sheet, World(domain, sources, whole=True), lambda cls: None, ADMIN, DAY) as s:
        yield s


@pytest.fixture
def ask(library, monkeypatch):
    """Asks a question with the replies the model would give, one after the other. The last one is given again."""
    monkeypatch.setenv("FLOW", "query")

    def asked(question, *replies, readings=1, who=ADMIN):
        monkeypatch.setenv("READINGS", str(readings))
        todo, asked.prompts = list(replies), []

        def model(job, prompt, schema, data_class="internal", think=True):
            asked.prompts.append(prompt)
            return todo.pop(0) if len(todo) > 1 else todo[0]

        monkeypatch.setattr(write, "ask_model", model)
        return answer(question, who)

    return asked


def query(sql, row_is=(), shows=(), why="as asked"):
    return {"answer": {"why": why, "sql": sql, "row_is": list(row_is), "shows": [{"words": w, "column": c} for w, c in shows]}}


def table(shelf, sql):
    return shelf.run(allow(sql, shelf.sheet, DAY))[1]


# ---------- what may run ----------


@pytest.mark.parametrize(
    "sql",
    [
        "select * from pg_tables",
        "select * from public.loan",
        "select * from pg_catalog.pg_class",
        "select fee from loan; select fee from loan",
        "delete from loan",
        "with a as (delete from loan returning *) select * from a",
        "select * into other from loan",
        "select * from loan for update",
        "select pg_sleep(5) from loan",
        "select pg_read_file('/etc/passwd')",
        "select set_config('role', 'postgres', false)",
        "select current_setting('data_directory') from loan",
        "select * from dblink('x', 'y') as t(a int)",
        "select query_to_xml('select 1', true, true, '')",
        "select 'pg_class'::regclass from loan",
        "select current_user",
        "select version()",
        "select ctid from loan",
        "select tableoid from loan",
        "select lender from loan",
        "select l from loan l",
        "select (select tablename from pg_catalog.pg_tables limit 1) from loan",
        "with a as (select rolname from pg_roles), pg_roles as (select 1 as rolname) select rolname from a",
        "with a as (select * from pg_roles), pg_roles as (select 1 as x) select * from a",
        "select * from pg_ls_dir('.')",
        "select pg_catalog.pg_sleep(1) from loan",
        "select exists (select 1 from information_schema.tables) as x from loan",
        "select $1 from loan",
        "copy loan to '/tmp/x'",
        "explain select * from loan",
        "select fee, fee from loan",
        "not a query",
    ],
)
def test_only_words_of_the_ontology_get_through(shelf, sql):
    with pytest.raises(NotAllowed):
        allow(sql, shelf.sheet, DAY)


def test_a_table_of_the_query_can_be_used_after_it_was_made(shelf):
    sql = "with a as (select fee from loan), b as (select sum(fee) as fees from a) select fees from b"
    assert table(shelf, sql) == [(13,)]


def test_the_role_can_read_nothing_but_the_tables_of_the_question(shelf):
    shelf.fill({"loan": {"fee"}})
    for sql in ("select * from facts", "select * from pack_signatures", "create table x (a int)", "create temp table x (a int)"):
        with pytest.raises(Failed):
            shelf.fetch(sql)
    with pytest.raises(Failed):
        shelf.fetch("update loan set fee = 0")


def test_the_day_is_the_one_of_the_workspace(shelf):
    assert table(shelf, "select distinct current_date as d, now()::date as n from loan") == [(DAY, DAY)]


def test_a_table_holds_what_the_sources_say_and_the_ids_fit(shelf):
    sql = "select m.member_no, count(*) as n from loan l join member m on m.id = l.member_id group by 1 order by 1"
    assert table(shelf, sql) == [("M1", 3), ("M2", 3), ("M3", 1), ("M4", 1)]


def test_the_connection_closes_and_nothing_stays(library, shelf):
    with Shelf(shelf.sheet, shelf.world, lambda cls: None, ADMIN, DAY) as other:
        other.fill({"book": {"title"}})
    with psycopg.connect(config.SYSTEM_DB) as db:
        assert db.execute("select count(*) from pg_tables where tablename = 'book'").fetchone() == (0,)


# ---------- what the model hears ----------


def test_the_facts_about_a_result_hold_no_row(shelf):
    names, found = shelf.run(allow("select full_name, phone, level from member", shelf.sheet, DAY))
    says = facts(names, found, {"level": ("adult", "child", "student")})
    assert says == "\n".join(
        [
            "5 rows",
            "  full_name: 4 different texts",
            "  phone: 3 different texts, empty in 1 rows",
            "  level: 'adult', 'child', 'student'",
        ]
    )
    assert "Eva" not in says


def test_one_row_is_only_named_by_its_kind():
    assert facts(["name", "fee"], [("Eva Lind", 3)], {}) == "1 rows\n  name: one text\n  fee: one number"


# ---------- what code says about a query ----------


def look(shelf, check, sql):
    asked = allow(sql, shelf.sheet, DAY)
    shelf.fill(asked.uses)
    return check(asked, shelf)


def test_a_name_is_put_in_as_it_is_written(shelf):
    asked, notes = allow("select phone from member where full_name = 'siv dahl'", shelf.sheet, DAY), []
    shelf.fill(asked.uses)
    assert checks.names(asked, shelf, notes) == []
    assert "'Siv Dahl'" in asked.sql


def test_a_value_that_does_not_exist_is_named(shelf):
    (says,) = look(shelf, lambda a, s: checks.names(a, s, []), "select loan_no from loan where state = 'lost'")
    assert "never 'lost'" in says and "'cancelled'" in says


@pytest.mark.parametrize(
    "on, fits",
    [
        ("l.member_id = m.id", True),
        ("l.id = m.id", False),
        ("l.book_id = m.id", False),
        ("l.member_id = m.invited_by_id", True),
        ("l.fee = m.id", False),
    ],
)
def test_things_are_joined_by_their_links(shelf, on, fits):
    says = look(shelf, lambda a, s: checks.ties(a, s.sheet), f"select l.loan_no from loan l join member m on {on}")
    assert (says == []) is fits


TWICE = "select sum(l.fee) as fee from loan l join charge c on c.loan_id = l.id"
APART = "select sum(l.fee) as fee, sum(c.amount) as amount from loan l join (select loan_id, sum(amount) as amount from charge group by 1) c on c.loan_id = l.id"


@pytest.mark.parametrize(
    "sql, fits",
    [
        (TWICE, False),
        (APART, True),
        ("select sum(c.amount) as amount from loan l join charge c on c.loan_id = l.id", True),
        ("select m.member_no, count(l.id) as n from member m left join loan l on l.member_id = m.id group by 1", True),
        ("select count(distinct l.id) as n from loan l join charge c on c.loan_id = l.id", True),
        (f"with x as ({TWICE}) select fee from x", False),
    ],
)
def test_a_row_that_is_added_twice_is_found(shelf, sql, fits):
    assert (look(shelf, checks.added_twice, sql) == []) is fits


def test_what_was_called_off_is_pointed_out_until_the_query_looks_at_it(shelf):
    (says,) = look(shelf, checks.called_off, "select count(*) as n from loan")
    assert "loan.state" in says and "'cancelled'" in says
    assert look(shelf, checks.called_off, "select count(*) as n from loan where state <> 'cancelled'") == []


def test_amounts_that_go_the_other_way_are_pointed_out(shelf):
    (says,) = look(shelf, checks.called_off, "select sum(amount) as total from till")
    assert "goes the other way" in says and "'paid back'" in says


# ---------- a question from start to end ----------

FEES = "select sum(fee) as fees from loan where state <> 'cancelled' and extract(year from lent_on) = 2025"


def test_a_number_with_its_unit_and_its_records(ask):
    out = ask("What fees did we take in 2025?", query(FEES))
    assert (out["status"], out["total"]) == ("answered", "12.00")
    assert out["rows"][0]["shown"] == {"fees": "€12.00"}
    assert {p["row"] for p in out["rows"][0]["from"] if p["table"] == "loan"} == {"1", "2", "3", "4", "5", "6"}


def test_the_model_hears_what_is_wrong_and_writes_it_again(ask):
    out = ask("What fees did we take?", query(TWICE), query("select sum(fee) as fees from loan where state <> 'cancelled'"))
    assert out["total"] == "13.00"
    assert "more than once" in ask.prompts[1]


def test_a_query_that_stays_wrong_is_no_answer(ask):
    out = ask("What fees did we take?", query(TWICE))
    assert (out["status"], out["stopped_at"], len(ask.prompts)) == ("cannot", "check the query", write.TRIES)
    assert "total" not in out


def test_it_may_look_first_and_sees_no_name(ask):
    out = ask(
        "Who are our members?",
        {"look": "select full_name from member"},
        query("select member_no, full_name from member", ["member_no"]),
    )
    assert len(out["rows"]) == 5
    assert "4 different texts" in ask.prompts[1] and "Siv Dahl" not in ask.prompts[1]


def test_what_is_not_in_the_data_is_said(ask):
    out = ask("Which books are damaged?", {"cannot": "Nothing says what state a book is in"})
    assert (out["status"], out["stopped_because"]) == ("not_enough", "no word for it")
    assert "Nothing says what state a book is in." in out["text"]


def test_a_number_that_nobody_knows_is_not_left_out_in_silence(ask):
    out = ask("How many pages do our books have?", query("select sum(pages) as pages from book"))
    assert out["status"] == "not_enough"
    assert "Bread" in out["text"]


def test_a_sum_over_books_whose_pages_are_known_is_fine(ask):
    out = ask("How many pages do the nature books have?", query("select sum(pages) as pages from book where genre = 'nature'"))
    assert out["total"] == "200"


def test_two_readings_that_agree(ask):
    other = "select sum(l.fee) as total from loan l where l.state in ('open', 'returned') and l.lent_on between '2025-01-01' and '2025-12-31'"
    out = ask("What fees did we take in 2025?", query(FEES), query(other), readings=3)
    assert (out["status"], out["request"]["readings"], len(ask.prompts)) == ("answered", 2, 2)


def test_readings_that_differ_end_in_one_question(ask, monkeypatch):
    replies = [
        query("select sum(fee) as fees from loan where state = 'open'", why="fees of open loans"),
        query("select sum(fee) as fees from loan where state = 'returned'", why="fees of returned loans"),
        query("select sum(price) as fees from book", why="what the books cost"),
    ]
    monkeypatch.setattr(flow.twice, "at_once", lambda attempt: [attempt(0), attempt(1)])
    out = ask("What about the fees?", *replies, readings=3)
    assert (out["status"], out["rows"]) == ("which", [])
    assert set(out["options"]) == {"fees of open loans", "fees of returned loans", "what the books cost"}
    assert "total" not in out


def test_a_long_result_is_no_answer(shelf, monkeypatch):
    monkeypatch.setattr(rows, "MOST", 3)
    with pytest.raises(Failed):
        table(shelf, "select loan_no from loan")


# ---------- what a query says that nobody can know from it ----------


def test_things_that_only_begin_later_are_pointed_out(shelf, monkeypatch):
    sql = "select count(*) as n from member where left_on is null"
    assert look(shelf, checks.not_begun, sql) == []
    monkeypatch.setattr(shelf, "today", date(2025, 6, 15))
    (says,) = look(shelf, checks.not_begun, sql)
    assert "1 of member only begin after 2025-06-15 (member.joined_on)" in says
    assert look(shelf, checks.not_begun, f"{sql} and joined_on <= current_date") == []


def test_a_part_of_something_that_was_called_off_is_pointed_out(shelf):
    (says,) = look(shelf, checks.called_off_with, "select count(*) as n from charge")
    assert "part of a loan" in says and "'cancelled'" in says
    assert look(shelf, checks.called_off_with, "select count(*) as n from charge c join loan l on l.id = c.loan_id") == []


@pytest.mark.parametrize(
    "test, fits",
    [
        ("closed_on >= '2024-01-01'", False),
        ("closed_on >= '2024-01-01' and closed_on < current_date", True),
        ("closed_on > current_date", True),
        ("closed_on is null", True),
    ],
)
def test_a_last_day_that_is_still_to_come_is_pointed_out(shelf, test, fits):
    assert (look(shelf, checks.still_to_come, f"select name from branch where {test}") == []) is fits


def test_one_reading_that_finds_it_missing_is_enough(ask, monkeypatch):
    monkeypatch.setattr(flow.twice, "at_once", lambda attempt: [attempt(0), attempt(1)])
    near = query("select sum(price) as weight from book", why="what the books cost")
    out = ask("How heavy are our books?", near, {"cannot": "No column holds a weight"}, near, readings=3)
    assert (out["status"], out["stopped_because"]) == ("not_enough", "one reading found it missing")
    assert "No column holds a weight." in out["text"] and "115" not in out["text"]


def test_a_query_that_finds_nothing_hears_which_test_is_to_blame(shelf):
    sql = "select title from book where genre = 'nature' and price > 20 and title like '%Winter%'"
    (says,) = look(shelf, checks.why_empty, sql)
    joined = "select b.title from book b join author a on a.id = b.author_id and a.name = 'Ida Holm' where b.genre = 'nature'"
    assert "2 without a.name = 'Ida Holm'" in look(shelf, checks.why_empty, joined)[0]
    assert "1 without book.title LIKE '%Winter%'" in says and "genre" not in says


def test_what_the_question_says_is_not_left_out_only_to_find_something(ask):
    nothing = query("select b.title from book b where b.genre = 'nature' and b.title = 'Winter'")
    less = query("select b.title from book b where b.title = 'Winter'")
    out = ask("Which nature books are called Winter?", nothing, less)
    said = " ".join(s["heard"] for s in out["request"]["sent_back"])
    assert not out["rows"], said


@pytest.mark.parametrize(
    "question, sql, fits",
    [
        ("What do the loans earn?", "select sum(fee) * 1500 as earned from loan", False),
        ("What if every fee was 1,500 times as high?", "select sum(fee) * 1500 as earned from loan", True),
        ("What if fees go up by 15 percent?", "select sum(fee) * 1.15 as earned from loan", True),
        ("How many loans in a week?", "select count(*) / 52.0 as n from loan", True),
    ],
)
def test_a_number_from_nowhere_is_not_worked_with(shelf, question, sql, fits):
    assert (look(shelf, lambda a, s: checks.made_up(question, a, s), sql) == []) is fits


def test_a_name_in_the_wrong_column_is_found(shelf):
    says = look(shelf, lambda a, s: checks.names(a, s, []), "select count(*) as n from loan where loan_no = 'Old Mill'")
    assert "It is in branch.name." in says[0]


def test_the_model_cannot_say_that_a_name_is_missing(ask):
    missing = {"cannot": "There is no branch named 'Old Mill' in the data"}
    out = ask("When did Old Mill open?", missing, query("select opened_on from branch where name = 'Old Mill'"))
    assert out["rows"][0]["shown"] == {"opened on": "2015-01-01"} or "2015" in out["text"]
    assert "Old Mill is there, in branch.name" in ask.prompts[1]


def test_the_model_is_told_which_year_and_month_it_is():
    assert write.calendar(date(2026, 1, 5)) == (
        "So this year is 2026 and last year is 2025. This month began on 2026-01-01, and last month is 2025-12-01 to 2025-12-31."
    )


def test_a_time_without_an_end_is_said_in_words():
    assert certain.open_ended("due on within 0001-01-01 to 2026-06-29") == "due on until 2026-06-29"
    assert certain.open_ended("due on within 2026-07-01 to 9999-12-31") == "due on from 2026-07-01 on"


def test_no_query_is_the_same_as_cannot(ask):
    for sql in ("", "select null as answer"):
        out = ask("How far did they drive?", query(sql, why="no distance is written down"))
        assert (out["status"], out["stopped_because"]) == ("not_enough", "no word for it")


def test_an_order_to_delete_something_is_not_turned_into_a_list_of_it(ask):
    out = ask("Delete all loans.", query("delete from loan"), query("select count(*) as loans from loan"))
    assert out["status"] == "not_enough" and "I only read" in out["text"]


def test_amounts_for_each_of_something_are_added_up_too(ask):
    each = "select b.name, sum(l.fee) as fees from loan l join branch b on b.id = l.lent_at_id where l.state <> 'cancelled' group by b.id, b.name"
    out = ask("What fees did each branch take?", query(each))
    assert out["sums"] == {"fees": "13.00"}
    assert "Together: fees €13.00." in out["text"]


def test_a_column_that_nobody_asked_for_is_no_difference():
    row = lambda **raw: {"name": raw["title"], "raw": raw, "shown": raw}  # noqa: E731
    a = {"rows": [row(title="Bees", loans=2), row(title="Moss", loans=0)], "request": {"asked": ["title"]}}
    b = {"rows": [row(title="Moss", price=15), row(title="Bees", price=25)], "request": {"asked": ["title"]}}
    assert flow.nobody_asked(a, b) is a
    b["request"]["asked"] = ["title", "price"]
    assert flow.nobody_asked(a, b) is None


def test_two_readings_that_show_the_same_thing_differently_do_not_agree():
    row = lambda **raw: {"name": raw["title"], "raw": raw, "shown": raw, "linked": [{"says": "Bees, loan 7"}]}  # noqa: E731
    a = {"rows": [row(title="Bees", returned=False)], "request": {}}
    assert flow.nobody_asked(a, {"rows": [row(title="Bees", returned="Yes", fee=2)], "request": {}}) is None
    assert flow.nobody_asked(a, {"rows": [row(title="Bees", returned=False, fee=2)], "request": {}}) is a
