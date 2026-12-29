"""From a question that one request cannot hold to a table: several numbers next to each other, one for each thing, or
worked out from others.

The answer to any such question is a table. So the model does not cut the question into queries, and it does not say how
they are joined. It says what one row is, which numbers stand in it, and which rows stay. Every number is a small request
of its own, with its own filters. table.py finds the links between them, and combine.py works every number out on its own
before it puts them side by side.

Everything else is as in ask.py. The words come from closed lists, a name or a number has to be in the question, code
writes down what the table will hold, and the model compares that with the question once more. Where the question can mean
two things, the model gets one small question about just that, see settle.py.
"""

import json

from semlayer.audit.steps import note, step
from semlayer.context import ask, calendar, formula, links
from semlayer.context.ask import DAY, NAMES, NONE, NUMBER, NUMBERS, Unclear
from semlayer.context.formula import Wrong
from semlayer.context.said import Said
from semlayer.context.settle import Doubts
from semlayer.context.table import (
    APART,
    CHANGE,
    EACH_ROW,
    EVERYTHING,
    FORMULAS,
    ITSELF,
    KEEP,
    ORDER,
    OVER_ALL,
    PERCENT,
    PERCENT_CHANGE,
    ROWS,
    RUNS,
    SO_FAR,
    TODAY,
    Node,
    Number,
    Table,
    called_by,
    called_off,
    check,
    gets,
    on_the_way,
    open_ended,
)
from semlayer.context.twice import turned
from semlayer.context.wording import plural
from semlayer.models.router import TEXT, one_of, shape
from semlayer.models.router import ask as ask_model
from semlayer.values import norm

TRIES = 3  # another one only helps if it runs into something else than the one before
NAME = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,40}$"}
FORMULA = {"type": "string", "pattern": formula.WRITTEN}
QUOTE = {"type": "string", "pattern": "^[^()\\[\\]{}]{1,120}$"}  # some words of the question, and no thoughts about them
BY = (ITSELF, "day", "weekday", "month", "quarter", "year")
GIVES = ("count", "total", "average", "smallest", "largest")
TESTS = ("is", "is not", "above", "below", "at least", "at most")
DATES = ("before", "after", "on or before", "on or after")
OPEN = ("after, or empty", "on or after, or empty")
BACKGROUND = "it only says why they ask"

PROMPT = """Turn a question into a table, using only the words of this ontology. You say what is in the table, code works it out.

{classes}

A link leads to the words of the other thing: Loan.member.city is the city of the member of a loan.

Today is {today}. {calendar}
The person asking is {who}.

Question: {question}

First decide what one row of the answer is. Then which numbers stand in each row. Records are tied to their row by code, so never say how.

- why: what one row is, what the person wants to know, and every detail of the question that narrows it down.
- conditions: one for each of these details. A condition does nothing until a row or a number names it.
    name: a short name for it.
    asked_by: the words of the question that ask for it, copied. What no words ask for is no condition.
    word, test and the rest: see below. The word is one of the thing that the detail is about, whatever you count: Author.name for loans of the books of one author. Code finds the way.
    done_in, instead of a word: for a detail that no single record shows, such as the last, the most, more than twice, never or on average. It names the part below in which you take care of it.
- rows: what one row is. Empty only if the answer is one number that is counted or worked out, or a few of them next to each other. For what is written down somewhere, such as a phone number or a date, the row is the thing it belongs to, and show has the word.
    each: a class or a link for one row per thing, such as Member. A word for one row per different value, such as Book.genre: all books of one genre share a row then.
    by: the day, weekday, month, quarter or year that a date is in. Otherwise itself.
    show: the words to show of the thing, first the ones that name it, then what the person wants to see. Words of its links are fine too. Empty for a value.
    only: the names of the conditions that say which of them get a row.
    Two entries give one row for every pair that belongs together, such as each Member with each Book.
- numbers: what is worked out for each row.
    name: a short name for it.
    give: count, total, average, smallest or largest.
    of: for a count the class whose records are counted, or a word to count its different values. Otherwise a word, or a sum of words of one record: Loan.days * Loan.fee_per_day, or Loan.returned_on - Loan.lent_on for the days it took.
    only: the names of the conditions for the records that go into this number. A period goes with every number it is meant for.
    over: "each row". Or "everything" for one number over all records whatever the row, such as the whole that a share is taken of.
- formulas: worked out from the numbers above by name, or from words of the row: late / loans, or today - Loan.due_on for a number of days. A formula only sees its own row. as: number. Or percent if the question wants a percentage, code multiplies by 100 then. Or running total to add the rows up one after the other. Or change, or change in percent, to the row before, such as from each month to the next.
- keep: only the rows for which this holds, such as loans at least 3. Without any means loans is 0. A day from above is compared with a day, or is within a first and a last day.
- order_by, order, first: a name from above or a word of the row, when the question asks for the most, the least, the last or the top few. first is how many rows, 0 means all.
- first_of_each: only for the best one within each group. For the most borrowed book of each branch it is Branch, with rows for each Branch and each Book, and first is 1. Otherwise none.
- over_all_rows: only when the person wants one number instead of the rows. How many rows there are, what share of all rows they are, or the average, total, smallest or largest of a name from above. Or the share of these rows for which one more thing holds, with what, test and than as in keep: first say which ones are meant, then what some of them did. Otherwise none.
- If the ontology has no words for something the question needs, give only "missing" and say what it lacks. Never take another word for it.

The tests of a condition:
    is, is not: the names the way the question writes them, or listed values. Several in one condition mean any of them. Or another link or word of the same record: Loan.returned_to is not Loan.lent_at is a loan that came back to another branch.
    within: a date from a first day to a last day, both included. What has happened since a day ends today.
    before, after, on or before, on or after: a date and a day. Or a date and another date of the same record, such as Loan.returned_on after Loan.due_on.
    after, or empty; on or after, or empty: for an end that is still to come or has not been set.
    more than n days after, at most n days before and so on: how far a date is from another date of the same record, or from today. Loan.returned_on more than n days after Loan.due_on, with n 7, is more than a week late.
    runs on, runs within: for a word that ends in .runs, the time in which a thing holds. Member.runs runs on today: whoever is a member now. Runs within: at some time between two days.
    above, below, at least, at most, is: a number. Or a number and another number of the same record, such as Shelf.books at least Shelf.places.
    is empty, is not empty: whether anything is written there.

How it looks for a library:
"How many books did each member borrow in 1998, and how many of them came back late?" conditions: in_1998, asked by "in 1998": Loan.lent_on within 1998-01-01 to 1998-12-31. late, asked by "came back late": Loan.returned_on after Loan.due_on. rows: each Member, show Member.full_name. numbers: borrowed = count of Loan, only in_1998. late_ones = count of Loan, only in_1998 and late.
"What share of the loans came back late?" conditions: late. No rows. numbers: late_ones = count of Loan, only late. loans = count of Loan. formulas: share = late_ones / loans as percent.
"How much did the fees grow from 1997 to 1998?" conditions: in_1997 and in_1998. No rows, because a formula only sees its own row. numbers: before = total of Loan.fee, only in_1997. after = total of Loan.fee, only in_1998. formulas: growth = (after - before) / before as percent.
"How many loans are there per genre?" rows: each Book.genre. numbers: loans = count of Loan.
"How many loans were there in each month of 1998, and how many up to then?" conditions: in_1998. rows: each Loan.lent_on by month. numbers: loans = count of Loan, only in_1998. formulas: so_far = loans as running total.
"Which members never borrowed anything?" conditions: never, asked by "never", done in keep. rows: each Member. numbers: loans = count of Loan. keep: loans is 0.
"How many books does a member borrow on average?" conditions: average, asked by "on average", done in over_all_rows. rows: each Member. numbers: loans = count of Loan. over_all_rows: average of loans.
"Of the members who borrowed something in 1998, what percentage borrowed more than once that year?" conditions: in_1998. more, asked by "more than once", done in over_all_rows. rows: each Member. numbers: loans = count of Loan, only in_1998. keep: loans at least 1. over_all_rows: share, what loans, test at least, than 2.
"What share of all loans do the three busiest members have?" conditions: top, asked by "three busiest", done in order_by and first. rows: each Member. numbers: loans = count of Loan. all_loans = count of Loan over everything. formulas: share = loans / all_loans as percent. order_by loans, largest first, first 3. over_all_rows: total of share.
"Which books does Eva Lind have now, and who wrote them?" conditions: now, asked by "have now": Loan.state is open. eva, asked by "Eva Lind": Member.full_name is Eva Lind. rows: each Book, show Book.title, only now and eva. each Author, show Author.name."""

LOOK = """{prompt}

You answered:
{reply}

This is what the person will get:
{gets}

Look at the question once more.
- left_out: every part of the question that this does not answer, in a few words of the question, with the reason:
    {no_word}: a detail that narrows down what they want, and the ontology has no word or no listed value for it. So the table ignores it or takes something else for it.
    {second}: something else that is asked as well, and that is not in what the person gets.
    {other_sum}: the question wants something this does not work out, such as a reason, a forecast, or a number at another level.
    {background}: a remark about why they ask or what happened before. Without it they would want the same.
    {covered}: what the person gets does answer it, or it changes nothing, such as "we" or "please".
  Empty if the whole question is answered.{more}"""
SAID = """
- said: the question writes these words, and nothing in the table is called that. For each:
    {there}: the person gets it all the same
    {missing}: they ask for it and do not get it
    {not_asked}: they do not ask for it, it only stands in the question"""

UNSAID = """Someone asks: {question}

They will get this: {gets}

The question also writes the words below, and nothing in the answer is called that. For each:
    {there}: the person gets it all the same
    {missing}: they ask for it and do not get it
    {not_asked}: they do not ask for it, it only stands in the question"""
THERE, MISSING, NOT_ASKED = "it is in there", "asked for and missing", "not asked for"

SURE = """Is that what the person wants to know, or does it only say why they ask or what happened before? Put aside what only says that. If the rest can be answered with the words of the ontology, give the table for the rest. If not, give missing again."""

UNUSED = """the question says {words}, and nothing in your table uses that. If it says what the person wants, put it in. If it does not, give the same answer again"""


# ---------- the form ----------


def every(domain):
    """{Class.word: its kind} for every word, also those one link away. Links are words too."""
    out = {f"{cls}.{w}": kind for cls in domain.classes for w, kind in domain.words(cls, 1).items()}
    out |= {f"{cls}.{RUNS}": RUNS for cls in domain.classes if domain.runs(cls)}
    return out | {f"{cls}.{link}": "link" for cls in domain.classes for link in domain.refs(cls)}


def for_conditions(domain):
    """The words of the thing itself, because code finds the way to it. Those behind a link are there only if two of them
    lead to the same class: Loan.lent_at.city and Loan.returned_to.city."""
    out = {}
    for name, kind in every(domain).items():
        cls, _, word = name.partition(".")
        link, _, rest = word.partition(".")
        to = domain.refs(cls).get(link) if rest else None
        if not to or to == cls or len(links.ways(domain, cls, to)) > 1:
            out[name] = kind
    return out


def has_a_name(domain, name):
    """Is this a link to something that a person calls by a name or a number? Then Loan.member can be compared with one."""
    cls, _, link = name.partition(".")
    return link in domain.refs(cls) and bool(called_by(domain, domain.refs(cls)[link], []))


def can_be_empty(domain, name):
    """May a record have nothing there? Not if the ontology says that every one has it."""
    cls, _, word = name.partition(".")
    first, _, rest = word.partition(".")
    to = domain.refs(cls).get(first)
    about = domain.classes[cls]["refs"][first] if to else domain.field(cls, first)
    return not about.get("required") or bool(to and rest) and can_be_empty(domain, f"{to}.{rest}")


def form(domain):
    words, fit = every(domain), for_conditions(domain)
    terms = [f"{cls}.{term}" for cls in domain.classes for term in domain.terms_of(cls)]

    def of(*kinds):
        found = [w for w, kind in fit.items() if kind in kinds]
        return [*found, *(w for w in fit if "called" in kinds and has_a_name(domain, w))]

    def listed(w):
        cls, _, word = w.partition(".")
        return domain.field(*domain.end_of(cls, word)).get("values")

    def some(item, most, least=1):
        return {"type": "array", "items": item, "minItems": least, "maxItems": most}

    said = {"name": NAME, "asked_by": QUOTE}
    tests = [
        shape({**said, "word": one_of(w), "test": one_of("is", "is not"), "value": some(one_of(*listed(w)), len(listed(w)))})
        for w in of("enum")
        if listed(w)
    ]
    dates, amounts = of("date"), of(*NUMBERS)
    for kinds, how, value in [
        (("bool", "term"), ["is"], {"value": one_of("yes", "no")}),
        ((*NAMES, "called"), ["is", "is not"], {"value": some(TEXT, 8)}),
        (("date", "period"), ["within"], {"first_day": DAY, "last_day": DAY}),
        (("date",), DATES, {"value": {"anyOf": [DAY, one_of(*dates)]}}),
        (("date",), OPEN, {"value": DAY}),
        (("date",), APART, {"value": one_of(*dates, TODAY), "n": NUMBER}),
        ((RUNS,), ["runs on"], {"value": DAY}),
        ((RUNS,), ["runs within"], {"first_day": DAY, "last_day": DAY}),
        (NUMBERS, TESTS, {"value": {"anyOf": [NUMBER, one_of(*amounts)]}}),
    ]:
        if fitting := [*of(*kinds), *(terms if "term" in kinds else [])]:
            tests.append(shape({**said, "word": one_of(*fitting), "test": one_of(*how), **value}))
    if empty := [w for w, kind in fit.items() if kind != RUNS and can_be_empty(domain, w)]:
        tests.append(shape({**said, "word": one_of(*empty), "test": one_of("is empty", "is not empty")}))
    tests.append(shape({**said, "done_in": one_of(KEEP, ORDER, FORMULAS, ROWS, OVER_ALL)}))
    only = some(NAME, 6, 0)
    things = [*domain.classes, *(w for w, kind in words.items() if kind == "link")]
    plain = [w for w, kind in words.items() if kind not in ("link", RUNS)]
    row = shape({"each": one_of(*things, *plain), "by": one_of(*BY), "show": some(one_of(*plain), 8, 0), "only": only})
    number = {"name": NAME, "give": one_of(*GIVES), "of": FORMULA, "only": only, "over": one_of(EACH_ROW, EVERYTHING)}
    keep = shape({"what": FORMULA, "test": one_of(*TESTS), "than": FORMULA})
    keep_day = shape({"what": FORMULA, "test": one_of(*DATES), "day": DAY})
    keep_within = shape({"what": FORMULA, "test": one_of("within"), "first_day": DAY, "last_day": DAY})
    overall = shape({"give": one_of(*GIVES, "share"), "of": NAME})
    share = shape({"give": one_of("share"), "what": FORMULA, "test": one_of(*TESTS), "than": FORMULA})
    table = shape(
        {
            "conditions": some({"anyOf": tests}, 12, 0),
            "rows": some(row, 6, 0),
            "numbers": some(shape(number), 8, 0),
            "formulas": some(
                shape({"name": NAME, "is": FORMULA, "as": one_of("number", PERCENT, SO_FAR, CHANGE, PERCENT_CHANGE)}), 6, 0
            ),
            "keep": some({"anyOf": [keep, keep_day, keep_within]}, 4, 0),
            "order_by": FORMULA,
            "order": one_of("smallest first", "largest first", NONE),
            "first": {"type": "integer", "minimum": 0, "maximum": 100},
            "first_of_each": FORMULA,
            OVER_ALL: {"anyOf": [shape({"give": one_of(NONE)}), overall, share]},
        }
    )
    return shape({"why": TEXT, "table": {"anyOf": [table, shape({"missing": TEXT})]}})


def described(domain):
    """The ontology for this form: every class with its own words, and where its links lead. One text for each class."""
    out = []
    for cls, spec in domain.classes.items():
        lines = [f"{cls}: {spec['description']}"]
        for word, kind in domain.words(cls, 0).items():
            about = domain.metrics.get(word) or domain.field(cls, word)
            values = f" One of: {', '.join(about['values'])}." if about.get("values") else ""
            empty = f" Empty means: {about['empty']}." if about.get("empty") else ""
            gone = f" The amounts with {' or '.join(about['taken_off'])} go the other way." if about.get("taken_off") else ""
            ends = f", with {cls}.{word}.start and {cls}.{word}.end" if kind == "period" else ""
            lines.append(f"  {cls}.{word} ({kind}{ends}): {about.get('description', '')}{values}{gone}{empty}")
        if runs := domain.runs(cls):
            until = "that day still counts" if runs["last_day_counts"] else "that day no longer counts"
            lines.append(f"  {cls}.{RUNS} (time): from {cls}.{runs['from']} to {cls}.{runs['until']}, {until}.")
        lines += [f"  {cls}.{term} (yes or no): {t['definition']}" for term, t in domain.terms_of(cls).items()]
        for link, to in domain.refs(cls).items():
            about = spec["refs"][link]
            empty = f" Empty means: {about['empty']}." if about.get("empty") else ""
            lines.append(f"  {cls}.{link} (link to one {to}): {about.get('description', '')}{empty}")
        out.append("\n".join(lines))
    return out


# ---------- the question ----------


@step("pick words for a table")
def request(question, domain, today, actor, turn=0):
    """A Table, or a dict that says why there is none: "cannot", or the parts that are "left_out". Every turn is a reading of
    its own, with everything in another order, see twice.py."""
    member = f'{actor["name"]}. "I", "me" and "my" mean {actor["name"]}'
    who = "an admin, who asks for everyone" if actor["role"] == "admin" else member
    days = {"today": f"{today:%A} {today}", "calendar": calendar.told(today)}
    prompt = PROMPT.format(classes="\n\n".join(turned(described(domain), turn)), who=who, question=question, **days)
    doubts, schema, fine = Doubts(question, domain, today, Said(question, domain, actor), turn), form(domain), None
    problems = []
    while True:
        reply = ask_model("table", prompt, schema, "personal", think=False)
        out, problem = understood(prompt, reply, domain, doubts)
        if not problem and not fine and not isinstance(out, dict) and (unused := doubts.said.unused_in(out)):
            fine, problem = out, UNUSED.format(words=" and ".join(f'"{w}"' for w in unused))
        elif problem and fine:
            out, problem = fine, ""  # that one was right after all
        if not problem or problem in problems or len(problems) == TRIES - 1:
            note(table=out if isinstance(out, dict) else gets(domain, out))
            return out
        problems.append(problem)
        note(tried_again_because=problem)
        again = SURE if problem == SURE else f"That does not work: {problem}. Give the full answer again."
        prompt += f"\n\nYou answered:\n{json.dumps(reply, ensure_ascii=False)}\n{again}"


def lacks(question, domain, request, actor, today):
    """What the question writes out and the one request has nothing of. Two checks that cost little, and at most one small
    question. "Claims by policy number" can come back as a count of claims, and then only the words give it away."""
    for word, test, _ in request["filters"]:
        if test == "after" and domain.type_of(request["about"], word) == "date" and domain.may_be_empty(request["about"], word):
            return [word]  # "still running" also means those without an end, and one request cannot say that
    if request["measure"] and domain.empty_means(request["about"], request["measure"]):
        return [request["measure"]]  # nothing there is no gap then, and one request takes it for one
    for word in domain.taken_off(request["about"]) if request["measure"] and "." not in request["measure"] else ():
        if word not in [f[0] for f in request["filters"]]:
            return [word.replace("_", " ")]  # it would add up what came in and what was paid back
    said, one = Said(question, domain, actor), Node(request["about"], list(request["filters"]))
    unsaid, doubts = said.not_among(used_in_request(domain, request)), Doubts(question, domain, today, said)
    found = ask.gets(domain, request) + filters_of(domain, request)
    for (cls, word), (values, _) in called_off(domain, [one]).items():
        if doubts.not_counted(cls, word, values, [found]):
            return [word.replace("_", " ")]
    if open_ended(domain, one, [request["measure"], request["order_by"]]) and doubts.only_current(one.cls, [found]):
        return ["today"]
    amounts = [w for w in (request["measure"], *request["show"]) if w and "." not in w and domain.type_of(one.cls, w) == "money"]
    for number in (Number(w, "total", one, w) for w in amounts[:1]):
        if doubts.still_open(Table("", [], [number], [], []), number, f"- {found}"):
            return ["what is still open"]
    for other, word in same_name_twice(domain, request):
        if doubts.added_up(request["about"], other, word.replace("_", " ")):
            return [f"{word.replace('_', ' ')} of each {plural(other, 1)}"]
    if request["give"] == "count" and (other := [c for c in said.counted() if c != request["about"]]):
        return [plural(c, 2) for c in other]
    if not unsaid:
        return []
    with step("is it all in there"):
        prompt = UNSAID.format(question=question, gets=found, there=THERE, missing=MISSING, not_asked=NOT_ASKED)
        choices = one_of(THERE, MISSING, NOT_ASKED)
        reply = ask_model("said", prompt, shape(dict.fromkeys(unsaid, choices)), "personal", think=False)
        note(found=reply)
    return [word for word in unsaid if reply[word] == MISSING]


def same_name_twice(domain, r):
    """[(class, amount)]: a list of records that shows an amount of each, and the name of something that can have many of these
    records. Not if the list is about a single one of them anyway."""
    cls, words = r["about"], [w for w in dict.fromkeys([*r["show"], r["order_by"]]) if w]
    amounts = [w for w in words if "." not in w and domain.type_of(cls, w) in NUMBERS]
    ends = [domain.end_of(cls, w) for w in words if "." in w]
    others = [end for end, last in ends if domain.type_of(end, last) in NAMES or last in domain.key_words(end)]
    single = {domain.end_of(cls, word)[0] for word, test, _ in r["filters"] if test == "is" and "." in word}
    others = [other for other in dict.fromkeys(others) if other != cls and other not in single]
    return [(other, amounts[0]) for other in others] if amounts and r["give"] == "list" else []


def used_in_request(domain, r):
    cls, terms = r["about"], domain.terms_of(r["about"])
    words = [w for w in (*r["show"], r["measure"], r["order_by"], *(f[0] for f in r["filters"])) if w]
    paths = [w for w in words if w not in terms] + [t["path"] for w in words if w in terms for t in terms[w]["tests"]]
    out = {cls, *(f"{cls}.{w}" for w in words if w in terms), *(ask.added_up(domain, w) for w in paths if w in domain.metrics)}
    for word in paths:
        out |= on_the_way(domain, cls, word)
    for word, _, value in r["filters"]:
        end, last = domain.end_of(cls, word)
        out.add((f"{end}.{last}", norm(value) if isinstance(value, str) else str(value)))
    for word in r["show"]:
        end, last = domain.end_of(cls, word)
        out |= {(f"{end}.{last}", norm(v)) for v in domain.field(end, last).get("values", [])}
    return out


def filters_of(domain, r):
    return "".join(f"\n  only where {ask.in_ontology(domain, r['about'], f)}" for f in r["filters"])


def understood(prompt, reply, domain, doubts):
    """(a table, or why there is none, and what is wrong with it). Another try may put it right."""
    doubts.ties = {}
    try:
        table = check(reply, domain, doubts)
    except (Unclear, Wrong) as error:
        return {"cannot": "I could not turn this question into a table", "unclear": True, "why": reply["why"]}, str(error)
    if isinstance(table, dict):
        return table, SURE  # a remark such as "she left her umbrella" may be all that has no word
    try:
        doubts.settle(table)
    except Unclear as error:
        return {"cannot": "I could not work out what to count for this", "unclear": True, "why": reply["why"]}, str(error)
    left_out, will_get = second_look(prompt, reply, table, domain, doubts.said), gets(domain, table)
    left_out = [(part, why) for part, why in left_out if not doubts.covered(part, will_get)]
    if not left_out:
        return table, ""
    note(left_out=left_out)
    says = {ask.NO_WORD: "it leaves out '{}'", ask.SECOND: "it leaves out '{}'", ask.OTHER_SUM: "it does not work out '{}'"}
    out = {"left_out": left_out, "why": table.why, "table": gets(domain, table)}
    return out, ", and ".join(says[why].format(p) for p, why in left_out)


@step("second look at the table")
def second_look(prompt, reply, table, domain, said):
    """What of the question the table does not hold, with the reason. Empty if it holds all of it."""
    will_get, unsaid, more = gets(domain, table), said.missing_in(table), ""
    part = shape({"part": TEXT, "reason": one_of(ask.NO_WORD, ask.SECOND, ask.OTHER_SUM, BACKGROUND, ask.COVERED)})
    form = {"left_out": {"type": "array", "items": part, "maxItems": 5}}
    if unsaid:
        form |= {"said": shape(dict.fromkeys(unsaid, one_of(THERE, MISSING, NOT_ASKED)))}
        more += SAID.format(there=THERE, missing=MISSING, not_asked=NOT_ASKED)
    names = {"no_word": ask.NO_WORD, "second": ask.SECOND, "other_sum": ask.OTHER_SUM, "covered": ask.COVERED}
    names["background"] = BACKGROUND
    look = LOOK.format(prompt=prompt, reply=json.dumps(reply, ensure_ascii=False), gets=will_get, more=more, **names)
    found = ask_model("look", look, shape(form), "personal", think=False)
    note(gets=will_get, found=found)
    fine = (ask.COVERED, BACKGROUND)
    left_out = [(p["part"].strip(), p["reason"]) for p in found["left_out"] if p["reason"] not in fine and said.mostly(p["part"])]
    return left_out + [(word, ask.NO_WORD) for word in unsaid if found["said"][word] == MISSING]
