"""What a table is: what makes a row, which numbers stand in it, which rows stay. Code reads it from the form that the model
filled in, see ask_table.py, and checks that it makes sense before anything is read.

Then it finds what ties every number to its row. That is a tree of links, from a record that is counted to every thing the
row stands for. combine.py walks along it.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from semlayer.context import ask, formula, links
from semlayer.context.ask import NAMES, NONE, NUMBERS, Unclear
from semlayer.context.wording import names_of, plural, title
from semlayer.values import norm, parse_date

EACH_ROW, EVERYTHING, ITSELF = "each row", "everything", "itself"
CAN_BE_EMPTY = {"after", "on or after", "within", "before", "on or before"}  # with an empty date next to it
NO_ROWS = """keep chooses between rows, and there are none. What has to be worked out for each {thing} first, such as its first day or how many of something it has, takes one row for each of them: rows has each {thing}, and the numbers are for each row. keep compares these numbers. The one number that the person wants comes last, in over_all_rows: how many rows are left, or the share of them for which one more thing holds"""
TODAY = "today"  # a formula can use it: today - Loan.due_on
PERCENT, SO_FAR = "percent", "running total"
CHANGE, PERCENT_CHANGE = "change", "change in percent"  # from the row before
RUNS = "runs"  # the time in which a thing holds, as a word of its own: Membership.runs. The ontology knows its two ends
RUNNING = "running within"  # it has begun by the last of these days, and is not over before the first
NOT_YET = "not yet"  # what the ontology says of a state in which a thing is only planned
OR_EMPTY = ", or empty"  # an end that has not come yet is later than any day
WITHIN_ANY = "within any of"  # June and August: one record cannot be in both
KEEP, ORDER, FORMULAS, ROWS, OVER_ALL = "keep", "order_by and first", "formulas", "rows", "over_all_rows"
APART = {f"{how} n days {way}": (how, way) for how in ("more than", "at least", "at most") for way in ("after", "before")}
FURTHER = {"more than": "above", "at least": "at least", "at most": "at most"}


# ---------- what the model says, once code has read it ----------


@dataclass
class Node:
    """Records of one class: the tests they pass themselves, and what has to hang on them."""

    cls: str
    tests: list = field(default_factory=list)  # (word or formula, test, value)
    hanging: list = field(default_factory=list)  # (step, node): at least one record at the end of it passes too

    def child(self, step):
        found = next((n for s, n in self.hanging if s == step), None)
        if not found:
            found = Node(step.end)
            self.hanging.append((step, found))
        return found

    def every(self):
        """(class, word or formula, test, value) of every test in it."""
        out = [(self.cls, *t) for t in self.tests]
        return out + [t for _, n in self.hanging for t in n.every()]

    def classes(self):
        return {self.cls} | {c for _, n in self.hanging for c in n.classes()}

    def all(self):
        return [self, *(n for _, child in self.hanging for n in child.all())]


@dataclass
class Condition:
    """Something the question asks for that narrows a row or a number down."""

    name: str
    asked_by: str  # the words of the question that ask for it
    tests: list  # (class, test). None if another part of the table takes care of it
    used: bool = False


@dataclass
class Row:
    """What makes a row: a thing, or a value if "words" is filled."""

    of: Node
    show: list = field(default_factory=list)
    via: tuple | None = None  # (class, link) if the question names the thing by a link, such as the station a trip began at
    named: tuple | None = None  # the same, also if there is no other link to choose from
    wants: list = field(default_factory=list)  # tests that stand with a row of values, and maybe not with its numbers
    words: dict = field(default_factory=dict)  # {class: word}, the value taken from the record that is counted
    by: str = "value"

    @property
    def cls(self):
        return self.of.cls


@dataclass
class Number:
    name: str
    give: str
    of: Node
    sum: object = None  # the formula over words of the record, None if the records are counted
    everything: bool = False
    per: tuple | None = None  # (class, link, how) of what comes first: each order is added up, or only its last payment counts
    minus: tuple | None = None  # (word, values): these amounts go the other way, such as refunds
    less: tuple | None = None  # what is taken off: the payments for an order, see settled_by
    within: tuple | None = None  # the entries of rows it is for, None for all: the loans of a branch, whatever the genre


@dataclass
class Table:
    why: str
    rows: list
    numbers: list
    formulas: list  # (name, formula, "number", "percent", "running total", "change" or "change in percent")
    keep: list  # (formula, test, formula or day)
    order_by: str | None = None
    order: str | None = None
    first: int = 0
    first_of_each: tuple | None = None  # (which entry of rows, None or a word of it): the best one of each city
    overall: tuple | None = None  # (give, name). Or ("share", (formula, test, formula)): of these rows, those that pass
    conditions: dict = field(default_factory=dict)  # {name: Condition}
    trees: dict = field(default_factory=dict)  # {name of a number: Branch}, what ties it to its row. None: the things of a row
    ties: dict = field(default_factory=dict)  # {what goes with what: the way that was chosen}, where the data has several

    def names(self):
        return [*(n.name for n in self.numbers), *(name for name, *_ in self.formulas)]


# ---------- code reads the form ----------


def on_the_way(domain, cls, path):
    """A word, and every class and link on the way to it."""
    first, _, rest = path.partition(".")
    out, to = {cls, f"{cls}.{first}"}, domain.refs(cls).get(first)
    return out | ({to} | (on_the_way(domain, to, rest) if rest else set()) if to else set())


def looked_at(domain, cls, test):
    """The classes that a test looks at, from the record that it starts at to those at the ends of its words."""
    return {c for word in words_of(test) for w in on_the_way(domain, cls, word) for c in [str(w).partition(".")[0]]}


def used_by(domain, table):
    """Every class, word and (word, value) that has a part in the table."""
    out = set()
    use = lambda cls, path: out.update(on_the_way(domain, cls, path))  # noqa: E731
    for node in [*(r.of for r in table.rows), *(n.of for n in table.numbers)]:
        out |= node.classes()
        for cls, *test in node.every():
            for word in words_of(test):
                use(cls, word)
            if test[1] in ("is", "is not"):
                end, last = domain.end_of(cls, test[0])
                out |= {(f"{end}.{last}", norm(v) if isinstance(v, str) else v) for v in test[2]}
    for row in table.rows:
        out |= {f"{row.via[0]}.{row.via[1]}", row.via[0]} if row.via else set()
        for cls, word in [*((row.cls, w) for w in row.show), *row.words.items()]:
            use(cls, word)
            end, last = domain.end_of(cls, word)
            out |= {(f"{end}.{last}", norm(v)) for v in domain.field(end, last).get("values", [])}
    for n in table.numbers:
        for word in words_in(n.sum):
            use(n.of.cls, word)
    return out


def check(reply, domain, doubts):
    """Code decides whether the table makes sense. It does not trust that the model kept to the form."""
    r, said = reply["table"], doubts.said
    if "missing" in r:
        says = r["missing"].strip()
        return {
            "cannot": f"The model found no words for this in the ontology{f'. It says: {says}' if says else ''}",
            "why": reply["why"],
        }
    if not r["rows"] and not r["numbers"]:
        raise Unclear("there are no rows and no numbers in it")
    if r["keep"] and not r["rows"]:
        thing = next((n["of"] for n in r["numbers"] if n["give"] == "count" and n["of"] in domain.classes), "thing")
        raise Unclear(NO_ROWS.format(thing=thing))
    r = without_the_counted(r)
    conditions = read_conditions(domain, r, said, doubts)
    numbers = [read_number(domain, n, conditions, said, doubts) for n in r["numbers"]]
    rows = read_rows(domain, r["rows"], numbers, conditions, doubts)
    own = []  # numbers that the form does not list: a word of the row that is added up over all rows
    if idle := [c.name for c in conditions.values() if not c.used]:
        raise Unclear(f"{' and '.join(idle)} stands in no 'only'. Put its name with every row or number that it is about")
    for part in [*rows, *numbers]:
        one_or_two(domain, part.of, conditions, doubts)
        untangle(domain, part.of, doubts)
        of_the_same_one(domain, part.of, doubts)
    table = Table(reply["why"], rows, numbers, [], [], conditions=conditions, ties=doubts.ties)
    taken = [n.name for n in numbers]
    for f in r["formulas"]:
        f = from_row_to_row(f, taken, rows, one_after_the_other(domain, rows, r["order_by"]))
        tree = parsed(domain, f["is"])
        old = next((n for n in numbers if n.name == f["name"]), None)
        if old and f["name"] in words_in(tree) and not table.formulas:  # days = today - days: the number gets another name
            old.name = f"{old.name}_before"
            taken[taken.index(f["name"])] = old.name
            tree = formula.renamed(tree, lambda w, f=f, old=old: old.name if w == f["name"] else w)
        elif old and not any(old.name in words_in(t) for t in (tree, *(t for _, t, _ in table.formulas))):
            numbers.remove(old)  # nothing uses it, and the formula of that name is what is wanted
            taken.remove(old.name)
        known_parts(domain, table, tree, taken, said)
        kind = formula.kind(tree, lambda name: kind_in(domain, table, name))
        if f["as"] != "number" and kind != "number":
            raise Unclear(f"{f['name']} is a date, so it cannot be a {f['as']}")
        table.formulas.append((f["name"], tree, f["as"]))
        taken.append(f["name"])
    for n in numbers:
        if n.give == "count" and n.sum and not n.everything and any(not e.words and e.cls == n.of.cls for e in rows):
            raise Unclear(
                f"{n.name} counts the different {n.of.cls}.{n.sum} in a row that is one {n.of.cls}, so it is always 1. To show it "
                f"is what show is for. The days since then are a formula: today - {n.of.cls}.{n.sum}"
            )
    twins(domain, table)
    if twice := {n for n in taken if taken.count(n) > 1}:
        raise Unclear(f"two numbers are called {', '.join(sorted(twice))}")
    table.keep += [holds_for_a_row(domain, table, k, taken, said, KEEP) for k in both_ends(r["keep"])]
    in_use = {name for tree in [*(t for _, t, _ in table.formulas), *(k[0] for k in table.keep)] for name in words_in(tree)}
    in_use |= {name for *_, than in table.keep if not isinstance(than, date) for name in words_in(than)}
    for n in numbers:
        if rows and n.everything and n.give in ("smallest", "largest") and n.name not in in_use:
            raise Unclear(
                f"{n.name} is the same in every row, and nothing uses it. For the rows that have this value, keep compares "
                f"a word of the row with {n.name}, or order_by sorts by that word and first is 1"
            )
    if r["order_by"] != NONE and r["order"] != NONE:
        by = formula.parse(r["order_by"])
        if not isinstance(by, str):
            raise Unclear("order_by has to be one name from above or one word of the row")
        known_parts(domain, table, by, taken, said)
        table.order_by, table.order, table.first = by, r["order"], r["first"]
        if table.first > 1:
            said.number(Decimal(table.first))
        if rows and not table.first and r["first_of_each"] != NONE:
            raise Unclear(
                f"first_of_each is {r['first_of_each']}, and first is 0, which is all of them. For the best one it is 1"
            )
    if rows and table.first and r["first_of_each"] != NONE:
        table.first_of_each = which_row(domain, table, r["first_of_each"])
    if not rows:
        nothing_to_take_it_over(table, **r[OVER_ALL])
    if "what" in r[OVER_ALL] and rows:
        table.overall = "share", (more := holds_for_a_row(domain, table, r[OVER_ALL], taken, said, OVER_ALL))
        table.keep = [k for k in table.keep if str(k) != str(more) or not holds_anyway(domain, table, k)]
        if str(more) in map(str, table.keep):
            raise Unclear(
                f"keep has {formula.text(more[0])} {more[1]} {more[2]} already, so it holds for all rows that are left, and the "
                f"share is always 100%. keep only says which ones are meant. What some of them did stands only in {OVER_ALL}"
            )
    elif r[OVER_ALL]["give"] != NONE and rows:  # without rows the numbers themselves are the answer
        table.overall = over_all(domain, table, r[OVER_ALL]["give"], r[OVER_ALL]["of"], taken, said, own)
        numbers += own
    tie(domain, table, doubts)
    unrelated(domain, table)
    about_the_row(domain, table)
    for row in rows:
        if not row.words:
            row.show = [w for w in say_which(domain, row.cls, row.show) if w not in [n.name for n in own if n.of is row.of]]
    return table


def both_ends(entries):
    """The first loan within 2025 is one from the first day on, and one up to the last day."""
    out = []
    for k in entries:
        within = [("on or after", "first_day"), ("on or before", "last_day")] if k["test"] == "within" else []
        out += [{"what": k["what"], "test": how, "day": k[day]} for how, day in within] or [k]
    return out


def thing(row, n=1):
    """What one row stands for: "pickup station" if the question names the link, "bike model", or "month"."""
    if row.words:
        return row.by if row.by != "value" else title(next(iter(row.words.values())))
    return title(row.via[1]) if row.via and n == 1 else plural(row.cls, n)


def holds_for_a_row(domain, table, k, taken, said, where):
    """(formula, test, formula or day): something that is true for some of the rows."""
    what, than = parsed(domain, k["what"]), parse_date(k["day"]) if "day" in k else parsed(domain, k["than"])
    if isinstance(than, Decimal) and 0 < than < 1 and in_percent(table, what) and not said.percent:
        than *= 100  # more than half is above 50 of a hundred
    kinds = {"date"} if "day" in k else set()
    if odd := [] if "day" in k else [w for w in words_in(than) if "." not in w and w not in taken]:
        raise Unclear(f"{where} compares {k['what']} with {odd[0]}. Than is a number such as 0, or the name of one from above")
    for tree in [what] if "day" in k else [what, than]:
        known_parts(domain, table, tree, taken, said)
        kinds.add(formula.kind(tree, lambda name: kind_in(domain, table, name)))
    if len(kinds) > 1:
        raise Unclear(
            f"{where} compares {formula.text(what)} with something of another kind. A day is before or after a day, or within a "
            f"first and a last day. A number is above or below a number"
        )
    return what, k["test"], than


def holds_anyway(domain, table, test):
    """Whoever has a first visit has one visit at least. So next to a limit for the first one, "visits at least 1" says nothing."""
    what, how, than = test
    n = next((n for n in table.numbers if n.name == what), None)
    if not n or n.give != "count" or n.sum or (how, than) not in (("at least", Decimal(1)), ("above", Decimal(0))):
        return False
    limits = {name for k in table.keep if k != test for name in words_in(k[0])}
    return any(m.name in limits and m.give not in ("count", "list") and alike(domain, m, n) for m in table.numbers)


def alike(domain, a, b):
    """Are two numbers worked out from the very same records?"""
    records = [(n.of.cls, n.everything, sorted(map(str, tests_of(domain, n.of)))) for n in (a, b)]
    return records[0] == records[1]


def without_the_counted(r):
    """The rentals of each employee are one row for each employee. The model adds the rental as a second row, with nothing to
    show, because it is what gets counted. Then every count would be 1."""
    counted = {n["of"].strip() for n in r["numbers"] if n["give"] == "count" and n["over"] != EVERYTHING}
    extra = {e["each"]: e["only"] for e in r["rows"] if e["each"] in counted and not e["show"]}
    if len(extra) == len(r["rows"]):
        return r
    numbers = [n | {"only": list(dict.fromkeys([*n["only"], *extra.get(n["of"].strip(), [])]))} for n in r["numbers"]]
    return r | {"rows": [e for e in r["rows"] if e["each"] not in extra], "numbers": numbers}


def one_after_the_other(domain, rows, order_by):
    """Does a change from one row to the next say something? Not for branches in the order of their names."""
    words = [f"{cls}.{word}" for row in rows for cls, word in row.words.items()]
    is_day = lambda w: w.partition(".")[0] in domain.classes and domain.type_of(*w.split(".", 1)) == "date"  # noqa: E731
    return any(is_day(w) for w in [*words, order_by] if "." in w)


def from_row_to_row(f, taken, rows, in_time):
    """ "Is: change in percent" says how, and not of what. If there is only one number, it is of that one."""
    from_one_to_the_next, how = (SO_FAR, CHANGE, PERCENT_CHANGE), f["is"].strip().replace("_", " ")
    how = "" if f["is"].strip() in taken else how
    if not in_time and {how, f["as"]} & {CHANGE, PERCENT_CHANGE}:
        why = "these rows are not one after the other in time" if rows else "there is only one row"
        raise Unclear(
            f"{f['name']} goes from one row to the next, and {why}. From one number of a row to another the change is new - old, "
            f"as number. In percent it is (new - old) / old, as {PERCENT}"
        )
    if how not in from_one_to_the_next:
        return f
    if len(taken) != 1:
        raise Unclear(f"{f['name']} does not say what the {how} is of. The name of that number belongs in is, and '{how}' in as")
    return f | {"is": taken[0], "as": how}


def nothing_to_take_it_over(table, give, of="", **_):
    """The average of the bikes of each rental, and no rentals. Then all bikes together would be the answer."""
    number = next((n for n in table.numbers if n.name == of), None)
    if give in ("average", "smallest", "largest") and number and number.give in ("count", "total"):
        raise Unclear(
            f"{OVER_ALL} takes the {give} of {of} over the rows, and there are none, so {of} is one number over everything. "
            f"Say in rows what has a number of its own. For how much one member borrows on average that is each Member"
        )


def in_percent(table, tree):
    return any(name == tree and how in (PERCENT, PERCENT_CHANGE) for name, _, how in table.formulas)


def over_all(domain, table, give, of, taken, said, own):
    """What is worked out over all rows. A word that the rows show can be added up too, it only has no name of its own yet.
    Of the members and the books that go together, "how many members" counts every member once."""
    if give in ("count", "share") or of == "rows":
        asked = [k for k, r in enumerate(table.rows) if not r.words and r.cls in said.counted()]
        once = asked[0] if len(asked) == 1 < len(table.rows) and give != "share" else None
        return give if give == "share" else "count", once
    if any(n.name == of and n.everything for n in table.numbers):
        return None  # it is the same in every row, so there is nothing to work out
    if of not in taken:
        row = table.rows[0]
        if of == NONE:
            return None
        if len(table.rows) > 1 or of not in row.show or domain.type_of(row.cls, of) not in NUMBERS:
            raise Unclear(f"{OVER_ALL} is of {of}, and no number has that name")
        own.append(Number(of, "total", row.of, of))  # so what went the other way is noticed here as well
        return give, of
    fits = {"total": can_be_added, "average": lambda table, of: not is_a_rate(table, of)}
    return (give, of) if give not in fits or fits[give](table, of) else None


def can_be_added(table, tree):
    """13% of the web bookings and 11% of those by phone are not 24% of anything. Averages do not add up either, nor do the
    different customers of every branch. Shares of one and the same whole do."""
    numbers, formulas = {n.name: n for n in table.numbers}, {name: (t, how) for name, t, how in table.formulas}
    if is_a_rate(table, tree):
        return False
    if isinstance(tree, tuple):
        fine = [can_be_added(table, side) for side in tree[1:]]
        return fine[0] if tree[0] == "/" else any(fine) if tree[0] == "*" else all(fine)
    if n := numbers.get(tree):
        return n.give == "total" or n.give == "count" and n.sum is None
    if tree in formulas:
        return formulas[tree][1] in ("number", PERCENT) and can_be_added(table, formulas[tree][0])
    return isinstance(tree, str)  # a word of the row


def is_a_rate(table, tree):
    """An average, or one number by another one of the same row. The average of five averages is not the average of all."""
    numbers, formulas = {n.name: n for n in table.numbers}, {name: t for name, t, _ in table.formulas}
    if isinstance(tree, tuple):
        by_the_row = tree[0] == "/" and any(w not in numbers or not numbers[w].everything for w in words_in(tree[2]))
        return by_the_row or any(is_a_rate(table, side) for side in tree[1:])
    if tree in formulas:
        return is_a_rate(table, formulas[tree])
    return tree in numbers and numbers[tree].give == "average"


def twins(domain, table):
    """ "Payments" and "refunds" that are worked out alike: what tells them apart got lost. Only a share may be of the same
    thing, of that row and of everything."""
    shares = [{*tree[1:]} for _, tree, how in table.formulas if how == PERCENT and isinstance(tree, tuple) and tree[0] == "/"]
    seen = {}
    for n in table.numbers:
        key = (n.give, n.of.cls, str(n.sum), n.everything, *sorted(map(str, tests_of(domain, n.of))))
        other = seen.setdefault(key, n.name)
        if other != n.name and {other, n.name} not in shares:
            first = n.give == "count" and any(m.give == "smallest" and alike(domain, m, n) for m in table.numbers)
            raise Unclear(
                f"{other} and {n.name} are the same number: {what_number(domain, table, n)}. "
                f"Give each the condition that tells it from the other, or leave one out"
                + (f". Another one after the first is no number of its own, it is {other} at least 2" if first else "")
            )


def read_conditions(domain, r, said, doubts):
    """{name: Condition}. The question has to ask for every one of them, in words that the form quotes."""
    out, wrong = {}, []
    filled = {KEEP: r["keep"], ORDER: r["order_by"] != NONE, FORMULAS: r["formulas"], ROWS: r["rows"]}
    filled[OVER_ALL] = r[OVER_ALL]["give"] != NONE
    for c in (with_its_number(domain, c, said) for c in r["conditions"]):
        if c["name"] in out:
            wrong.append(f"two conditions are called {c['name']}")
        elif not said.quotes(c["asked_by"]):
            wrong.append(
                f"the question does not write '{c['asked_by']}'. Copy its own words, or leave {c['name']} out if nothing asks for it"
            )
        elif written := looks_away(domain, c, said):
            wrong.append(
                f"{c['name']} only looks whether anything is written in {c['word']}. The question names '{written}', so the "
                f"test is 'is', and the value is '{written}'"
            )
        elif "done_in" not in c:
            out[c["name"]] = Condition(c["name"], c["asked_by"], read_test(domain, c, said))
            days = [parse_date(c[k]) for k in ("first_day", "last_day") if k in c]
            if days and (meant := said.other_days(c["asked_by"], *days, doubts.today)):
                wrong.append(f"'{c['asked_by']}' is {meant[0]} to {meant[1]}, not {days[0]} to {days[1]}")
            elif days and (ends := said.goes_on(c["asked_by"], *days, doubts.today)):
                tests = out[c["name"]].tests
                tests[:] = [(cls, up_to(domain, cls, test, ends, doubts)) for cls, test in tests]
        elif filled[c["done_in"]]:
            out[c["name"]] = Condition(c["name"], c["asked_by"], None, used=True)
        else:
            wrong.append(f"'{c['asked_by']}' is to be done in {c['done_in']}, and there is nothing in there")
    if wrong:
        raise Unclear("; ".join(wrong))
    seen = [(cls, w) for c in out.values() for cls, test in c.tests or [] for w in words_of(test)]
    for c in out.values():
        for n, (cls, test) in enumerate(c.tests or []):
            if test[1].endswith(OR_EMPTY):
                c.tests[n] = cls, still_there(domain, cls, test, doubts.today)
            elif test[1].endswith(" the") and not test[1].startswith("is"):
                what, how, other = test
                how = doubts.on_the_edge(f"{cls}.{what}", how.removesuffix(" the"), f"{cls}.{other}", c.asked_by)
                c.tests[n] = cls, (what, f"{how} the", other)
            elif test[1] != "is empty":
                c.tests[n] = cls, since(domain, cls, test, doubts)
            elif seen.count((cls, test[0])) == 1:  # "ends later" and "has no end" are settled in add_test
                c.tests[n] = cls, not_over(domain, cls, test, doubts)
    same_words(domain, out, [entry["only"] for entry in (*r["rows"], *r["numbers"])], doubts)
    return out


def with_its_number(domain, c, said):
    """ "The call from 086 555 0100" is not one from anybody who has a phone. A model that has just quoted a number tends to
    leave it out as the value, and to do so again if it is sent back."""
    if c.get("test") in ("is empty", "is not empty") and domain.type_of(*c["word"].split(".", 1)) in NAMES:
        if number := said.number_in(c["asked_by"]):
            return c | {"test": "is", "value": [number]}
    return c


def looks_away(domain, c, said):
    """ "What kind of member is Jon Berg" is not about anybody who has a name. A name has to be looked for."""
    return " ".join(said.names_in(c["asked_by"])) if c.get("test") in ("is empty", "is not empty") else ""


def same_words(domain, conditions, together, doubts):
    """Two conditions for the same words of the question, both at once. Often one of them is made up."""
    alike = {}
    for c in conditions.values():
        if c.tests:
            alike.setdefault(norm(c.asked_by), []).append(c)
    for a, b in (some for some in alike.values() if len(some) == 2):
        if a.tests != b.tests and any({a.name, b.name} <= {*names} for names in together):
            says = [" and ".join(in_words(domain, cls, *t) for cls, t in c.tests) for c in (a, b)]
            for n in doubts.not_meant(a.asked_by, says):
                (a, b)[n].tests = []


def not_over(domain, cls, test, doubts):
    """ "Who still works here" are those without a last day, and those whose last day is still to come."""
    end, last = domain.end_of(cls, test[0])
    runs = domain.runs(end)
    if not runs or runs["until"] != last or not doubts.not_over(end, last):
        return test
    at = test[0].removesuffix(last)
    return at + runs["from"], RUNNING, (at + last, doubts.today, doubts.today, runs["last_day_counts"])


def still_there(domain, cls, test, today):
    """ "Open today" is what has begun and is not over. A shop that opens next month is not over yet either."""
    end, last = domain.end_of(cls, test[0])
    runs, at = domain.runs(end), test[0].removesuffix(last)
    if not runs or runs["until"] != last or test[2] != today:
        return test
    return at + runs["from"], RUNNING, (at + last, today, today, runs["last_day_counts"])


def up_to(domain, cls, test, ends, doubts):
    """ "This year" is not over. An appointment of this year can be one that is still to come: if planned ones count is asked
    later on. And somebody can have a last day that is written down and still to come: have they left this year?"""
    word, how, value = test
    end, own = domain.end_of(cls, word)
    runs = domain.runs(end) or {}
    if how == "within" and own in (runs.get("from"), runs.get("until")):
        return word, how, [value[0], doubts.today if doubts.by_now(end, own, ends) else ends]
    planned = any(NOT_YET in domain.did_not_happen(end, w).values() for w in domain.classes[end]["fields"])
    return (word, how, [value[0], ends]) if how == "within" and planned else test


def since(domain, cls, test, doubts):
    """After a day that is over: does that end today, or does it go on into the future? Asks if it can be either."""
    word, how, first = test
    if how not in ("after", "on or after") or first >= doubts.today or not doubts.by_now(cls, word):
        return test
    return word, "within", [min(doubts.today, first + timedelta(days=how == "after")), doubts.today]


def behind(conditions, names, where):
    """The tests behind the names in an "only"."""
    if unknown := [n for n in names if n not in conditions]:
        raise Unclear(f"{where} names {' and '.join(unknown)}, and no condition is called that")
    for n in names:
        conditions[n].used = True
    return [t for n in dict.fromkeys(names) for t in conditions[n].tests or []]


def read_rows(domain, entries, numbers, conditions, doubts):
    """The entries of rows, each thing once, with every test where it belongs."""
    rows, tests, per_row = [], [], [n for n in numbers if not n.everything]
    for entry in entries:
        found = read_things(domain, entry) if is_thing(domain, entry["each"]) else read_value(domain, entry, doubts)
        tests += [(found[0], t) for t in behind(conditions, entry["only"], entry["each"])]
        rows += found
    rows, now = same_things(domain, rows, tests), {}
    for row, (cls, test) in tests:
        others = [r for r in rows if not r.words and r.cls == cls and r is not row]
        if row.words and per_row:  # these rows come from the records that are counted, so it may be about those
            if not any(n.of.cls == cls or only_path(domain, n.of.cls, cls) for n in per_row):
                says = in_words(domain, cls, *test)
                raise Unclear(f"{says} is not about anything that is counted. Put it with the number it belongs to")
            row.wants += tests_of(domain, Node(cls, [test]))
            row.wants = [t for c in {t[0]: 0 for t in row.wants} for t in either([t for t in row.wants if t[0] == c])]
        else:
            here = row.cls == cls or not others or len(others) > 1 or its_own(domain, row, others[0], (cls, test), tests, doubts)
            now.setdefault(id(row if here else others[0]), []).append((cls, test))
    for row in rows:
        mine = now.get(id(row), [])
        beside = mine + [(c, tuple(t)) for n in numbers for c, *t in tests_of(domain, n.of)]
        for test in mine:
            add_test(domain, *other_end(row, test), doubts, beside)
        row.show = row.show or names_of(domain, row.cls) if not row.words else []
        if row.named and (not per_row or row.named[0] == row.cls):  # "who are the managers": whoever somebody reports to
            row.of.child(links.Step(row.cls, row.named[1], row.named[0], True))
    return rows


def its_own(domain, row, other, found, tests, doubts):
    """ "Which members borrowed a cookbook, and which books did they borrow in all": the cookbook says who is meant, and not
    which books. If it stands with the books as well, there is nothing to ask."""
    middle = next((s.end for s in reversed(next(iter(links.ways(domain, row.cls, other.cls)), ())) if s.many), None)
    if row.words or not middle or any(r is other and t == found for r, t in tests):
        return False
    says = [in_words(domain, *t) for t in tests_of(domain, Node(found[0], [found[1]]))]
    return doubts.all_of_them(row.cls, [other.cls], middle, says)


def other_end(row, found):
    """(where a test belongs, the test). "Who invited Siv Dahl" is a row for Member.invited_by, and Siv is the member at the
    other end of that link."""
    (cls, test), link = found, f"{row.named[1]}." if row.named and row.named[0] == row.cls else ""
    if not link or cls != row.cls:
        return row.of, found
    if all(w.startswith(link) for w in words_of(test)):
        return row.of, (cls, moved(test, lambda w: w.removeprefix(link)))
    return row.of.child(links.Step(cls, row.named[1], cls, True)), found


def is_thing(domain, each):
    cls, _, link = each.partition(".")
    return not link or link in domain.refs(cls)


def read_things(domain, entry):
    """One entry of rows. Words of another thing that hangs on it many times become an entry of their own."""
    cls, _, link = entry["each"].partition(".")
    if entry["by"] != ITSELF:
        dates = [f"{cls}.{w}" for w, kind in domain.words(cls, 0).items() if kind == "date"]
        raise Unclear(
            f"{entry['each']} is not a date, so there is no {entry['by']} of it"
            + (f". For one row for each {entry['by']}, each is one of its dates: {' or '.join(dates)}" if dates else "")
        )
    via = named = (cls, link) if link else None
    cls = domain.refs(cls)[link] if link else cls
    if via and via[0] != cls and len(links.ways(domain, via[0], cls)) == 1:
        via = None  # there is only this one, so the link says nothing more than the class
    row, more = Row(Node(cls), via=via, named=named), []
    for word in entry["show"]:
        at, _, rest = word.partition(".")
        if link and word.startswith(f"{entry['each']}."):
            row.show.append(word[len(entry["each"]) + 1 :])
        elif at == cls:
            row.show.append(rest)
        elif path := only_path(domain, cls, at):
            row.show.append(f"{path}.{rest}")
        else:
            more.append(Row(Node(at), [rest]))
    row.show = list(dict.fromkeys(row.show))
    return [row, *more]


def say_which(domain, cls, shown):
    """A row says which thing it is, by its number and by its name. Two people can have the same name, and nobody knows who
    C-1010 is."""
    out, own = [], names_of(domain, cls) if domain.classes[cls]["identity"]["key"] else []
    for path in [*(w for w in own if w not in shown), *shown]:
        end, last = domain.end_of(cls, path)
        names = [w for w, kind in domain.words(end, 0).items() if kind == "person_name" or w == "name"]
        names = [path.removesuffix(last) + w for w in names if last in domain.key_words(end) and w != last]
        out += [path, *names]
    return list(dict.fromkeys(out))


def read_value(domain, entry, doubts):
    """One row for every value of a word. A name stands for the thing that has it: two people may share one."""
    each, by = entry["each"], entry["by"]
    cls, _, word = each.partition(".")
    kind, (end, last) = domain.type_of(cls, word), domain.end_of(cls, word)
    names = names_of(domain, end)
    in_the_name = by == ITSELF and last in names and kind in NAMES
    if kind == "person_name" or in_the_name and (len(names) == 1 or doubts.the_thing(end, last)):
        return read_things(domain, entry | {"each": each.rpartition(".")[0], "show": [each, *entry["show"]]})
    if by != ITSELF and kind != "date":
        raise Unclear(f"{each} is not a date, so there is no {by} of it")
    if more := [w for w in entry["show"] if w != each]:
        raise Unclear(
            f"a row that stands for one value of {each} cannot show {' and '.join(more)}. Make the thing itself the row"
        )
    return [Row(Node(cls), words={cls: word}, by="value" if by == ITSELF else by)]


def read_number(domain, n, conditions, said, doubts):
    name, give, of = n["name"], n["give"], n["of"].strip()
    everything = n["over"] == EVERYTHING
    if give == "count" and of in domain.classes:
        node, tree = Node(of), None
    else:
        tree = parsed(domain, of)
        if not words_in(tree):
            raise Unclear(f"{name} is of '{of}', and that is no word of the ontology")
        cls, paths = one_record(domain, words_in(tree))
        tree = formula.renamed(tree, lambda w: paths.get(w, w))
        node = Node(cls)
        if give == "count":
            if not isinstance(tree, str):
                if not all(is_date(domain, cls, w) or w == TODAY for w in words_in(tree)):
                    raise Unclear(f"{name} counts '{of}'. A count is of a class or of one word")
                give = "total"  # the days from one date to another are counted already
            elif domain.type_of(cls, tree) in NUMBERS and tree not in domain.key_words(cls):
                raise Unclear(
                    f"{of} is a number already, and a count of it only says how many different ones there are. To add it up, "
                    f"give is total. For the {cls} of the row, a formula uses {of} itself, and it needs no entry in numbers"
                )
        else:
            if is_date(domain, cls, tree) and give not in ("smallest", "largest"):
                raise Unclear(f"{name}: there is no {give} of a date")
        for constant in formula.numbers(tree):
            said.number(constant)
    for test in behind(conditions, n["only"], name):
        add_test(domain, node, test, doubts)
    return Number(name, give, node, tree, everything)


def counted_in(domain, table, cls):
    """Is there a number of these things in the table? True, the numbers that count something each of which has one of
    them, such as the lines of an order for products, or None."""
    if any(not r.words and r.cls == cls for r in table.rows):
        return True
    near = []
    for n in table.numbers:
        if n.give == "count":
            end = domain.refs(n.of.cls).get(n.sum) or domain.end_of(n.of.cls, n.sum)[0] if n.sum else n.of.cls
            if end == cls:
                return True
            near += [n] if not n.sum and only_path(domain, n.of.cls, cls) else []
    return near or None


def parsed(domain, text):
    """A formula. How long a thing runs is the time between its two ends."""

    def length(name):
        cls, _, word = name.partition(".")
        runs = domain.runs(cls) if cls in domain.classes and word == RUNS else None
        return ("-", f"{cls}.{runs['until']}", f"{cls}.{runs['from']}") if runs else name

    return formula.renamed(formula.parse(text), length)


def is_date(domain, cls, tree):
    return formula.kind(tree, lambda w: number_or_date(domain, cls, w)) == "date"


def words_in(tree):
    """The names in a formula, if there is one. Today is no word of the ontology."""
    return [name for name in formula.names(tree) if name != TODAY]


def words_of(test):
    """Every word of the record that a test looks at."""
    what, how, value = test
    return [*words_in(what), *([value] if how.endswith(" the") else [value[0]] if how == RUNNING else [])]


def moved(test, new):
    """The same test with other words: new(word) gives the new one."""
    what, how, value = test
    value = new(value) if how.endswith(" the") else (new(value[0]), *value[1:]) if how == RUNNING else value
    return formula.renamed(what, lambda w: w if w == TODAY else new(w)), how, value


def number_or_date(domain, cls, word):
    kind = "date" if word == TODAY else domain.type_of(cls, word)
    if kind in NUMBERS:
        return "number"
    if kind == "date":
        return "date"
    raise Unclear(f"{cls}.{word} is a {kind or 'word nobody knows'}, so it cannot be added up or compared")


def only_path(domain, start, end):
    """The links from a record to the one of another class that belongs to it, "member.home_branch", if there is only one way."""
    found = links.ways(domain, start, end)
    return ".".join(s.link for s in found[0]) if len(found) == 1 and found[0] and links.to_one(found[0]) else None


def one_record(domain, words):
    """The class of a record that has all these words, itself or through its links, and what each word is from there."""
    if not words:
        raise Unclear("there is no word of the ontology in it")
    for word in words:
        cls, _, rest = word.partition(".")
        if cls not in domain.classes or not rest or not domain.type_of(cls, rest):
            raise Unclear(f"{word} is not a word of the ontology")
    classes = list(dict.fromkeys(w.partition(".")[0] for w in words))
    for cls in classes:
        paths = {w: w.partition(".")[2] for w in words if w.startswith(f"{cls}.")}
        for word in words:
            at, _, rest = word.partition(".")
            if at != cls and (path := only_path(domain, cls, at)):
                paths[word] = f"{path}.{rest}"
        if len(paths) == len(set(words)):
            return cls, paths
    raise Unclear(f"{' and '.join(words)} do not belong to one record. Make a number of each, and a formula of the two")


def read_test(domain, f, said):
    """[(class, test)] for a condition of the form. A name or a number has to be in the question."""
    how, (cls, _, word) = f["test"], f["word"].partition(".")
    if cls in domain.classes and word == RUNS and domain.runs(cls):
        first, last = (day(f[k]) for k in (("value", "value") if "value" in f else ("first_day", "last_day")))
        if first > last:
            raise Unclear(f"{f['word']}: the first day is after the last")
        runs = domain.runs(cls)
        return [(cls, (runs["from"], RUNNING, (runs["until"], first, last, runs["last_day_counts"])))]
    if cls not in domain.classes or not (ask.known(domain, cls, word) or domain.type_of(cls, word)):
        raise Unclear(f"{f['word']} is not a word of the ontology")
    if how in ("is", "is not") and (both := two_words(domain, f["word"], f["value"])):
        cls, paths = one_record(domain, both)
        return [(cls, (paths[both[0]], f"{how} the", paths[both[1]]))]
    if how in ("is", "is not") and (detail := of_the_other(domain, f["value"])):
        return read_test(domain, f | detail, said)
    if how in ("is", "is not") and word in domain.refs(cls):  # Loan.member is Eva Lind, or Loan.member is adult
        to, listed = domain.refs(cls)[word], listed_in(domain, f["value"])
        near = [f"{path}{last}" for end, last in listed if (path := path_to(domain, to, end)) is not None]
        if len(near) != 1 and listed:
            raise Unclear(f"'{f['value'][0]}' is no name, it is a value of {' or '.join('.'.join(w) for w in listed)}")
        if not (last := near[0] if near else called_by(domain, to, f["value"])):
            raise Unclear(f"{f['word']} is a link, and nothing it leads to has a name")
        word = f"{word}.{last}"
        f = f | {"word": f"{cls}.{word}"}
    if how in ("is empty", "is not empty"):
        return [(cls, (word, how, None))]
    if isinstance(f.get("value"), str) and ends_before_it_begins(domain, f["word"], how, f["value"]):
        raise Unclear(
            f"no {plural(cls, 1)} has its {f['word']} {how.replace(' n days', '')} its own {f['value']}. That can only be about "
            f"two of them, and a condition looks at one"
        )
    if how in APART:
        return days_apart(domain, f, said)
    other = f.get("value")
    if isinstance(other, str) and other.partition(".")[0] in domain.classes:
        if other == f["word"]:
            raise Unclear(
                f"{f['word']} is compared with itself. An average or another number over many records is one of the numbers, "
                f"and keep compares the row with it"
            )
        cls, paths = one_record(domain, [f["word"], other])
        return [(cls, (paths[f["word"]], f"{how} the", paths[other]))]
    values = other if isinstance(other, list) else [other]
    if domain.type_of(cls, word) == "masked_ref" and (names := [v for v in values if not any(c.isdigit() for c in str(v))]):
        raise Unclear(f"'{names[0]}' is no {title(word)}, it has no digit in it. A name is one of {', '.join(all_names(domain))}")
    simple = {"at least": "above", "at most": "below", "is not": "is", "on or after": "after", "on or before": "before"}
    simple = simple.get(how.removesuffix(OR_EMPTY), how.removesuffix(OR_EMPTY))
    read = [ask.value(domain, cls, f | {"test": simple, "value": v}, said.written)[1] for v in values]
    if domain.type_of(cls, word) in NUMBERS:
        for n in read:
            said.number(n)
    listed = domain.field(*domain.end_of(cls, word)).get("values", [])
    if how == "is" and len(listed) > 1 and len(read) == len(listed):
        raise Unclear(
            f"{f['word']} is one of all its values, which holds for every {plural(cls, 1)}. So it does nothing for "
            f"'{f['asked_by']}'. If that is about how many there are, compare the number in keep"
        )
    return [(cls, (word, how, read if how in ("is", "is not") else read[0]))]


def two_words(domain, word, value):
    """The two words that are compared, if the value is no name but a word of the ontology. A visit away from the home clinic
    of the doctor is one where Visit.clinic is not Doctor.clinic."""
    said = value[0].strip() if isinstance(value, list) and len(value) == 1 else ""
    cls, _, rest = said.partition(".")
    if cls not in domain.classes or not rest or not domain.type_of(cls, rest):
        return None
    both = [the_thing_itself(domain, w) for w in (word, said)]
    kinds = [domain.type_of(*w.split(".", 1)) for w in both]
    kinds = ["name" if k in NAMES else leads_to(domain, w) if k == "link" else k for w, k in zip(both, kinds, strict=True)]
    if kinds[0] != kinds[1] or both[0] == both[1]:
        raise Unclear(f"{word} cannot be compared with {said}")
    return both


def of_the_other(domain, values):
    """Loan.book is "Book.genre is cooking" says something about the book, and not what it is called. What it is about is the
    genre, wherever the condition stands. Nothing if the values are names."""
    parts = [text.replace(" is ", " ").split() for text in values]
    words = [w for text in parts for w in text if "." in w and w.partition(".")[0] in domain.classes]
    said = [" ".join(w for w in text if w not in words) for text in parts]
    if not words or not any(said):
        return None
    steps = words[-1].split(".")
    last = max(n for n, step in enumerate(steps) if step in domain.classes)
    return {"word": ".".join(steps[last:]), "value": [text for text in said if text]}


def leads_to(domain, link):
    """The class at the end of a link: Doctor.clinic leads to a Clinic."""
    cls, last = domain.end_of(*link.split(".", 1))
    return domain.refs(cls)[last]


def the_thing_itself(domain, word):
    """The name of a clinic stands for the clinic: Visit.clinic.name is Visit.clinic."""
    link, _, last = word.rpartition(".")
    if "." not in link or domain.type_of(*link.split(".", 1)) != "link":
        return word
    to = leads_to(domain, link)
    return link if last in ("name", *names_of(domain, to)) or domain.type_of(to, last) == "person_name" else word


def all_names(domain):
    """The words that hold what a thing is called, and not its number."""
    kinds = {cls: domain.words(cls, 0) for cls in domain.classes}
    return [f"{cls}.{w}" for cls in kinds for w in names_of(domain, cls) if kinds[cls].get(w) in ("string", "person_name")]


def listed_in(domain, said):
    """The words that have all of these among their listed values: "adult" is no name of a member, it is a Member.level."""
    fields = [(cls, word, f.get("values", [])) for cls, c in domain.classes.items() for word, f in c["fields"].items()]
    return [(cls, word) for cls, word, values in fields if {*map(norm, said)} <= {*map(norm, values)}]


def path_to(domain, start, end):
    """What to write before a word of another class: "" for the class itself, None if there is no way or more than one."""
    path = "" if start == end else only_path(domain, start, end)
    return f"{path}." if path else path


def called_by(domain, cls, said):
    """The word that a person means when they call one of these by its name, or by its number if there is a digit in it."""
    kinds = domain.words(cls, 0)
    names = [w for w, kind in kinds.items() if kind == "person_name" or w == "name"]
    own = [w for w in names_of(domain, cls) if kinds.get(w) in NAMES and w not in names]
    by_number = own and any(c.isdigit() for text in said for c in text)
    return next(iter(own if by_number or not names else names), None)


def ends_before_it_begins(domain, word, how, other):
    """Reported again after it was finished: that is about another repair."""
    cls, _, own = word.partition(".")
    runs = domain.runs(cls)
    pair = [own, other.removeprefix(f"{cls}.")]
    pair = pair if "after" in how else pair[::-1] if "before" in how else []
    return bool(runs) and pair == [runs["from"], runs["until"]] and not how.startswith("on or")


def day(text):
    try:
        return parse_date(text)
    except ValueError as error:
        raise Unclear(str(error)) from None


def days_apart(domain, f, said):
    """How far two dates of one record are apart: returned more than 7 days after it was due. What comes at most 7 days
    after something does not come before it."""
    (how, way), other = APART[f["test"]], f["value"]
    cls, paths = one_record(domain, [w for w in (f["word"], other) if w != TODAY])
    word, other = paths[f["word"]], paths.get(other, other)
    try:
        said.number(n := Decimal(f["n"]))
    except InvalidOperation:
        raise Unclear(f"'{f['n']}' is no number of days") from None
    apart = ("-", word, other) if way == "after" else ("-", other, word)
    return [(cls, (apart, FURTHER[how], n))] + ([(cls, (apart, "at least", Decimal(0)))] if how == "at most" else [])


def add_test(domain, node, found, doubts, beside=()):
    """Hangs a test on the record it is about, however far away that is. Beside are all tests that say which records are
    meant: "who has an open order that no plan pays for" is about one order, and it has to be open too."""
    cls, test = found
    says, options = in_words(domain, cls, *test), [(None, way, way) for way in links.choices(domain, node.cls, cls)]
    if not options:
        raise Unclear(f"nothing ties a {node.cls} to a {cls}")
    _, way, _ = doubts.pick(node.cls, cls, options, says)
    turn = max((n for n, s in enumerate(way, 1) if s.many), default=0)
    none = "is not", "is empty"
    one_of_them = any(c == cls and t[1] not in none for c, t in beside) or [*beside].count(found) > 1
    if turn and test[1] in none and not one_of_them:
        raise Unclear(
            f"one {node.cls} can have many {plural(cls, 2)}, so '{says}' says nothing about all of them. "
            f"Count those that are, and keep the rows where that is 0"
        )
    for s in way[:turn]:
        node = node.child(s)
    at = "".join(f"{s.link}." for s in way[turn:])
    test = moved(test, lambda w: at + w)
    if test in node.tests:
        return
    # "Ends after today" and "has no end" cannot both hold. Whoever writes the two means that one of them is enough.
    word, how, _ = test
    either = next((t for t in node.tests if t[0] == word and "is empty" in (how, t[1]) and {how, t[1]} & CAN_BE_EMPTY), None)
    if either:
        node.tests.remove(either)
        word, how, value = test if either[1] == "is empty" else either
        test = (word, how + OR_EMPTY, value)
    node.tests.append(last_day(domain, node.cls, test, doubts.today))


def exclude(a, b):
    """No record passes both: it is in June and in July, or it is open and closed."""
    (word, how, mine), (other, test, theirs) = a, b
    if word != other or how != test or how not in ("is", "within"):
        return False
    if how == "within":
        return mine[1] < theirs[0] or theirs[1] < mine[0]
    return not {*map(str, mine)} & {*map(str, theirs)}


def one_of_them(tests):
    """Tests of which any one is enough, as a single one."""
    word, how, _ = tests[0]
    if how == "is":
        return word, how, list(dict.fromkeys(v for _, _, values in tests for v in values))
    out = []
    for first, last in sorted(tuple(v) for _, _, v in tests):
        if out and first <= out[-1][1] + timedelta(days=1):
            out[-1] = (out[-1][0], max(last, out[-1][1]))
        else:
            out.append((first, last))
    return (word, how, list(out[0])) if len(out) == 1 else (word, WITHIN_ANY, out)


def tangled(node):
    """The tests in a node that exclude each other, or None."""
    for a in node.tests:
        if any(exclude(a, b) for b in node.tests):
            return [t for t in node.tests if t[0] == a[0] and any(exclude(t, b) for b in node.tests)]
    return None


def either(tests):
    """Tests on one record. No order is of June and of July, so whoever writes both means that either of them is enough."""
    node = Node(tests[0][0], [tuple(t) for _, *t in tests]) if tests else None
    while node and (some := tangled(node)):
        node.tests = [t for t in node.tests if t not in some] + [one_of_them(some)]
    return [(node.cls, *t) for t in node.tests] if node else []


def untangle(domain, node, doubts):
    """ "The rentals of June and July" are those of one or the other. "Whoever rented in June and in July" may have to have
    one of each. A record of its own is needed for each then, with all its other tests."""
    node.tests = [tuple(t) for _, *t in either([(node.cls, *t) for t in node.tests])]
    hanging = []
    for step, child in node.hanging:
        spot = next((n for n in child.all() if tangled(n)), None)
        if (
            spot
            and step.many
            and doubts.one_for_each(node.cls, child.cls, [in_words(domain, spot.cls, *t) for t in tangled(spot)])
        ):
            for t in tangled(spot):
                copy = deepcopy(child)
                other = next(n for n in copy.all() if tangled(n))
                other.tests = [x for x in other.tests if x == t or not exclude(x, t)]
                hanging.append((step, copy))
        else:
            hanging.append((step, child))
    node.hanging = hanging
    for _, child in hanging:
        untangle(domain, child, doubts)


def of_the_same_one(domain, node, doubts):
    """ "Who has a visit coming up and still owes us for one": the bill is not one of the visit that is coming up. "Who had an
    x-ray in March" is about one visit. Every bill and every x-ray belongs to a visit, so both look the same here."""
    for step, child in [*node.hanging]:
        for further, last in [*child.hanging] if step.many and child.tests else []:
            if not further.many or not last.every():
                continue
            mine = [in_words(domain, child.cls, *t) for t in child.tests]
            others = [in_words(domain, *t) for t in tests_of(domain, last)]
            if not doubts.of_the_same(node.cls, child.cls, mine, last.cls, others):
                child.hanging.remove((further, last))
                node.hanging.append((step, Node(child.cls, [], [(further, last)])))


def one_or_two(domain, node, conditions, doubts):
    """ "Who borrowed a novel and brought a book back late": these can be two loans. "Who borrowed a novel in May" is about one.
    Only a question that puts an "and" between the two can mean two."""
    for step, child in [*node.hanging]:
        apart = said_apart(domain, child, conditions, doubts.said) if step.many else []
        for further in apart[1:]:
            both = [" and ".join(in_words(domain, child.cls, *t) for t in tests) for tests in (apart[0], further)]
            if doubts.can_be_two(node.cls, child.cls, *both):
                child.tests = [t for t in child.tests if t not in further]
                node.hanging.append((step, Node(child.cls, further)))
        one_or_two(domain, child, conditions, doubts)


def said_apart(domain, node, conditions, said):
    """The tests of a node, in groups that the question puts an "and" between. Those that exclude each other are for
    untangle."""
    places, groups = {}, []
    for c in conditions.values():
        for cls, test in c.tests or []:
            places |= {str(t): said.place(c.asked_by) for t in tests_of(domain, Node(cls, [test]))}
    found = [(places.get(str(tests_of(domain, Node(node.cls, [t]))[0])), t) for t in node.tests]
    if any(place is None for place, _ in found):
        return []
    for place, test in sorted(found, key=lambda f: f[0]):
        if groups and not said.joined(groups[-1][0], place):
            groups[-1][1].append(test)
        else:
            groups.append((place, [test]))
    tests = [some for _, some in groups]
    return [] if any(exclude(a, b) for a in node.tests for b in node.tests) else tests


def last_day(domain, cls, test, today):
    """A membership that ends today still runs today. "Ends after today, or never" would lose it, so the ontology says
    whether the last day counts."""
    what, how, value = test
    if not isinstance(what, str) or how not in (f"after{OR_EMPTY}", f"on or after{OR_EMPTY}") or value != today:
        return test
    end, word = domain.end_of(cls, what)
    runs = domain.runs(end) if end in domain.classes else None
    if not runs or runs["until"] != word:
        return test
    return what, ("on or after" if runs["last_day_counts"] else "after") + OR_EMPTY, value


def same_things(domain, rows, tests):
    """Two entries about the same thing are one, unless their tests exclude each other: an agent is not the holder.
    Two dates of two kinds of records are one as well, if both are by month: every month has both numbers."""
    out = []
    for row in rows:
        same = next((r for r in out if is_same(r, row, tests)), None)
        if not same:
            out.append(row)
            continue
        same.show += [w for w in row.show if w not in same.show]
        same.words |= row.words
        tests[:] = [(same if r is row else r, t) for r, t in tests]
    return out


def is_same(a, b, tests):
    if a.words or b.words:
        return bool(a.words and b.words) and a.by == b.by != "value" and not a.words.keys() & b.words.keys()
    mine, theirs = ({(c, t[0]): t[2] for r, (c, t) in tests if r is row and t[1] == "is"} for row in (a, b))
    return (a.cls, a.via) == (b.cls, b.via) and not any(mine[w] != theirs[w] for w in mine.keys() & theirs.keys())


def about_the_row(domain, table):
    """A test on the thing of the row says which rows there are, also if it stands with the numbers: "sold per drink" has
    no row for bread. Only if every number of the row has it, otherwise the row has something else to show."""
    per_row = [n for n in table.numbers if n.name in table.trees]
    for k, row in enumerate(table.rows):
        if row.words or not per_row:
            continue
        found = []
        for n in per_row:
            way, mine = way_to(table.trees[n.name], k), []
            for at, test in placed(domain, n.of):
                if way and at[: len(way)] == way and links.to_one(at[len(way) :]):
                    lead = "".join(f"{s.link}." for s in at[len(way) :])
                    mine.append(moved(test, lambda w, lead=lead: lead + w))
            found.append(mine)
        for test in found[0]:
            if all(test in tests for tests in found) and test not in row.of.tests:
                row.of.tests.append(test)


def way_to(branch, k):
    """The steps from the top of a tree to one entry of rows."""
    if branch.thing == k or k in branch.values:
        return ()
    return next(((s, *way) for s, b in branch.next if (way := way_to(b, k)) is not None), None)


def known_parts(domain, table, tree, taken, said):
    for name in words_in(tree):
        if "." not in name and name not in taken:
            raise Unclear(f"{name} is not worked out yet. A formula uses numbers and formulas that stand before it")
        if name not in taken:
            word_of_row(domain, table, name)
    for constant in formula.numbers(tree):
        said.number(constant)


def word_of_row(domain, table, name):
    """(which entry of rows, the word from there) for a word that a formula takes from the row itself."""
    cls, _, word = name.partition(".")
    for n, row in sorted(
        enumerate(table.rows), key=lambda entry: bool(entry[1].words)
    ):  # a loan has a day before a month has one
        if row.words:
            if row.words.get(cls) == word:
                return n, word
            continue
        via = ".".join(row.named) + "." if row.named else None
        if via and name.startswith(via):
            return n, name[len(via) :]
        if row.cls == cls and domain.type_of(cls, word):
            return n, word
        if cls in domain.classes and word and (path := only_path(domain, row.cls, cls)) and domain.type_of(cls, word):
            return n, f"{path}.{word}"
    raise Unclear(f"'{name}' is no number from above, and no word of the row")


def kind_in(domain, table, name):
    """Is this part of a formula a number or a date?"""
    if name == TODAY:
        return "date"
    if name in [n.name for n in table.numbers]:
        n = next(n for n in table.numbers if n.name == name)
        if n.sum is None or n.give == "count":
            return "number"
        return formula.kind(n.sum, lambda w: number_or_date(domain, n.of.cls, w))
    if name in [f[0] for f in table.formulas]:
        tree = next(f[1] for f in table.formulas if f[0] == name)
        return formula.kind(tree, lambda part: kind_in(domain, table, part))
    n, word = word_of_row(domain, table, name)
    row = table.rows[n]
    return number_or_date(domain, next(iter(row.words)) if row.words else row.cls, word)


def which_row(domain, table, name):
    """(which entry of rows, a word of it): the best of each Branch, or of each Member.city. An entry that is this very word
    comes first."""
    cls, _, word = name.partition(".")
    for n, row in enumerate(table.rows):
        if row.words.get(cls) == word if row.words else name in (row.cls, ".".join(row.named or ())):
            return n, None
    return word_of_row(domain, table, name)


# ---------- what belongs to which row ----------


@dataclass
class Branch:
    """A record on the way from what is counted to its row. It can be the thing of a row, and it can have values that make
    rows. Most records on the way are neither."""

    cls: str
    thing: int | None = None  # which entry of rows it is
    values: list = field(default_factory=list)  # which entries of rows take a value from it
    next: list = field(default_factory=list)  # (step, branch)
    only: list = field(default_factory=list)  # [[node, ...]]: it has to pass one of each, because this very record is meant

    def every(self):
        return [self, *(b for _, branch in self.next for b in branch.every())]


def tie(domain, table, doubts):
    """Finds the tree that ties every number to its row, and the things of a row to each other."""
    rows, things = table.rows, [k for k, r in enumerate(table.rows) if not r.words]
    for n in table.numbers:
        tie_number(domain, table, n, doubts)
    if rows and (not table.trees or len(things) == len(rows)):
        try:
            table.trees[None] = grow(domain, rows, doubts, first=things[0] if things else 0, quiet=bool(table.trees))
        except Unclear:
            if not table.trees:
                raise  # otherwise the numbers say which things go together
            return
        the_very_record(domain, table.trees[None], rows, doubts)


def tie_number(domain, table, n, doubts):
    if table.rows and not n.everything:
        about = f'"{n.name}", {what_number(domain, table, n)}, for '
        tree = grow(domain, table.rows, doubts, n.of.cls, counted=n.sum is None, about=about, name=n.name, within=n.within)
        table.trees[n.name] = tree
        if tree.thing is not None:
            adds_up(domain, n, table.rows[tree.thing])


def unrelated(domain, table):
    """A row for every pair of a repair and a rental of the same bike. The two have nothing to do with each other, so every
    number stands there again and again. That is what comes out if everything that is added up is made a row as well. It is
    only fine if something compares the two, such as the days from one to the other."""
    rows, tree = table.rows, table.trees.get(None) or next(iter(table.trees.values()), None)
    things = [k for k, r in enumerate(rows) if not r.words]
    trees = [*(t for _, t, _ in table.formulas), *(("-", what, than) for what, _, than in table.keep)]
    used = [[w for w in words_in(t) if w not in table.names()] for t in trees]
    together = [{word_of_row(domain, table, w)[0] for w in words} for words in used]
    for a, b in ((a, b) for a in things for b in things if a < b and tree):
        shared = links.loose(between(tree, a, b))
        if shared in [rows[k].cls for k in things] and not any({a, b} <= some for some in together):
            one, other, shared = (plural(cls, 1) for cls in (rows[a].cls, rows[b].cls, shared))
            raise Unclear(
                f"there is a row for every pair of a {one} and a {other} of the same {shared}, and the two have nothing to do "
                f"with each other. What is only counted or added up has no entry in rows. rows says what one line stands for"
            )


def between(tree, a, b):
    """The way from one thing of a row to another one, along the tree that ties them."""
    to_a, to_b = way_to(tree, a), way_to(tree, b)
    same = next((n for n, (x, y) in enumerate(zip(to_a, to_b, strict=False)) if x != y), min(len(to_a), len(to_b)))
    return (*(s.back() for s in reversed(to_a[same:])), *to_b[same:])


def adds_up(domain, n, row):
    """A number over one record alone adds nothing up. It is fine for a word of the thing itself, next to its name. But if
    the row does not even say which thing it is, one row was meant to stand for many of them."""
    names, own = {*names_of(domain, row.cls), *domain.key_words(row.cls)}, (*NUMBERS, "date", "period")
    itself = names & {*row.show} or any(domain.type_of(row.cls, w) in own for w in row.show)
    if n.sum is None or not itself:
        word = f"{row.cls}.{next((w for w in row.show if w not in names), 'word')}"
        raise Unclear(
            f"every row is one {row.cls}, so {n.name} is about that one alone. For one row that stands for all "
            f"{plural(row.cls, 2)} with the same value, each is that word: {word}"
        )


def the_very_record(domain, tree, rows, doubts):
    """A test on the record that ties two things has to hold for that record, not for any other one. The books Eva has now
    are those on her open loans, not every book she ever had because she has an open loan. Unless the question wants all of
    them: "who has an open loan, and what did they borrow altogether"."""
    around = {id(b): [*b.next] for b in tree.every()}
    for b in tree.every():
        for step, other in b.next:
            around[id(other)].append((step.back(), b))

    def meant(row, child, other):
        tests = [in_words(domain, *t) for t in tests_of(domain, child)]
        listed = [r.cls for r in (rows[k] for part in other.every() for k in [part.thing] if k is not None) if r is not row]
        return not tests or not listed or not doubts.all_of_them(row.cls, listed, child.cls, tests)

    for b in tree.every():
        if b.thing is not None:
            row = rows[b.thing]
            hold(
                around,
                b,
                Node(
                    row.cls, [], [(s, c) for s, c in row.of.hanging if any(meant(row, c, o) for t, o in around[id(b)] if t == s)]
                ),
            )
        b.only += [[rows[k].of] for k in b.values if rows[k].of.every()]


def hold(around, branch, node):
    """The tests on what hangs on a record have to hold for the very ones that the way goes on with. If there are two, one for
    June and one for July, it goes on with either of them."""
    for step in dict.fromkeys(s for s, _ in node.hanging):
        children = [c for s, c in node.hanging if s == step]
        for s, other in around[id(branch)] if any(c.every() for c in children) else ():
            if s == step:
                other.only.append(children)
                if len(children) == 1:
                    hold(around, other, children[0])


def on_its_way(tree, node):
    """ "How many members borrowed something at each branch in May": the loan of May is the one that ties a member to the
    branch, and not any other loan of theirs."""
    hold({id(b): b.next for b in tree.every()}, tree, node)


def grow(domain, rows, doubts, start=None, counted=False, first=None, quiet=False, about="", name="", within=None):
    """The shortest tree from a record to every entry of rows. The nearest entry is tied first, the next one to whatever
    is nearest then: an agent hangs on the policy, not on the claim, once the policy is in the tree."""
    root = Branch(start or rows[first].cls)
    todo = [k for k in range(len(rows)) if k != first and (within is None or k in within)]
    if first is not None:
        stands_for(root, rows, first)
    while todo:
        found = {k: nearest(domain, root, rows[k], counted) for k in todo}
        k = min(todo, key=lambda k: (len(found[k][0][1]) if found[k] else 99, k))
        if not found[k]:
            missing = f"nothing ties a {root.cls} to a {rows[k].cls}"
            raise Unclear(f'{missing}. A number that is the same for every row is over "{EVERYTHING}"')
        end = found[k][0][1][-1].end if found[k][0][1] else root.cls
        spot, way, whole = doubts.pick(root.cls, end, found[k], about + what_row(domain, rows[k]), quiet, name)
        if rows[k].words and links.loose(whole):
            word = ".".join(next(iter(rows[k].words.items())))
            raise Unclear(f"a {root.cls} has no {word}. Give each_value the word of {root.cls} that fits as well")
        for n, s in enumerate(way, 1):
            spot = step_to(spot, s, alone=n == len(way) and not rows[k].words)
        stands_for(spot, rows, k)
        todo.remove(k)
    return root


def stands_for(branch, rows, k):
    if rows[k].words:
        branch.values.append(k)
    else:
        branch.thing = k


def many_ties(tree):
    """The records that tie things together because there can be many of them: a customer and a shop have a purchase in common.
    What a purchase belongs to itself is a part of it."""
    return [b for spot in tree.every() for s, b in spot.next if s.many and b.thing is None]


def step_to(spot, step, alone):
    """The next record on a way. Two ways that begin the same go through the same record: one line of an order has the
    product and the warehouse it came from. Only a thing of a row is a record of its own, unless a link leads to just one."""
    found = next((b for s, b in spot.next if s == step and (not step.many or not alone and b.thing is None)), None)
    if not found:
        spot.next.append((step, found := Branch(step.end)))
    return found


def nearest(domain, root, row, counted):
    """The ways from anything in the tree to this entry that can be meant: [(spot, way, all of it from the top)]."""
    options = [
        (spot, way, (*leading_to(root, spot), *way))
        for spot in root.every()
        for cls in (row.words or [row.cls])
        for way in from_spot(domain, root, row, spot, cls, counted)
    ]
    if row.named:  # the question names the link, so another one does not count
        ends = lambda way: way and (way[-1].start, way[-1].link, way[-1].many) == (*row.named, False)  # noqa: E731
        options = [o for o in options if ends(o[1])] or options
    options = [o for o in options if not links.loose(o[2])] or options
    if any(links.to_one(way) for _, way, _ in options):  # a rental of one bike is of the model of that bike, not of any other
        options = [o for o in options if o[0] is root or links.to_one(o[1])]
    shortest = min((len(way) for _, way, _ in options), default=0)
    near = [o for o in options if len(o[1]) == shortest]
    if all(spot is root and links.to_one(way) for spot, way, _ in near):
        return [o for o in options if o[0] is root and links.to_one(o[1])]
    return near


def leading_to(root, spot):
    """The steps from the top of a tree to one of its records."""
    return () if root is spot else next(((s, *w) for s, b in root.next if (w := leading_to(b, spot)) is not None), None)


def from_spot(domain, root, row, spot, cls, counted):
    """The ways from one record in the tree to a record of this class. None at all if it is that record itself."""
    if spot.cls != cls:
        found = links.choices(domain, spot.cls, cls)
        if row.via and row.via[0] != spot.cls:  # the way to where the link starts, and then the link
            to = [w for w in links.ways(domain, spot.cls, row.via[0]) if links.to_one(w)]
            found = [*found, *((*w, links.Step(*row.via, cls, False)) for w in to)]
        return found
    if row.words:
        return [()]
    if row.via and row.via[0] == cls:
        return [(links.Step(*row.via, cls, False),)]
    if spot.thing is not None:  # another entry of the same class, such as the agent next to the holder
        return links.siblings(domain, cls)
    if spot is root and counted and links.to_itself(domain, cls):
        return links.to_itself(domain, cls)  # employees counted for each employee are those who report to them
    return [()]


# ---------- what nothing in the table looks at ----------


def part_of(domain, cls, at=""):
    """{class: the links to it} for what a record is a part of: the line of an order, the order. That is in its key. Or the
    record has no day and no state of its own, so it says nothing without the thing that it always belongs to."""
    out, spec = {}, domain.classes[cls]
    own = any(kind == "date" for kind in domain.words(cls, 0).values()) or any(
        domain.did_not_happen(cls, w) for w in spec["fields"]
    )
    for word, to in domain.refs(cls).items():
        needs = word in spec["identity"]["key"] or not own and spec["refs"][word].get("required")
        if needs and to != cls and at.count(".") < 3:
            out = {to: f"{at}{word}."} | part_of(domain, to, f"{at}{word}.") | out
    return out


def falls_with(domain, cls, at=""):
    """{class: the links to it} for what takes a record along if it was called off. The ontology says that of every link. If
    nobody has asked yet, it is what the record is a part of."""
    out, parts = {}, part_of(domain, cls)
    for word, to in domain.refs(cls).items():
        says = domain.part_of(cls, word)
        if (to in parts if says is None else says) and to != cls and at.count(".") < 3:
            out = {to: f"{at}{word}."} | falls_with(domain, to, f"{at}{word}.") | out
    return out


def called_off(domain, parts, things=()):
    """The words that can say that a record was cancelled, or is only planned, and that nothing looks at yet:
    {(class, word): (these values, [(node, the word from there)])}. That is about the records themselves, what they are a
    part of, and what their tests look at. The things of the rows have tests of their own."""
    out = {}
    for node in parts:
        near, settled = {node.cls: ""} | falls_with(domain, node.cls), {}
        for steps, test in placed(domain, node):
            end = steps[-1].end if steps else node.cls
            for word in words_of(test):
                settled.setdefault((end, word), set()).update(states_settled(domain, end, word, test))
            if links.to_one(steps) and not any(domain.part_of(s.start, s.link) is False for s in steps):
                near.setdefault(end, "".join(f"{s.link}." for s in steps))
        for cls, at in near.items():
            for word in domain.classes[cls]["fields"] if cls == node.cls or cls not in things else ():
                known = settled.get((cls, word), set())
                if left := [v for v in domain.did_not_happen(cls, word) if not known & {v, None}]:
                    values, places = out.setdefault((cls, word), ([], []))
                    values += [v for v in left if v not in values]
                    places.append((node, at + word))
    return out


def states_settled(domain, cls, word, test):
    """The states that a test leaves nothing to ask about, None for all of them. "Is not cancelled" says nothing about those
    that are only planned. And "is out or planned" is two things in one: the question may only mean what is out."""
    gone = {*domain.did_not_happen(cls, word)}
    if test[1].removesuffix(OR_EMPTY) == "is not":
        return test[2]
    both = test[1] == "is" and gone & {*test[2]} and {*test[2]} - gone
    return gone - {*test[2]} if both else [None]


def open_ended(domain, node, looks_at=()):
    """The parts of a tree where a thing with a beginning and an end is looked for, and nothing says when. Not if it is found
    by its own name, or by something that it did: whoever handed out a bike in May may have left since."""

    def says_which(n):
        own = {*names_of(domain, n.cls), *domain.key_words(n.cls)}
        own |= {w for w, kind in domain.words(n.cls, 0).items() if kind == "person_name"}
        return any(how == "is" and word in own for word, how, _ in n.tests)

    out = []
    for n in [n for n in node.all()[1:] if n.tests] if any(c.every() for _, c in node.hanging) else [node]:
        runs = domain.runs(n.cls)
        seen = {w.removeprefix(f"{n.cls}.") for w in looks_at if w} | {w for t in n.tests for w in words_of(t)}
        if runs and not says_which(n) and not seen & {runs["from"], runs["until"]}:
            out.append(n)
    return out


def settled_by(domain, table, n):
    """[(class, link, amount, thing, the link to it)] of what is booked against the amounts of a number, such as the payments
    for an order. The amounts stand in the order itself, or in its lines. The link is None if the number is about some of the
    lines only, because nobody knows which line a payment was for."""
    out = []
    for of, at in ({n.of.cls: ""} | (part_of(domain, n.of.cls) if n.give == "total" else {})).items():
        own = {f"{of}.{w}" for w in words_in(n.sum)}
        for other in domain.classes:
            for word, (link, what) in domain.pays_off(other).items():
                if domain.refs(other)[link] == of and (what in own or at and what.partition(".")[0] in (of, n.of.cls)):
                    whole = not at or as_a_whole(domain, table, n, of, at)
                    out.append((other, link, word, of, at.rstrip(".") if whole else None))
    return out


def as_a_whole(domain, table, n, of, at):
    """Is the number about whole orders, and not about some of their lines?"""
    if at.count(".") > 1 or any(cls == n.of.cls for cls, *_ in tests_of(domain, n.of)):
        return False
    of_it = lambda cls, word: word.startswith(at) if cls == n.of.cls else cls == of or only_path(domain, of, cls)  # noqa: E731
    return all(of_it(cls, w) for r in table.rows for cls, w in (r.words or {r.cls: ""}).items())


def picked_by(domain, table):
    """[(row, amount)]: the amounts of the things themselves that decide which rows there are, such as the largest payment."""
    names = [table.order_by] if table.first else []
    names += [w for what, _, than in table.keep for side in (what, than) if not isinstance(side, date) for w in words_in(side)]
    found = [word_of_row(domain, table, name) for name in dict.fromkeys(names) if name not in table.names()]
    rows = [(table.rows[k], word) for k, word in found if not table.rows[k].words]
    return [(row, word) for row, word in rows if "." not in word and domain.type_of(row.cls, word) in NUMBERS]


def running(domain, cls, day):
    """The test for what is there on this day."""
    runs = domain.runs(cls)
    return runs["from"], RUNNING, (runs["until"], day, day, runs["last_day_counts"])


# ---------- in words ----------


def placed(domain, node, at=()):
    """Every test in a node with the steps that lead to it. A link that all its words begin with is a step too."""
    for test in node.tests:
        steps, cls = at, node.cls
        while link := shared_link(domain, cls, test):
            steps, cls = (*steps, links.Step(cls, link, domain.refs(cls)[link], False)), domain.refs(cls)[link]
            test = moved(test, lambda w: w.partition(".")[2])
        yield steps, test
    for s, n in node.hanging:
        yield from placed(domain, n, (*at, s))


def tests_of(domain, node):
    """(class, word or formula, test, value) of every test in a tree, with the class that it is really about."""
    return [(steps[-1].end if steps else node.cls, *test) for steps, test in placed(domain, node)]


def shared_link(domain, cls, test):
    first = {w.partition(".")[0] if "." in w else None for w in words_of(test)}
    link = first.pop() if len(first) == 1 else None
    return link if link in domain.refs(cls) else None


def in_words(domain, cls, what, test, value):
    """One test for the model: Loan.lent_on within 2026-01-01 to 2026-01-31."""
    full = lambda w: w if w == TODAY else f"{cls}.{w}"  # noqa: E731
    says = formula.text(formula.renamed(what, full))
    if value is None:
        return f"{says} {test}"
    if test.endswith(" the"):
        return f"{says} {test.removesuffix(' the')} {full(value)}"
    if test == RUNNING:
        end, first, last, _ = value
        return f"running {f'on {first}' if first == last else f'within {first} to {last}'}, from {says} to {full(end)}"
    if test == WITHIN_ANY:
        return f"{says} within {' or '.join(f'{a} to {b}' for a, b in value)}"
    if isinstance(what, str) and domain.type_of(cls, what) == "masked_ref":
        test = "ends in" if test == "is" else "does not end in"
    between = " to " if test == "within" else " or "
    test, empty = test.removesuffix(OR_EMPTY), OR_EMPTY if test.endswith(OR_EMPTY) else ""
    return f"{says} {test} {between.join(map(str, value)) if isinstance(value, list) else value}{empty}"


def only(domain, node, lead):
    """The tests in words. A member who has a loan of a novel and a loan of a cookbook: no loan is both, but he can have two."""
    said = [in_words(domain, node.cls, *test) for test in node.tests]
    for step, child in node.hanging:
        inside = " and ".join(in_words(domain, *test) for test in child.every())
        said.append(f"it has a {child.cls}{f' where {inside}' if inside else ''}" if step.many else inside)
    return f", {lead} {' and '.join(filter(None, said))}" if any(said) else ""


def what_row(domain, row):
    if row.words:
        by = "" if row.by == "value" else f"{row.by} of "
        return f"each {by}{' or '.join(f'{c}.{w}' for c, w in row.words.items())}{only(domain, row.of, 'only where')}"
    name = ".".join(row.via) if row.via else row.cls
    shown = f", showing {', '.join(f'{name}.{w}' for w in row.show)}"
    return f"each {name}{only(domain, row.of, 'only where')}{shown}"


def what_number(domain, table, n):
    """A number in words. Also stands next to the answer, so a person can see what was counted."""
    if n.sum is None:
        what = f"the number of {n.of.cls} records"
    elif n.give == "count":
        what = f"the number of different {n.of.cls}.{n.sum}"
    else:
        what = f"the {n.give} of {formula.text(formula.renamed(n.sum, lambda w: w if w == TODAY else f'{n.of.cls}.{w}'))}"
    tied, tree = [], table.trees.get(n.name)
    for k, row in enumerate(table.rows if tree else []):
        if way := way_to(tree, k):
            to = "row" if len(table.rows) == 1 else ".".join(row.via) if row.via else row.cls
            to = ".".join(next(iter(row.words.items()))) if row.words and len(table.rows) > 1 else to
            tied.append(f"to the {to} by {' and '.join(dict.fromkeys(s.word for s in way))}")
    belong = f" that belong {', and '.join(tied)}" if tied else " whatever the row" if table.rows and n.everything else ""
    of_each = {"total": "added up for each {} first", "largest": "the largest of each {}", "smallest": "the smallest of each {}"}
    per = f", {of_each[n.per[2]].format(n.per[0])}" if n.per else ""
    minus = f", with {' and '.join(n.minus[1])} taken off" if n.minus else ""
    less = f", with the {n.less[0]}.{n.less[2]} of the {plural(n.less[0], 2)} for it taken off" if n.less else ""
    return f"{what}{belong}{only(domain, n.of, 'only those where')}{minus}{less}{per}"


def classes_of(table):
    """Every class that something is read from, also those that are only on the way."""
    nodes = [part.of for part in [*table.rows, *table.numbers]]
    out = {c for node in nodes for c in node.classes()} | {n.less[0] for n in table.numbers if n.less}
    return sorted(out | {b.cls for tree in table.trees.values() for b in tree.every()})


def formula_text(tree, how):
    says = {PERCENT: ", in percent", SO_FAR: ", added up from the first row to this one"}
    says |= {CHANGE: ", the change from the row before", PERCENT_CHANGE: ", the change from the row before in percent"}
    return f"{formula.text(tree)}{says.get(how, '')}"


def sorting(table):
    first = f", and only the first {table.first}" if table.first else ""
    if table.first_of_each is not None:
        k, word = table.first_of_each
        row = table.rows[k]
        first += f" of each {' '.join(row.words.values()) if row.words else f'{row.cls}.{word}' if word else row.cls}"
    return f"{table.order_by}, the {table.order}{first}"


def row_test(k):
    what, test, than = k
    return f"{formula.text(what)} {test} {formula.text(than)}"


def over_rows(table, give, of):
    """What is worked out over all rows, in words."""
    if isinstance(of, tuple):
        return f"the share of them where {row_test(of)}, in percent"
    if give == "count" and of is not None:
        return f"how many different {plural(table.rows[of].cls, 2)} are in them"
    says = {"count": "how many rows there are", "share": "what share of all rows these are, in percent"}
    return says.get(give) or f"the {give} of {of}"


def gets(domain, table):
    """What the person will get, in words. Written by code, so the second look does not have to guess."""
    out = []
    if table.rows:
        out.append(f"A table with one row for {', and '.join(what_row(domain, r) for r in table.rows)}.")
    if table.numbers or table.formulas:
        out.append("In each row:" if table.rows else "These numbers:")
    out += [f"- {n.name}: {what_number(domain, table, n)}" for n in table.numbers]
    out += [f"- {name}: {formula_text(tree, how)}" for name, tree, how in table.formulas]
    out += [f"Only rows where {row_test(k)}." for k in table.keep]
    if table.order_by:
        out.append(f"Sorted by {sorting(table)}.")
    if table.overall:
        out.append(f"And over all these rows: {over_rows(table, *table.overall)}.")
    if read := [c for c in table.conditions.values() if c.tests]:
        out.append("How the question was read:")
        out += [f'- "{c.asked_by}": {" and ".join(in_words(domain, cls, *test) for cls, test in c.tests)}' for c in read]
    if table.ties:
        out.append("How things are tied together, where the data has more than one way:")
        out += [f"- {what}: by {way}" for what, way in table.ties.items()]
    return "\n".join(out)
