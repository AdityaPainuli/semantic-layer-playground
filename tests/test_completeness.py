"""When there is not enough data, the person hears what is missing and gets no answer. One group of tests per check."""

from datetime import date

import pytest

from semlayer import config
from semlayer.context import ask as question
from semlayer.context import completeness
from semlayer.context.answer import ADMIN, answer, not_covered, person, work
from semlayer.context.ask import EXTRA, MISREAD, NO_WORD, OTHER_SUM, SAME, SECOND, WANTED
from tests.conftest import look
from tests.test_documents import data

HEAD = "There is not enough data to answer that."
YEAR = [date(2026, 1, 1), date(2026, 12, 31)]


def month(n, last):
    return [date(2026, n, 1), date(2026, n, last)]


@pytest.fixture
def w(domain, named):
    """The words of the ontology by their meaning, as seen from a class."""

    def word(cls, meaning):
        end = named(meaning)
        return next(w for w in domain.words(cls) if domain.end_of(cls, w) == end)

    return word


@pytest.fixture
def ask(packs, monkeypatch):
    """A request in ontology words, straight to the code. No model. "only" leaves one source, as if the other never existed."""

    def run(about, filters=(), give="count", measure=None, show=(), actor=ADMIN, only=None, order=None, first=0):
        some = {key: p for key, p in packs.items() if not only or key[0] != "document_model" or key[1] == only}
        request = {"why": "", "about": about, "give": give, "measure": measure, "show": list(show), "filters": list(filters)}
        by, how = order or (None, None)
        with monkeypatch.context() as m:
            if only:
                m.setitem(config.WORKSPACE, "source", [config.source(only)])
            return work(
                packs and domain_of(some), some, request | {"order_by": by, "order": how, "first": first}, actor, config.today()
            )

    return run


def domain_of(packs):
    from semlayer.packs.domain import Domain

    return Domain(packs[("domain", config.WORKSPACE["domain"])])


def refused(out, *says):
    """No answer, not even a part of one, and the reason is said."""
    assert out["status"] == "not_enough" and out["text"].startswith(HEAD), out["text"]
    assert "total" not in out and not out.get("sums")
    for s in says:
        assert s in out["text"], out["text"]


@pytest.fixture
def bill(named):
    return named("bill.amount")


@pytest.fixture
def pay(named):
    return named("payment.amount")


@pytest.fixture
def used(packs):
    """The word for the electricity used. Only the PDFs have it, and the model made up its name."""
    fields = packs[("document_model", "paper-bills")]["body"]["fields"]
    return next(k.partition(".")[2] for k, f in fields.items() if "Units consumed" in f.get("labels", []))


# ---------- words ----------


def test_a_source_that_was_never_connected_leaves_a_word_nobody_gives(ask, domain, bill):
    """The case this began with: without the payments every bill looked unpaid, and the sum looked fine."""
    left = next(iter(domain.metrics))
    refused(ask(bill[0], give="total", measure=left, only="paper-bills"), "No source here has any payments.")
    assert ask(bill[0], give="total", measure=left)["status"] == "not_enough"  # two sources disagree on one bill


def test_the_pdfs_alone_can_answer_what_they_hold(ask, w, bill, named):
    """A check that is too strict is wrong too. The bills of Tulsi Gas are all on paper, with everything this needs."""
    company = w(bill[0], "company.name")
    assert ask(bill[0], [(company, "is", "Tulsi Gas")], only="paper-bills")["total"] == "3"
    out = ask(bill[0], [(company, "is", "Tulsi Gas")], give="total", measure=bill[1], only="paper-bills")
    assert out["status"] == "answered"


def test_a_word_only_one_source_has(ask, named, w, bill):
    kind = w(bill[0], "company.kind")
    refused(ask(bill[0], [(kind, "is", "electricity")], only="paper-bills"), "No source here has the", "of a")
    assert ask(bill[0], [(kind, "is", "electricity")])["total"] == "8"


def test_a_source_that_is_set_up_but_not_signed(packs, domain, bill):
    """It may hold anything, so nobody can say what is missing."""
    some = {key: p for key, p in packs.items() if key[1] != "paper-bills"}
    request = {"why": "", "about": bill[0], "give": "count", "measure": None, "show": [], "filters": []}
    out = work(domain, some, request | {"order_by": None, "order": None, "first": 0}, ADMIN, config.today())
    refused(out, "paper-bills is not connected yet")


# ---------- files ----------


def page(path, *lines):
    p = data.Page()
    for n, line in enumerate(lines):
        p.text_at(18, 24 + 9 * n, line)
    p.output(str(path))


def test_a_new_file_nobody_has_read_yet(folder, ask, bill, pay):
    page(folder / "new.pdf", "Something", "Total: 12")
    refused(ask(bill[0]), "new.pdf is new or changed, and has not been read yet, and it may belong in this answer.")
    assert ask(pay[0])["total"] == "22"  # no payment was ever read from a PDF


def test_a_file_that_was_read_and_is_gone(folder, ask, bill):
    (folder / "skylark-2277-2026-10.pdf").unlink()
    refused(ask(bill[0]), "skylark-2277-2026-10.pdf is no longer in the folder")


def test_a_held_file_matters_unless_it_names_someone_else(folder, ask, w, bill):
    page(folder / "meter card.pdf", "Sahya Water", "Meter card", "Reading: 118")
    look()
    company = w(bill[0], "company.name")
    refused(ask(bill[0]), "meter card.pdf is held")
    refused(ask(bill[0], [(company, "is", "Sahya Water")]), "meter card.pdf is held")
    other = ask(bill[0], [(company, "is", "Skylark Mobile")])
    assert other["total"] == "7" and any("It names Sahya Water, so it changes nothing here" in n for n in other["notes"])


def test_a_filter_on_a_linked_date_skips_no_check(folder, ask, w, bill):
    opened = w(bill[0], "account.opened")
    old = [(opened, "before", date(2030, 1, 1))]
    before = ask(bill[0], old)["text"]
    page(folder / "new.pdf", "Something", "Total: 12")
    assert "new.pdf" not in before
    refused(ask(bill[0], old), "new.pdf is new or changed")


def test_a_member_does_not_hear_the_name_of_a_file(folder, ask, bill):
    page(folder / "letter to anita.pdf", "A letter", "Total: 12")
    look()
    out = ask(bill[0], actor=person("Leela Rao"))
    refused(out, "One file could not be used, and it may belong in this answer.")
    assert "anita" not in str(out).lower()


# ---------- records ----------


def test_a_bill_that_lies_only_partly_in_the_time_asked_for(ask, w, bill, named):
    company, period = w(bill[0], "company.name"), named("bill.period")[1]
    october = [(company, "is", "Skylark Mobile"), (period, "within", month(10, 31))]
    out = ask(bill[0], october, give="total", measure=bill[1])
    refused(out, "It is unclear if 4", "only a part of the", "7 Sep 2026 to 6 Oct 2026")
    assert len(out["rows"]) == 4  # the bills in doubt are shown


def test_a_filter_on_a_value_nobody_knows(ask, w, pay, owner):
    """The client adds a code that nobody has explained yet. It may well mean gas, so the payments may count."""
    owner("update vendors set cat = 'Z' where id = 5", "update vendors set cat = 'O' where id = 5")
    kind = w(pay[0], "company.kind")
    out = ask(pay[0], [(kind, "is", "gas")], give="total", measure=pay[1])
    refused(out, "It is unclear if", "because the service category is not known")
    assert any("could not be read" in g for g in out["gaps"])


def test_an_empty_number_is_not_a_doubt(ask, named, pay):
    """Most payments carry no bill number. That is normal, and says that they are not the one asked for."""
    number = named("payment.bill number")[1]
    assert ask(pay[0], [(number, "is", "KV-2610-9118")])["total"] == "1"


# ---------- numbers ----------


def test_both_values_are_shown_when_the_sources_disagree(ask, w, bill, named):
    company, period = w(bill[0], "company.name"), named("bill.period")[1]
    december = [(company, "is", "Nimbus Fibernet"), (period, "within", month(12, 31))]
    for how in ({"give": "total", "measure": bill[1]}, {"give": "list", "show": [bill[1]]}):
        out = ask(bill[0], december, **how)
        refused(out, "The sources disagree", "₹1,179.00 (client-db", "₹1,197.00 (nimbus-4417-2026-12.pdf)")
    assert ask(bill[0], december)["total"] == "1"  # there is one bill, whatever its amount


def test_a_sum_needs_every_number(ask, w, bill, used):
    kind = w(bill[0], "company.kind")
    out = ask(bill[0], [(kind, "is", "electricity")], give="total", measure=used)
    refused(out, "is not known for 4 of 8")
    assert "745" not in out["text"]  # what the other four add up to


def test_a_list_says_what_it_lacks_but_a_single_fact_has_to_be_there(ask, named):
    person_, phone = named("person.phone")
    name = named("person.name")[1]
    everyone = ask(person_, give="list", show=[phone])
    assert everyone["status"] == "answered" and any("is not known for 1 of 3" in n for n in everyone["notes"])
    refused(ask(person_, [(name, "is", "Leela Rao")], give="list", show=[phone]), "is not known for Leela Rao")


# ---------- order ----------


def test_an_unknown_value_could_be_the_largest(ask, w, bill, used):
    kind = w(bill[0], "company.kind")
    top = {"give": "list", "show": [used], "order": (used, "largest first"), "first": 1}
    refused(ask(bill[0], [(kind, "is", "electricity")], **top), "could come first")


def test_a_dispute_that_cannot_change_who_is_first(ask, w, bill):
    top = {"give": "list", "show": [bill[1]], "order": (bill[1], "largest first"), "first": 1}
    out = ask(bill[0], **top)
    assert out["status"] == "answered" and "1,888.00" in out["text"]
    company = w(bill[0], "company.name")
    refused(ask(bill[0], [(company, "is", "Nimbus Fibernet")], **top), "is in dispute", "could come first")


# ---------- time ----------


@pytest.mark.parametrize(
    "first, last, hole",
    [
        ("2026-09-01", "2026-11-30", None),
        ("2026-08-01", "2026-11-30", "before 1 Sep 2026"),
        ("2026-11-01", "2026-12-31", "after 30 Nov 2026"),
        ("2025-01-01", "2025-12-31", "before 1 Sep 2026"),
        ("0001-01-01", "9999-12-31", None),  # so far: the next one is not due yet
    ],
)
def test_time_asked_by_period(first, last, hole):
    line = [(date(2026, m, 1), date(2026, m, d), date(2026, m + 1, 15)) for m, d in ((9, 30), (10, 31), (11, 30))]
    first, last = completeness.span("within", [date.fromisoformat(first), date.fromisoformat(last)])
    assert completeness.missing(line, first, last, date(2026, 12, 24), True) == ([hole] if hole else [])


def test_a_hole_between_two_bills_and_a_bill_that_should_be_here_by_now():
    line = [(date(2026, m, 1), date(2026, m, d), date(2026, m + 1, 15)) for m, d in ((6, 30), (9, 30))]
    hole = "between 1 Jul 2026 and 31 Aug 2026"
    assert completeness.missing(line, None, None, date(2026, 11, 1), False) == [hole]
    assert completeness.missing(line, None, None, date(2026, 12, 24), False) == [hole, "after 30 Sep 2026"]
    asked = date(2026, 8, 1), date(2026, 8, 31)  # due in August: one of the missing ones would have been
    assert completeness.missing(line, *asked, date(2026, 11, 1), False) == [hole]
    assert completeness.missing(line, date(2026, 10, 1), date(2026, 10, 31), date(2026, 11, 1), False) == []


def test_time_the_bills_do_not_cover(ask, w, bill, named):
    kind, period = w(bill[0], "company.kind"), named("bill.period")[1]
    power = lambda days: ask(bill[0], [(kind, "is", "electricity"), (period, "within", days)], give="total", measure=bill[1])  # noqa: E731
    assert power(month(10, 31))["total"] == "2707.00"
    refused(power(YEAR), "before 1 Jul 2026", "before 1 Sep 2026", "after 30 Nov 2026")
    refused(power(month(12, 31)), "after 30 Nov 2026")


def test_so_far_includes_the_bill_whose_period_is_still_running(ask, w, bill, named):
    """Nimbus Fibernet bills December at its start. Up to today that bill counts, a part of it does not lie in the future."""
    company, period = w(bill[0], "company.name"), named("bill.period")[1]
    today = config.today()
    assert ask(bill[0], [(period, "within", [date(1, 1, 1), today])])["total"] == "25"
    assert ask(bill[0], [(company, "is", "Nimbus Fibernet"), (period, "within", [date(2026, 12, 1), today])])["total"] == "1"


def test_time_the_list_of_payments_does_not_cover(ask, pay, named):
    paid = named("payment.date")[1]
    in_time = lambda days: ask(pay[0], [(paid, "within", days)], give="total", measure=pay[1])  # noqa: E731
    assert in_time(month(10, 31))["status"] == "answered"
    refused(in_time(YEAR), "only start on 11 Aug 2026")
    refused(in_time(month(6, 30)), "only start on 11 Aug 2026")


# ---------- leftovers ----------


def test_a_payment_without_its_bill_says_that_a_bill_is_missing(ask, w, bill, pay):
    """With the database alone nothing in the bills looks wrong. Two payments do: their bills exist only on paper."""
    company = w(bill[0], "company.name")
    out = ask(bill[0], [(company, "is", "Skylark Mobile")], only="client-db")
    refused(out, "2 payments fit no", "may be missing", "₹399.00")
    assert ask(bill[0], [(company, "is", "Skylark Mobile")])["total"] == "7"
    shop = ask(pay[0], [(w(pay[0], "company.name"), "is", "Corner Grocer")], give="total", measure=pay[1])
    assert shop["total"] == "3637.00"  # a shop that sends no bills is no hole


def test_a_payment_that_fits_two_bills(ask, domain, bill, owner):
    """Two bills of one account with the same amount and day. The payment could be for either, so both stay unsure."""
    owner(
        "insert into inv_mst select 9001, conn_id, 'X-1', '2026-12-07', '2026-12-08', due_dt, amt, curr, created_at from inv_mst where inv_id = 2006;"
        "insert into inv_mst select 9002, conn_id, 'X-2', '2026-12-09', '2026-12-10', due_dt, amt, curr, created_at from inv_mst where inv_id = 2006",
        "delete from inv_mst where inv_id in (9001, 9002)",
    )
    left = next(iter(domain.metrics))
    refused(ask(bill[0], give="total", measure=left), "could belong to more than one")


# ---------- none ----------


def test_none_is_only_an_answer_when_it_is_sure(ask, domain, w, bill, pay, named):
    company, late = w(bill[0], "company.name"), "overdue"
    assert late in domain.terms_of(bill[0])
    none = ask(bill[0], [(company, "is", "Sahya Water"), (late, "is", "yes")])
    assert (none["status"], none["total"]) == ("answered", "0") and "were checked" in none["text"]
    who, how = w(pay[0], "person.name"), named("payment.method")[1]
    assert ask(pay[0], [(who, "is", "Leela Rao"), (how, "is", "card")], give="total", measure=pay[1])["total"] == "0"
    refused(ask(bill[0], [(company, "is", "Corner Grocer")]), "No source has")  # it sends no bills at all


# ---------- the question ----------


def test_a_part_of_the_question_that_nothing_covers():
    refused(not_covered([("by cheque", NO_WORD)]), 'Nothing here is about "by cheque".')
    refused(not_covered([("paid on 1 Dec 2026 to 31 Dec 2026", MISREAD)]), "I am not sure that you mean that")
    out = not_covered([("average", OTHER_SUM)])
    assert out["status"] == "cannot" and out["text"].startswith("I cannot work that out.")


def fill(cls, show, filters=(), give="list"):
    """A form the model filled in. A filter is a name or a number, or a first and a last day."""

    def test(of):
        if isinstance(of, str):
            return {"test": "is", "value": of}
        return {"test": "within", "first_day": str(of[0]), "last_day": str(of[1])}

    form = {"about": cls, "filters": [{"word": f"{cls}.{word}"} | test(of) for word, of in filters], "give": give}
    form |= {"measure": "none", "show": [f"{cls}.{w}" for w in show], "order_by": "none", "order": "none", "first": 0}
    return "question", lambda schema: {"why": "", "request": form}


def look_again(meant=SAME, left_out=()):
    """What the second look says of it."""

    def reply(schema):
        out = {"left_out": [{"part": part, "reason": why} for part, why in left_out]}
        for key, value in (("meant", meant), ("shown", EXTRA)):
            if key in schema["properties"]:
                out[key] = dict.fromkeys(schema["properties"][key]["properties"], value)
        return out

    return "look", reply


@pytest.fixture
def model(domain, monkeypatch):
    """A model that gives these replies in this order. Returns the request and every prompt it got."""

    def run(text, *replies):
        prompts, left = [], list(replies)

        def ask(job, prompt, schema, *_, **__):
            prompts.append(prompt)
            expected, reply = left.pop(0)
            assert job == expected
            return reply(schema)

        monkeypatch.setattr(question, "ask", ask)
        out = question.request(text, domain, config.today(), ADMIN)
        assert not left, "it was asked less often than expected"
        return out, prompts

    return run


def test_a_question_that_fits_no_words_twice(model, bill):
    """The model gets one chance to put a mistake right. After that nobody guesses."""
    wrong = fill(bill[0], [], give="total")
    out, prompts = model("What is the total?", wrong, wrong)
    assert "could not put this question in words" in out["cannot"] and "left_out" not in out
    assert "That does not work: a total needs a measure" in prompts[1]


def test_a_filter_read_of_something_else_gets_one_more_try(model, bill, pay, named):
    """The bill of December is not a payment made in December."""
    december, paid_on, period = month(12, 31), named("payment.date")[1], named("bill.period")[1]
    first, second = fill(pay[0], [paid_on], [(paid_on, december)]), fill(bill[0], [period], [(period, december)])
    out, prompts = model("Who paid the December bill?", first, look_again(MISREAD), second, look_again())
    assert (out["about"], out["left_out"]) == (bill[0], [])
    assert "says it of something else" in prompts[2] and f"every {pay[0]} that belongs to it" in prompts[2]
    out, _ = model("Who paid the December bill?", first, look_again(MISREAD), first, look_again(MISREAD))
    refused(not_covered(out["left_out"]), "1 Dec 2026 to 31 Dec 2026", "I am not sure that you mean that")


# ---------- the end of an account number, the only part that is kept ----------

ACCOUNT = "whose is the account ending in 2277"


@pytest.mark.parametrize("part", ["ending 2277", "account that ends with 2277", "the last four digits are 2277", "xx2277"])
def test_the_model_says_that_no_word_fits_the_end_of_a_number(model, domain, named, part):
    """It had filled in the right number itself, and it really is all of it."""
    cls, number = named("account.number")
    out, _ = model(ACCOUNT, fill(cls, [number], [(number, "2277")]), look_again(left_out=[(part, NO_WORD)]))
    assert out["left_out"] == []
    assert question.in_ontology(domain, cls, out["filters"][0]) == f"{cls}.{number} ends in 2277"


@pytest.mark.parametrize(
    "part", ["card ending 2277", "not the one ending 2277", "ending 1907", "ending 2277 in October", "full account number"]
)
def test_anything_more_than_the_end_of_a_number_is_left_out(model, named, part):
    cls, number = named("account.number")
    twice = [fill(cls, [number], [(number, "2277")]), look_again(left_out=[(part, NO_WORD)])] * 2
    out, prompts = model(ACCOUNT, *twice)
    assert out["left_out"] == [(part, NO_WORD)] and f"it leaves out '{part}'" in prompts[2]


def test_the_end_of_a_number_the_model_is_not_sure_of(model, named, bill):
    """It may be the number of something else. And a bill number is kept as a whole, so its end is not all of it."""
    cls, number = named("account.number")
    ending = [("ending 2277", NO_WORD)]
    out, _ = model(ACCOUNT, *[fill(cls, [number], [(number, "2277")]), look_again(MISREAD, ending)] * 2)
    assert ending[0] in out["left_out"]
    written = named("bill.number")[1]
    out, _ = model(ACCOUNT, *[fill(bill[0], [written], [(written, "2277")]), look_again(left_out=ending)] * 2)
    assert out["left_out"] == ending


@pytest.mark.parametrize("typed", ["2277", "ending in 2277", "xx2277", "9100 442277", "last 4 digits 2277"])
def test_only_the_number_is_taken_from_what_the_model_writes(domain, named, typed):
    """The question says "ends in", the model writes "ending in". The number is the same."""
    cls, number = named("account.number")
    f = {"word": f"{cls}.{number}", "test": "is", "value": typed}
    assert question.value(domain, cls, f, " whose number ends in 2277 ") == ("is", "2277")
    with pytest.raises(question.Unclear, match="does not write '2277'"):
        question.value(domain, cls, f, " whose number ends in 1907 ")


def test_a_second_try_hears_that_only_the_end_is_kept(domain):
    """The model took "the meter finishing in 9118" for the year 9118."""
    (hint,) = question.ends("latest bill for the meter finishing in 9118", domain)
    assert "is 9118" in hint
    assert not [*question.ends("how much was billed in 2026, and is 500 still open", domain)]


# ---------- what was done, and to what ----------


def test_who_paid_is_not_whose_account_it_is(model, domain, named, bill, pay):
    """The model showed the holder of the account. Now the payments are next to the bill, or there is no answer."""
    left, holder = next(iter(domain.metrics)), next(w for w in domain.words(bill[0]) if w.endswith(named("person.name")[1]))
    for text in ("Who paid the bill?", "Who pays the bill?", "whose payment was it"):
        out, prompts = model(text, fill(bill[0], [holder]), look_again())
        will_get = prompts[1].split("the person will get")[-1]
        assert out["show"] == [holder, left] and f"every {pay[0]} that belongs to it" in will_get
    out, prompts = model("How much was paid?", *[fill(bill[0], [], give="count")] * 2)
    assert "nothing in it is about 'paid'" in prompts[1]
    refused(not_covered(out["left_out"]), 'I am not sure what you mean with "paid".')


def test_what_was_done_is_in_the_request_already(model, domain, named, bill, pay):
    left, due = next(iter(domain.metrics)), named("bill.due")[1]
    for text, form in [("Which payments were paid?", fill(pay[0], [pay[1]])), ("Is it paid?", fill(bill[0], [left]))]:
        out, _ = model(text, form, look_again())
        assert out["left_out"] == [] and len(out["show"]) == 1
    out, _ = model("When is the bill due?", fill(bill[0], [due]), look_again())
    assert out["show"] == [due]


def test_what_was_done_to_something_no_rule_ties_to_it(model, bill, named):
    """Nothing about a bill says when the account was opened, unless the request asks for the account."""
    form = fill(bill[0], [bill[1]])
    out, _ = model("What was the bill of the account opened in 2021?", form, form)
    refused(not_covered(out["left_out"]), 'I am not sure what you mean with "opened".')


# ---------- a second question ----------


def test_a_second_question_is_only_one_if_the_answer_lacks_it(model, bill, named):
    """A list and what it adds up to come in one answer."""
    form, more = fill(bill[0], [bill[1], named("bill.due")[1]]), look_again(left_out=[("their total", SECOND)])
    out, prompts = model("Which bills are there, and their total?", form, more, ("twice", lambda _: {"their total": "yes"}))
    assert out["left_out"] == [] and "the sum of each number" in prompts[-1]
    out, _ = model("Which bills are there, and the weather?", form, more, ("twice", lambda _: {"their total": "no"}))
    assert not_covered(out["left_out"])["status"] == "cannot"


def test_only_the_words_that_are_asked_for_have_to_be_known(model, bill, used, named):
    due = named("bill.due")[1]
    asked = lambda schema: {"left_out": [], "shown": {due: WANTED, used: EXTRA}}  # noqa: E731
    out, _ = model("When are the bills due?", fill(bill[0], [due, used]), ("look", asked))
    assert out["asked"] == [due]


def test_no_question_gets_a_part_of_an_answer(signed):
    """Whatever the reason, a refusal carries no number of its own."""
    out = answer("What is the total still due across all our bills?")
    refused(out, "The sources disagree")
    assert "4,597.50" not in out["text"] and "4597" not in str({k: v for k, v in out.items() if k != "sql"})
