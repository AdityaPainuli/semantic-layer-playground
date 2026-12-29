"""Works a table out. Every number is read and added up on its own, and only then the numbers are put side by side.

The other way round goes wrong without a sound. Join policies with their claims and then add up the premiums, and a policy
with two claims pays twice. Here a number is always worked out over different records, each one once, for the row they
belong to.

What nobody can know stays unknown. It is never left out and never a zero. If it decides which rows there are, or if it is
all that was asked for, there is no answer, and the person hears why.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import permutations
from math import prod

from semlayer.audit import receipts
from semlayer.context import completeness as enough
from semlayer.context import formula, links, table
from semlayer.context.ask import NAMES
from semlayer.context.facts import Ids
from semlayer.context.formula import Value
from semlayer.context.gather import NotFound, gather, readable, seen_by, spelled_out, unit_of
from semlayer.context.wording import describe, names_of, plural, title
from semlayer.values import norm, show

FURTHER = ("above", "below", "at least", "at most")
SOURCES_CAN = ("is", "within", "before", "after", "above", "below")  # the other tests are done here, on what was read
NONE_HERE, LEFT_OUT = "none here", "left out"  # no record at the end of a link, or one that does not pass
NOTHING, NOT_KNOWN = ("nothing",), ("not known",)  # the rows of records that have no value
MANY = 400  # more days than that in a row are not looked at one by one
ANY = "any"  # a number that is not for this part of the row
ONE_BY_ONE = (table.SO_FAR, table.CHANGE, table.PERCENT_CHANGE)  # these go from one row to the next


class Unsure(Exception):
    """A value that nobody can know. The message says why."""


@dataclass(frozen=True)
class Unknown:
    why: str


@dataclass
class Line:
    """One row of the answer."""

    key: tuple
    cells: dict  # {name: Value, None if there is nothing to work out, or Unknown}
    behind: dict  # {name of a number: the records it was worked out from}


@dataclass
class Result:
    lines: list = field(default_factory=list)
    alone: dict = field(default_factory=dict)  # {entry of rows: things that go with nothing}, such as a member without a loan
    overall: object = None
    everyone: int = 0  # how many rows there were before any was dropped
    over: int | None = None  # how many rows the overall number is made of, if that is not all of them
    passing: int | None = None  # how many of the rows are the share that was asked for
    reasons: list = field(default_factory=list)  # why there is no answer
    notes: list = field(default_factory=list)


# ---------- reading ----------


class Reader:
    """Reads records for a table, with every check that a single request goes through: may this person see them, does a
    name exist, can anybody tell if a record belongs, is the time covered, is a file missing."""

    def __init__(self, world, packs, gaps, actor, today, rule_of):
        self.world, self.packs, self.gaps, self.actor, self.today = world, packs, gaps, actor, today
        self.rule_of, self.rules, self.names = rule_of, {}, {}
        self.reasons, self.notes, self.used = [], [], {}

    def rule(self, cls, words, shown=()):
        """What this person may see of a class, as filters. What is read is written down."""
        if cls not in self.rules:
            self.rules[cls] = [r] if (r := self.rule_of(cls)) else []
        before = self.used.setdefault(cls, {})
        if new := {
            w: w in words for w in dict.fromkeys([*words, *shown]) if before.get(w, False) < (w in words) or w not in before
        }:
            scope = f"only what leads to {self.actor['name']}" if self.rules[cls] else "every row"
            receipts.fact_read(self.actor, "answer a question", cls, list(new), scope)
            before |= new
        return self.rules[cls]

    def find_names(self, node):
        """Every name in the tests. Raises if no source has one like it, or if it can be more than one."""
        for word, test, value in node.tests:
            if test.removesuffix(table.OR_EMPTY) in ("is", "is not") and word not in self.world.domain.terms_of(node.cls):
                self.spelled(node.cls, word, value)
                self.same_name(node.cls, word, value)
        for _, child in node.hanging:
            self.find_names(child)

    def same_name(self, cls, word, values):
        """Two people can have one name. Then the answer is about both, and the person has to hear that."""
        end, last = self.world.domain.end_of(cls, word)
        if self.world.domain.type_of(end, last) != "person_name":
            return
        for v in values:
            found = self.world.load(
                end, names_of(self.world.domain, end), [(last, "one of", self.spelled(cls, word, [v]))], self.rule_of_all(end)
            )
            if len(found) > 1:
                self.notes.append(
                    f"{len(found)} {plural(end, 2)} are called {v}: {enough.called(self.world, end, found)}. All of them count"
                )

    def rule_of_all(self, cls):
        return [r] if (r := self.rule_of(cls)) else []

    def go_together(self, asked):
        """ "Eva's loan L4", and L4 is somebody else's. A 0 would sound as if she had one."""
        domain, own = self.world.domain, {n.name: n.of for n in asked.numbers}
        for name, tree in asked.trees.items():
            ways = [(table.way_to(tree, k), row.of) for k, row in enumerate(asked.rows)]
            nodes = [((), own[name])] if name else []
            nodes += [(way, node) for way, node in ways if way is not None and links.to_one(way)]
            named = []  # the links that lead there from the record at the top, the word, and what the question says
            for way, node in nodes:
                for word, test, said in node.tests:
                    if test == "is" and domain.type_of(node.cls, word) in NAMES:
                        *at, last = [*(step.link for step in way), *word.split(".")]
                        named.append((at, last, said))
            for (at, word, said), (further, other, meant) in permutations(named, 2):
                if len(further) > len(at) and further[: len(at)] == at:  # so the second one is always the same for the first
                    cls, other = domain.end_of(tree.cls, ".".join([*at, word]))[0], ".".join([*further[len(at) :], other])
                    both = [(w, "one of", self.spelled(cls, w, v)) for w, v in ((word, said), (other, meant))]
                    if not self.world.load(cls, [], both, self.rule(cls, [word, other])):
                        first, second = (f"with the {title(w)} {' or '.join(v)}" for w, v in ((word, said), (other, meant)))
                        end = enough.a(domain.end_of(cls, other)[0])
                        raise NotFound(f"No {plural(cls, 1)} {first} goes with {end} {second}.")

    def spelled(self, cls, word, values):
        """What the question says, in every form that a source may write it in."""
        for v in values:
            if (cls, word, v) not in self.names:
                self.names[cls, word, v] = readable(self.world, cls, word, "is", v, self.rule_of, self.notes)[1]
        return list(dict.fromkeys(x for v in values for x in self.names[cls, word, v]))

    def passing(self, node, words=(), shown=()):
        """The records that pass every test of a node, with these words. One that nobody can judge is a reason not to answer."""
        world, domain, cls = self.world, self.world.domain, node.cls
        terms = domain.terms_of(cls)
        in_tests = [w for t in node.tests for w in table.words_of(t) if w not in terms]
        rule, linked = self.rule(cls, [*words, *in_tests], shown), []
        for step, child in node.hanging:
            found = self.passing(child, [step.link] if step.many else [])
            ids = {r.get(step.link) if step.many else r["#identity"] for r in found}
            linked.append(("" if step.many else step.link, "one of", Ids(ids - {None})))
        plain = [(w, t, v[0] if w in terms else v) for w, t, v in node.tests if t in SOURCES_CAN and isinstance(w, str)]
        plain += [(w, "within", [v[0][0], v[-1][1]]) for w, t, v in node.tests if t == table.WITHIN_ANY]
        later = [t for t in node.tests if t[1] not in SOURCES_CAN or not isinstance(t[0], str)]
        own, terms, never = spelled_out(domain, cls, plain, self.today)
        filters = [(w, "one of", self.spelled(cls, w, v)) if t == "is" else (w, t, v) for w, t, v in own]
        needed = [*words, *shown, *(w for w, *_ in [*own, *terms]), *(w for tests in never for w, *_ in tests)]
        needed += [w for t in later for w in table.words_of(t)]
        found = gather(world, cls, list(dict.fromkeys(needed)), [*linked, *filters, *terms], rule, never, self.rule_of)
        sure, maybe = [], list(found.maybe)
        for r in found.sure:
            judged = [(table.words_of(t)[0], self.judge(cls, r, *t)) for t in later]
            if all(ok for _, ok in judged):
                sure.append(r)
            elif not any(ok is False for _, ok in judged):
                maybe.append((r, [(w, "unknown") for w, ok in judged if ok is None]))
        self.reasons += enough.records(world, cls, sure, maybe)
        self.one_currency(node, sure)
        self.covered(node, found, filters, terms, never or later or linked, rule, sure)
        return sure

    def one_currency(self, node, records):
        """ "More than 500" is true for 5,000 rupees and for 600 dollars, and these are not alike."""
        for word, test, value in node.tests:
            if test in FURTHER and isinstance(word, str) and isinstance(value, Decimal):
                units = {unit_of(self.world, node.cls, r, word) for r in records} - {None}
                if len(units) > 1:
                    self.reasons.append(f"These are in {enough.listed(sorted(units))}, and that cannot be compared.")

    def judge(self, cls, record, word, test, value):
        """A test that is not done by a source, on one record: True, False, or None if nobody can tell."""
        if test == table.RUNNING:
            return self.runs(cls, record, word, *value)
        if not isinstance(word, str):
            try:
                found = formula.work_out(word, lambda name: self.single(cls, record, name))
            except Unsure:
                return None
            return found is not None and compared(found.of, test, value)
        world, end = self.world, self.world.domain.end_of(cls, word)
        said = [v for v, _ in world.differs(cls, record, word)] or [world.value(cls, record, word)]
        if test in ("is empty", "is not empty"):
            return (said == [None]) == (test == "is empty")
        if test.endswith(" the"):
            other = world.value(cls, record, value)
            if gone := [w for w, v in ((value, other), (word, said[0])) if v is None]:
                return False if all(self.is_empty(cls, record, w) for w in gone) else None
            said = [world.domain.compared(*end, v) for v in said]
            value, test = world.domain.compared(*end, other), test.removesuffix(" the")
        elif test.removesuffix(table.OR_EMPTY) == "is not":
            value = self.spelled(cls, word, value)
            link = word.rpartition(".")[0]
            if test == "is not" and link and world.value(cls, record, link) is None:
                return False  # it is in no other branch either
        found = set()
        for v in said:
            if v is None:
                fine = test == "is not" or test.endswith(table.OR_EMPTY)
                found.add(fine if self.is_empty(cls, record, word) else None)
            elif test == table.WITHIN_ANY:
                found.add(any(first <= v <= last for first, last in value))
            elif test == "within":
                found.add(value[0] <= v <= value[1])
            elif isinstance(value, list):
                found.add((world.domain.compared(*end, v) in value) == (test == "is"))
            else:
                found.add(compared(v, test.removesuffix(table.OR_EMPTY), value))
        return found.pop() if len(found) == 1 else None

    def runs(self, cls, record, begins, ends, first, last, last_day_counts):
        """Has it begun by the last day, and is it not over before the first? An end that is empty has not come yet."""
        try:
            start = self.single(cls, record, begins)
            if start is None or start.of > last:
                return False
            end = self.single(cls, record, ends)
        except Unsure:
            return None
        return end is None or end.of > first or last_day_counts and end.of == first

    def single(self, cls, record, word):
        """One value for a formula. None if there is none, which is not the same as nobody knowing it."""
        if word == table.TODAY:
            return Value(self.today)
        if ways := self.world.differs(cls, record, word):
            said = " or ".join(dict.fromkeys(show(v) for v, _ in ways))
            raise Unsure(f"The sources disagree on the {title(word)} of {enough.called(self.world, cls, [record])}: {said}.")
        value = self.world.value(cls, record, word)
        if value is None:
            if self.is_empty(cls, record, word):
                return None
            raise Unsure(f"The {title(word)} is not known for {enough.called(self.world, cls, [record])}.")
        return Value(value if isinstance(value, date) else Decimal(value), unit_of(self.world, cls, record, word))

    def one_of_several(self, cls, record, word):
        """The same next to other values. Without a discount a line is sold at its full price, and not at none."""
        value = self.single(cls, record, word)
        return Value(Decimal(0)) if value is None and self.world.domain.empty_is_zero(cls, word) else value

    def is_empty(self, cls, record, word):
        """There is no value. Is that how it is, or does nobody know it? A loan without a member has no city of the member."""
        first, _, rest = word.partition(".")
        to = self.world.domain.refs(cls).get(first)
        if not to or not rest or record.get(first) is None:
            return self.world.domain.may_be_empty(cls, first if to else word)
        found = self.world.known.get(to, {}).get(record[first])
        return bool(found) and self.is_empty(to, found, rest)

    def covered(self, node, found, filters, terms, state, rule, sure):
        """Is everything here that could belong to these records? And if there are none, is that certain?"""
        world, domain, cls, tests = self.world, self.world.domain, node.cls, [*filters, *terms]
        subject = [f for f in filters if "." in f[0] or domain.type_of(cls, f[0]) in (*NAMES, "date", "period")]
        if not any("." not in f[0] and domain.type_of(cls, f[0]) in NAMES for f in filters):
            why, remarks = enough.files(world, self.packs, [cls, *found.linked_classes], self.gaps, cls, filters, rule)
            why += enough.time(world, cls, tests, [f for f in subject if "." in f[0]], rule, self.today)
            may_see = lambda c: seen_by(world, c, self.rule_of)  # noqa: E731
            self.reasons += why + enough.leftovers(world, cls, found.scope, found.placed, tests, may_see)
            self.notes += remarks
        if not sure and not self.reasons:
            if not enough.none_for_sure(world, cls, subject, len(subject) < len(filters) or terms or state, rule):
                self.reasons.append(f"No source has {enough.a(cls)}{table.only(domain, node, 'where').removeprefix(',')}.")

    def across(self, step, records, words):
        """The records at the other end of a step: {handle of a record: those that belong to it}."""
        world, other = self.world, step.end
        rule = self.rule(other, [*words, step.link] if step.many else words)
        if step.many:
            ids, out = {r["#identity"] for r in records} - {None}, {}
            for r in world.load(other, [step.link, *words], [(step.link, "one of", Ids(ids))], rule) if ids else []:
                out.setdefault(r.get(step.link), []).append(r)
            return {handle(r): out.get(r["#identity"], []) for r in records}
        ids = {r.get(step.link) for r in records} - {None}
        found = {r["#identity"]: r for r in world.load(other, words, must=[("", "one of", Ids(ids)), *rule])} if ids else {}
        return {handle(r): [found[r[step.link]]] if r.get(step.link) in found else [] for r in records}


def handle(record):
    """What tells one record from another. Without an identity that is its place in the source."""
    if record["#identity"]:
        return record["#identity"]
    place = record["#from"][0]
    return ("row", *(str(place.get(part)) for part in ("source", "table", "row", "file", "record")))


def compared(a, test, b):
    return {
        "is": a == b,
        "is not": a != b,
        "above": a > b,
        "below": a < b,
        "at least": a >= b,
        "at most": a <= b,
        "before": a < b,
        "after": a > b,
        "on or before": a <= b,
        "on or after": a >= b,
    }[test]


# ---------- the table ----------


class Combine:
    """One table, from the records to its rows."""

    def __init__(self, reader, asked):
        self.reader, self.world, self.domain, self.table = reader, reader.world, reader.world.domain, asked
        self.things = {}  # {entry of rows: {handle: record}}, the things that may have a row
        self.values = {}  # {(entry of rows, part of the key): the value as it was found}
        self.allowed = {}  # {id of a branch: the records it may go through}
        self.not_known = {}  # {entry of rows: records whose value nobody knows}
        self.empty = set()  # the keys of rows that only say that there was nothing, such as a month without a loan
        of_a_day = lambda r: r.words and (r.by != "value" or self.domain.type_of(*next(iter(r.words.items()))) == "date")  # noqa: E731
        self.dated = [k for k, r in enumerate(asked.rows) if of_a_day(r)]

    def run(self):
        t, out, tree = self.table, Result(), self.table.trees.get(None)
        for k, row in enumerate(t.rows):
            if not row.words:
                words = [*self.in_formulas(k), *(self.needs(tree) if tree and tree.thing == k else [])]
                shown = [*row.show, *names_of(self.domain, row.cls)]
                self.things[k] = {handle(r): r for r in self.reader.passing(row.of, words, shown)}
        counted = {n.name: self.reader.passing(n.of, self.words_of(n)) for n in t.numbers}
        for b in (b for some in t.trees.values() for b in some.every()):
            for nodes in b.only:
                passes = {handle(r) for node in nodes for r in self.reader.passing(node)}
                self.allowed[id(b)] = self.allowed.get(id(b), passes) & passes
        if not self.reader.reasons:
            groups = {n.name: self.by_row(n, counted[n.name]) for n in t.numbers if n.name in t.trees}
            whole = {n.name: self.cell(n, counted[n.name]) for n in t.numbers if n.name not in t.trees}
            for key in self.keys(groups, out):
                behind = {name: list(some.get(self.for_number(name, key), {}).values()) for name, some in groups.items()}
                behind |= {} if t.rows else counted
                cells = {n.name: whole[n.name] if n.name in whole else self.cell(n, behind[n.name]) for n in t.numbers}
                out.lines.append(Line(key, cells, behind))
            self.finish(out)
        out.reasons = list(dict.fromkeys([*self.reader.reasons, *out.reasons]))
        out.notes = list(dict.fromkeys([*self.reader.notes, *out.notes]))
        return out

    # ---------- what has to be read ----------

    def in_formulas(self, k):
        """The words of a thing that a formula, a test on the rows or the order needs."""
        t = self.table
        tests = [*t.keep, *([t.overall[1]] if t.overall and isinstance(t.overall[1], tuple) else [])]
        trees = [*(f[1] for f in t.formulas), *(side for what, _, than in tests for side in (what, than)), t.order_by]
        used = [name for tree in trees if tree is not None and not isinstance(tree, date) for name in table.words_in(tree)]
        found = [table.word_of_row(self.domain, t, name) for name in used if name not in t.names()]
        found += [t.first_of_each] if t.first_of_each and t.first_of_each[1] else []
        return [word for at, word in found if at == k]

    def words_of(self, n):
        tree = self.table.trees.get(n.name)
        return list(
            dict.fromkeys(
                [
                    *table.words_in(n.sum),
                    *(n.per[1:2] if n.per else []),
                    *(n.minus[:1] if n.minus else []),
                    *(self.needs(tree) if tree else []),
                ]
            )
        )

    def needs(self, branch):
        """What has to be read of a record to go on from it, and to know its row."""
        values = [self.table.rows[k].words[branch.cls] for k in branch.values]
        return list(dict.fromkeys([*(s.link for s, _ in branch.next if not s.many), *values]))

    # ---------- which rows there are ----------

    def keys(self, groups, out):
        """The key of every row. Things without a number have a row too, and a thing that goes with nothing is told apart."""
        t, tree, found = self.table, self.table.trees.get(None), []
        if not t.rows:
            return [()]
        if tree:
            first = tree.values[0] if tree.thing is None else tree.thing
            start = (
                self.things[first].values() if first in self.things else self.reader.passing(t.rows[first].of, self.needs(tree))
            )
            found = [key for keys in self.belongs(tree, list(start)).values() for key in keys]
        if not tree or not any(b.only for b in tree.every()):  # otherwise only certain records make a row
            found += [key for some in groups.values() for key in some if ANY not in key]
            self.empty = {*(more := self.empty_ones(found) if groups else [])} - {*found}
            found += more
        keys = [key for key in dict.fromkeys(found) if not {NONE_HERE, LEFT_OUT} & {*key} and not self.no_value(key, groups)]
        for k in self.things if len(t.rows) > 1 and tree else []:
            there = {key[k] for key in keys}
            alone = {key[k]: self.things[k][key[k]] for key in found if NONE_HERE in key and key[k] in self.things[k]}
            out.alone[k] = [r for h, r in alone.items() if h not in there]
        return keys

    def for_number(self, name, key):
        """The key without the parts that this number is not for: all loans of the branch, whatever the genre of the row."""
        within = next(n.within for n in self.table.numbers if n.name == name)
        return key if within is None else tuple(part if k in within else ANY for k, part in enumerate(key))

    def no_value(self, key, groups):
        """Loans that have not come back are in no month. Without a city is no city either, once cities are compared."""
        t = self.table
        for k, row in enumerate(t.rows):
            if row.words and key[k] == NOTHING and (k in self.dated or t.first or t.overall or t.keep):
                word = title(next(iter(row.words.values())))
                for name, some in groups.items():
                    if lost := some.get(key):
                        cls = next(n.of.cls for n in t.numbers if n.name == name)
                        is_are = "is" if len(lost) == 1 else "are"
                        self.reader.notes.append(f"{counted_as(cls, lost)} without {article(word)} {is_are} in no row")
                return True
        return False

    def empty_ones(self, found):
        """A month in which nothing was lent is a month too, and so is a genre that nobody borrowed. The records know
        nothing of them, so they have to be added. Next to other things only if every month counts, such as for a change."""
        t, changes = self.table, any(how in (table.CHANGE, table.PERCENT_CHANGE) for *_, how in self.table.formulas)
        if len(t.rows) == 1 and t.rows[0].words:
            return [(part,) for part in (self.all_times(0, found) if self.dated else self.all_values(0))]
        if len(self.dated) != 1 or not changes:
            return []
        k, parts = self.dated[0], None
        parts = self.all_times(k, found)
        others = dict.fromkeys(tuple(p for n, p in enumerate(key) if n != k) for key in found)
        return [(*o[:k], part, *o[k:]) for o in others for part in parts]

    def all_times(self, k, found):
        """Every month from the first day to the last one that the question asks for, or that there is something from. Not
        from before the very first record, and not from the future."""
        row, numbers = self.table.rows[k], [n for n in self.table.numbers if n.name in self.table.trees]
        days = [v for key in found if (v := self.values.get((k, key[k]))) is not None]
        if not days or row.by == "weekday":
            values = range(1, 8) if days else []
        else:
            limits = [self.spans(n, row) for n in numbers]
            spans = [some or [(min(days), max(days))] for some in limits]
            begins = [r[w] for cls, w in row.words.items() if "." not in w for r in self.world.load(cls, [w]) if r.get(w)]
            first = max(min(a for some in spans for a, _ in some), start := bucket(min([*begins, *days]), row.by))
            if begins and any(b < start for some in limits for _, b in some):
                things = " or ".join(plural(cls, 1) for cls in row.words)
                self.reader.notes.append(
                    f"The first {things} here is of {show(min(begins))}, so nothing is known of the time before"
                )
            last = min(max(b for some in spans for _, b in some), max([self.reader.today, *days]))
            asked = lambda v: any(bucket(a, row.by) <= v <= b for some in spans for a, b in some)  # noqa: E731
            values = [v for v in buckets(first, last, row.by) if asked(v)]
        parts = [(v, None) if row.by == "value" else (v,) for v in values]
        for part in parts:
            self.values.setdefault((k, part), part[0])
        return parts

    def spans(self, n, row):
        """[(first day, last day)] that a number is limited to, by the date that makes the rows."""
        out = []
        for cls, word, how, value in table.tests_of(self.domain, n.of):
            if row.words.get(cls) != word:
                continue
            if how in ("within", table.WITHIN_ANY):
                out += value if how == table.WITHIN_ANY else [value]
            elif how in ("after", "on or after"):
                out.append((value, self.reader.today))
        return out

    def all_values(self, k):
        """Every value that there is of a word, also if nothing that is counted has it. Fixed values are few, so they are
        always there. Any others only if it matters: none at all, the fewest, or something over all of them."""
        t, ((cls, word), *more) = self.table, self.table.rows[k].words.items()
        end, last = self.domain.end_of(cls, word)
        few = self.domain.type_of(cls, word) == "enum"
        if more or not (few or t.keep or t.overall or t.first and t.order.startswith("smallest")):
            return []
        parts, kept = {}, (list(self.reader.reasons), list(self.reader.notes))
        for n in (n for n in t.numbers if n.name in t.trees):
            tests = [t for c, *t in table.tests_of(self.domain, n.of) if c == end and (end != n.of.cls or t[0] == last)]
            for r in self.reader.passing(table.Node(end, [tuple(t) for t in tests]), [last]):
                value = self.world.value(end, r, last)
                if value is not None and not self.world.differs(end, r, last):
                    part = (self.domain.compared(end, last, value), unit_of(self.world, end, r, last))
                    parts[part] = self.values.setdefault((k, part), value)
        self.reader.reasons[:], self.reader.notes[:] = kept  # what is not known of the others does not matter here
        return list(parts)

    def by_row(self, n, records):
        """{key of a row: {handle: record}}. A record that belongs to two rows is in both, and in each of them once."""
        out, lost, missing = {}, [], {}
        found = {handle(r): r for r in records}
        for h, keys in self.belongs(self.table.trees[n.name], records).items():
            for key in keys:
                if not {NONE_HERE, LEFT_OUT} & {*key}:
                    out.setdefault(key, {})[h] = found[h]
            if all(NONE_HERE in key and LEFT_OUT not in key for key in keys):
                lost.append(found[h])
                missing |= {k: None for key in keys for k, part in enumerate(key) if part == NONE_HERE}
        if lost:
            what = " or ".join(dict.fromkeys(plural(self.table.rows[k].cls, 1) for k in sorted(missing)))
            self.reader.notes.append(
                f"{counted_as(n.of.cls, lost)} without {article(what)} {'is' if len(lost) == 1 else 'are'} in no row"
            )
        return out

    def belongs(self, tree, records):
        """{handle of a record: the keys of the rows it belongs to}."""
        size, found = range(len(self.table.rows)), self.combos(tree, records)
        tied = {k for b in tree.every() for k in [b.thing, *b.values]}
        key = lambda c: tuple(c.get(k, NONE_HERE) if k in tied else ANY for k in size)  # noqa: E731
        return {h: list(dict.fromkeys(map(key, some))) for h, some in found.items()}

    def combos(self, branch, records):
        """{handle: [{entry of rows: part of the key}]}: every combination of things and values that a record leads to."""
        allowed, out = self.allowed.get(id(branch)), {}
        records = list({handle(r): r for r in records if allowed is None or handle(r) in allowed}.values())
        for r in records:
            own = {k: self.part(k, branch.cls, r) for k in branch.values}
            if branch.thing is not None:
                own[branch.thing] = handle(r) if handle(r) in self.things[branch.thing] else LEFT_OUT
            out[handle(r)] = [own]
        for step, child in branch.next:
            linked = self.reader.across(step, records, self.needs(child))
            inside = self.combos(child, [r for some in linked.values() for r in some])
            none = {k: NONE_HERE for b in child.every() for k in [b.thing, *b.values] if k is not None}
            for r in records:
                more = [c for x in linked[handle(r)] for c in inside.get(handle(x), [])]
                # Someone else on the same record, such as the agent when the rows are for holders, is no row of its own.
                more = [c for c in more if LEFT_OUT not in c.values()] or more or [none]
                out[handle(r)] = [a | b for a in out[handle(r)] for b in more]
        return out

    def part(self, k, cls, record):
        """The value that makes the row, in the form two records are compared in."""
        row = self.table.rows[k]
        word = row.words[cls]
        if self.world.differs(cls, record, word):
            self.reader.reasons.append(f"The sources disagree on the {title(word)} of {self.called(cls, [record])}.")
        value = self.world.value(cls, record, word)
        if value is None:
            part = NOTHING if self.reader.is_empty(cls, record, word) else NOT_KNOWN
            if part == NOT_KNOWN:
                self.not_known.setdefault(k, {})[handle(record)] = (cls, record)
        elif row.by != "value":
            value = bucket(value, row.by)
            part = (value,)
        else:
            part = (self.domain.compared(*self.domain.end_of(cls, word), value), unit_of(self.world, cls, record, word))
        self.values.setdefault((k, part), value)
        return part

    # ---------- cells ----------

    def cell(self, n, records):
        try:
            return self.worked_out(n, records)
        except Unsure as error:
            return Unknown(str(error))

    def worked_out(self, n, records):
        cls = n.of.cls
        if n.sum is None:
            return Value(Decimal(len(records)))
        if n.give == "count":
            values = [(r, self.world.value(cls, r, n.sum)) for r in records]
            if unknown := [r for r, v in values if v is None and not self.reader.is_empty(cls, r, n.sum)]:
                raise Unsure(self.nobody_knows(n.sum, cls, unknown))
            end = self.domain.end_of(cls, n.sum)
            return Value(Decimal(len({self.domain.compared(*end, v) for _, v in values if v is not None})))
        read = self.reader.single if formula.one_value(n.sum) else self.reader.one_of_several
        values = [formula.work_out(n.sum, lambda word, r=r: read(cls, r, word)) for r in records]
        if n.minus:
            values = [v and Value(self.sign(cls, r, *n.minus) * v.of, v.unit) for r, v in zip(records, values, strict=True)]
        if n.less:
            off = self.booked_against(n, records)
            values = [
                v and formula.work_out(("-", "all", "off"), {"all": v, "off": off[handle(r)]}.get)
                for r, v in zip(records, values, strict=True)
            ]
        found = [v for v in values if v is not None]
        a_gap = isinstance(n.sum, tuple) or self.domain.empty_is_zero(cls, n.sum) is False
        if len(found) < len(values) and (n.give == "average" and found or n.give == "total" and a_gap):
            nothing = len(values) - len(found)
            has = "has" if nothing == 1 else "have"
            self.reader.notes.append(f"{nothing} {plural(cls, nothing)} {has} nothing to work out the {spaced(n.name)} from")
        if not found:
            return Value(Decimal(0)) if n.give == "total" else None
        if n.per:  # each order is added up first, or only its last payment counts
            sums = {}
            for r, v in zip(records, values, strict=True):
                sums.setdefault(self.world.value(cls, r, n.per[1]) or handle(r), []).extend([v] if v else [])
            found = [put_together(n.per[2], some, n.name) for some in sums.values() if some]
            if n.give == "average":
                those = f"{len(found)} {plural(n.per[0], len(found))} with {enough.a(cls)}"
                self.reader.notes.append(f"Only the {those} count for the {spaced(n.name)}")
        return put_together(n.give, found, n.name)

    def booked_against(self, n, records):
        """{handle of an order: what its payments come to}. If the records are lines, it stands at the first one of each order.
        A payment that was called off is none, and a refund counts the other way."""
        cls, link, word, thing, at = n.less
        if at:
            ends = self.reader.across(links.Step(n.of.cls, at, thing, False), records, [])
            first = {handle(end): h for h, some in reversed(ends.items()) for end in some}
            whole = table.Number(n.name, n.give, table.Node(thing), less=(*n.less[:4], ""))
            of_all = self.booked_against(whole, [end for some in ends.values() for end in some])
            return dict.fromkeys(ends, Value(Decimal(0))) | {h: of_all[end] for end, h in first.items()}
        gone = {w: [*v] for w in self.domain.classes[cls]["fields"] if (v := self.domain.did_not_happen(cls, w))}
        back = self.domain.taken_off(cls)
        linked, out = self.reader.across(links.Step(n.of.cls, link, cls, True), records, [word, *gone, *back]), {}
        for h, some in linked.items():
            some = [r for r in some if all(self.sign(cls, r, w, v) > 0 for w, v in gone.items())]
            found = [(r, v) for r in some if (v := self.reader.single(cls, r, word))]
            found = [Value(v.of * prod(self.sign(cls, r, w, off) for w, off in back.items()), v.unit) for r, v in found]
            out[h] = put_together("total", found, n.name) if found else Value(Decimal(0))
        return out

    def sign(self, cls, record, word, gone):
        other_way = self.reader.judge(cls, record, word, "is", self.reader.spelled(cls, word, gone))
        if other_way is None:
            raise Unsure(self.nobody_knows(word, cls, [record]))
        return -1 if other_way else 1

    def nobody_knows(self, word, cls, records):
        return f"The {title(word)} is not known for {self.called(cls, records)}."

    def called(self, cls, records):
        return enough.called(self.world, cls, records)

    def formula(self, tree, key, cells, how="number"):
        """A formula, a side of a test or what the rows are sorted by, for one row."""
        try:
            out = formula.work_out(tree, lambda name: self.one_of_row(name, key, cells, formula.one_value(tree)))
        except Unsure as error:
            return Unknown(str(error))
        except formula.Wrong as error:
            return Unknown(f"{str(error)[:1].upper()}{str(error)[1:]}.")
        if how == table.PERCENT and out:
            return Value(out.of * (1 if out.unit == "%" or formula.in_percent(tree) else 100), "%")
        return out

    def one_of_row(self, name, key, cells, alone):
        """What a name in a formula stands for: a number of the row, or a word of one of its things."""
        if name == table.TODAY:
            return Value(self.reader.today)
        if name in cells:
            if isinstance(cells[name], Unknown):
                raise Unsure(cells[name].why)
            return cells[name]
        k, word = table.word_of_row(self.domain, self.table, name)
        if k in self.things:
            read = self.reader.single if alone else self.reader.one_of_several
            return read(self.table.rows[k].cls, self.things[k][key[k]], word)
        value = self.values[k, key[k]]
        return Value(value if isinstance(value, date) else Decimal(value)) if value is not None else None

    # ---------- which rows stay, and in which order ----------

    def finish(self, out):
        t, late = self.table, self.worked_out_late()
        for name, tree, how in t.formulas:
            if name not in late:
                self.fill_in(out, name, tree, how)
        self.nobody_can_tell(out, [n for n in t.names() if n not in late])
        for k, some in self.not_known.items():
            (cls, _), *_ = some.values()
            why = self.nobody_knows(t.rows[k].words[cls], cls, [r for _, r in some.values()])
            (out.reasons if t.first or t.keep or t.overall else out.notes).append(why)  # they belong to one of the other rows
        out.everyone = len(out.lines)
        uses_late = lambda k: late & {*table.words_in(k[0]), *(() if isinstance(k[2], date) else table.words_in(k[2]))}  # noqa: E731
        self.keep(out, [k for k in t.keep if not uses_late(k)])
        if t.order_by not in late:
            self.sort(out)
        for name, tree, how in t.formulas:
            if name in late:
                self.fill_in(out, name, tree, how)
        self.nobody_can_tell(out, late)
        self.keep(out, [k for k in t.keep if uses_late(k)])
        if t.order_by in late:
            self.sort(out)
        self.only_the_first(out)
        if t.overall and not out.reasons:
            out.overall = self.over_all(out)
            if isinstance(out.overall, Unknown):
                out.reasons.append(out.overall.why)

    def worked_out_late(self):
        """What goes from one row to the next needs the rows in their order. Months have one of their own. For anything else
        it is the order that the question asks for, so these numbers come after the sorting."""
        late = set()
        for name, tree, how in self.table.formulas if not self.dated else ():
            if how in ONE_BY_ONE or late & {*table.words_in(tree)}:
                late.add(name)
        return late

    def nobody_can_tell(self, out, names):
        for name in names:
            cells = [line.cells[name] for line in out.lines]
            if cells and all(isinstance(c, Unknown) for c in cells):
                out.reasons += dict.fromkeys(c.why for c in cells[:3])

    def fill_in(self, out, name, tree, how):
        """One formula, in every row. It can use everything that stands before it."""
        for line in out.lines:
            line.cells[name] = self.formula(tree, line.key, line.cells, how)
        if how in ONE_BY_ONE:
            if self.dated:  # from month to month, whichever of them stay and however they are sorted
                self.in_time(out)
            (self.add_up if how == table.SO_FAR else self.differ)(name, out, how)

    def in_time(self, out):
        out.lines.sort(key=lambda line: [in_order(self.values[k, line.key[k]]) for k in self.dated])

    def same_line(self, line):
        """With a row for every month of every branch, the row before is that of the same branch."""
        return tuple(part for k, part in enumerate(line.key) if k not in self.dated) if self.dated else ()

    def differ(self, name, out, how):
        before = {}
        for line in out.lines:
            now, last = line.cells[name], before.get(self.same_line(line))
            before[self.same_line(line)], line.cells[name] = now, None
            if unknown := next((c for c in (now, last) if isinstance(c, Unknown)), None):
                line.cells[name] = unknown
            elif now is not None and last is not None:
                change = formula.work_out(("-", "now", "last"), {"now": now, "last": last}.get)
                if how == table.CHANGE:
                    line.cells[name] = change
                elif last.of:
                    line.cells[name] = Value(100 * change.of / last.of, "%")

    def add_up(self, name, out, how):
        """Every row gets the sum up to it. What is not known makes every sum after it unknown."""
        groups = {}
        for line in out.lines:
            so_far = groups.setdefault(self.same_line(line), [])
            so_far += [line.cells[name]] if line.cells[name] is not None else []
            unknown = next((c for c in so_far if isinstance(c, Unknown)), None)
            line.cells[name] = unknown or (put_together("total", so_far, name) if so_far else None)

    def keep(self, out, tests):
        for what, test, than in tests:
            self.one_unit(out, [self.formula(what, line.key, line.cells) for line in out.lines])
            out.lines = [line for line in out.lines if self.stays(line, what, test, than, out)]

    def one_unit(self, out, values):
        """5,000 rupees are not more than 900 dollars."""
        if len(units := {v.unit for v in values if isinstance(v, Value) and v.unit}) > 1:
            out.reasons.append(f"These are in {enough.listed(sorted(units))}, and that cannot be compared.")

    def stays(self, line, what, test, than, out):
        a = self.formula(what, line.key, line.cells)
        b = Value(than) if isinstance(than, date) else self.formula(than, line.key, line.cells)
        if unknown := next((x for x in (a, b) if isinstance(x, Unknown)), None):
            out.reasons.append(unknown.why)
            return False
        if a is None or b is None:
            out.notes.append(f"Rows without {article(spaced(formula.text(what if a is None else than)))} are left out")
            return False
        if a.unit != b.unit and a.unit and b.unit:
            out.reasons.append(f"{a.unit} and {b.unit} cannot be compared.")
        return compared(a.of, test, b.of)

    def sort(self, out):
        """In the order that the question asks for. An unknown one could be the first."""
        t = self.table
        if not t.order_by:
            self.in_time(out)
            return
        found = [(line, self.sorted_by(line)) for line in out.lines]
        unknown = [v.why for _, v in found if isinstance(v, Unknown)]
        if t.first:
            out.reasons += dict.fromkeys(unknown[:3])
            self.one_unit(out, [v for _, v in found])
            if gone := [line for line, v in found if v is None]:
                have, by = "has" if len(gone) == 1 else "have", spaced(t.order_by.rpartition(".")[2])
                them = "; ".join(filter(None, (self.name_of(line) for line in gone[:3])))
                more = f" and {len(gone) - 3} more" if len(gone) > 3 else ""
                named = f": {them}{more}" if them else ""
                out.notes.append(
                    f"{len(gone)} of the rows {have} no {by} at all, and {'is' if len(gone) == 1 else 'are'} not in here{named}"
                )
        known = [(line, v.of) for line, v in found if isinstance(v, Value)]
        known.sort(key=lambda pair: pair[1], reverse=t.order.startswith("largest"))
        rest = [] if t.first else [line for line, v in found if not isinstance(v, Value)]
        out.lines = [line for line, _ in known] + rest

    def name_of(self, line):
        """What the things of a row are called."""
        named = [(self.table.rows[k].cls, some[line.key[k]]) for k, some in self.things.items() if line.key[k] in some]
        return ", ".join(describe(self.world, cls, r) for cls, r in named)

    def only_the_first(self, out):
        """Equal ones share a place, so a "top 5" can have six rows."""
        t, stay, before = self.table, [], {}
        if not t.first:
            return
        for line in out.lines:
            v = self.sorted_by(line).of
            better = before.setdefault(self.group(line, *t.first_of_each) if t.first_of_each else "", [])
            if sum(other != v for other in better) < t.first:
                stay.append(line)
            better.append(v)
        out.lines = stay

    def group(self, line, k, word):
        """What a row has in common with others, where only the best one of each counts."""
        if word is None:
            return line.key[k]
        value = self.world.value(self.table.rows[k].cls, self.things[k][line.key[k]], word)
        return norm(value) if isinstance(value, str) else value

    def sorted_by(self, line):
        name = self.table.order_by
        if name not in line.cells:
            k, word = table.word_of_row(self.domain, self.table, name)
            thing = self.things[k][line.key[k]] if k in self.things else None
            value = self.world.value(self.table.rows[k].cls, thing, word) if thing else self.values[k, line.key[k]]
            if isinstance(value, str):
                return Value(norm(value))
        return self.formula(name, line.key, line.cells)

    def over_all(self, out):
        """One number over the rows that are left."""
        try:
            return self.of_all_rows(out, *self.table.overall)
        except Unsure as error:
            return Unknown(str(error))

    def of_all_rows(self, out, give, of):
        t = self.table
        if give == "count":  # a month without any is only one of them if the question asks for such months
            lines = out.lines if t.keep else [line for line in out.lines if line.key not in self.empty]
            different = {line.key[of] for line in lines} if of is not None else lines
            return Value(Decimal(len(different)))
        if isinstance(of, tuple):
            self.one_unit(out, [self.formula(of[0], line.key, line.cells) for line in out.lines])
            passes = {id(line): self.stays(line, *of, out) for line in out.lines}
            lines = self.no_more_than(out, give, lambda line: passes[id(line)])
            out.everyone, out.passing = len(lines), sum(passes[id(line)] for line in lines)
            return Value(Decimal(100 * out.passing) / out.everyone, "%") if out.everyone and not out.reasons else None
        if give == "share":
            return Value(Decimal(100 * len(out.lines)) / out.everyone, "%") if out.everyone else None
        lines, number = self.no_more_than(out, give, lambda line: line.cells[of]), self.number(of)
        if give == "total" and number and number.name in t.trees and number.give in ("count", "total"):
            out.over = len(lines)
            return self.together(lines, number)
        if give == "total" and (used := self.numbers_in(of)) and any(self.shared(lines, n) for n in used):
            return self.over_shared(lines, of, used)
        cells = [line.cells[of] for line in lines]
        if unknown := next((c for c in cells if isinstance(c, Unknown)), None):
            return unknown
        found = [c for c in cells if c is not None]
        out.over = len(found)
        if not found:
            return None
        zero = sum(c.of == 0 for c in found)
        if give == "average" and 0 < zero < len(found):
            without = put_together(give, [c for c in found if c.of != 0], of)
            out.notes.append(f"{zero} of the {len(found)} have 0. Without them the average is {written(without)}")
        return put_together(give, found, of)

    def no_more_than(self, out, give, what):
        """The three busiest can be four, if two share the last place. A total takes three of them, whichever these are. If it
        makes a difference, nobody can say which one was meant."""
        first = self.table.first
        if not first or self.table.first_of_each or len(out.lines) <= first:
            return out.lines
        last = self.sorted_by(out.lines[first - 1])
        tied = [line for line in out.lines if self.sorted_by(line) == last]
        if any(what(line) != what(tied[0]) for line in tied):
            raise Unsure(
                f"{len(tied)} of the rows share the last place of the first {first}, and the {give} depends on which one counts."
            )
        return out.lines[:first]

    def number(self, name):
        return next((n for n in self.table.numbers if n.name == name), None)

    def numbers_in(self, name):
        """Every number of the row that a formula is made of, also through other formulas."""
        if number := self.number(name):
            return [] if number.everything else [number]
        tree = next((tree for n, tree, _ in self.table.formulas if n == name), None)
        return [n for part in (table.words_in(tree) if tree else ()) for n in self.numbers_in(part)]

    def shared(self, lines, number):
        """Is a record behind two of the rows? A member can borrow at two branches."""
        behind = [handle(r) for line in lines for r in line.behind[number.name]]
        return len(behind) > len({*behind})

    def together(self, lines, number):
        """A number over some rows as if they were one, so what is in two of them counts once."""
        return self.cell(number, list({handle(r): r for line in lines for r in line.behind[number.name]}.values()))

    def over_shared(self, lines, name, used):
        """A formula over rows that share records. It is worked out again, from what all of them have together."""
        cells = lines[0].cells | {n.name: self.together(lines, n) for n in used}
        for other, tree, how in self.table.formulas:
            if own := [w for w in table.words_in(tree) if w not in self.table.names()]:
                if other == name:
                    raise Unsure(
                        f"The rows share records, and the {spaced(name)} takes the {title(own[0])} of each row. That cannot be added up."
                    )
                continue
            cells[other] = self.formula(tree, lines[0].key, cells, how)
            if other == name:
                return cells[other]
        return None


def put_together(give, values, name):
    """The total, the average, the smallest or the largest of some values in one unit."""
    units = {v.unit for v in values if v.unit or v.of != 0} or {None}
    if len(units) > 1:
        raise Unsure(f"The {spaced(name)} is in {enough.listed(sorted(map(str, units)))}, and these cannot be put together.")
    of, unit = [v.of for v in values], units.pop()
    if give in ("smallest", "largest"):
        return Value(min(of) if give == "smallest" else max(of), unit)
    whole = sum(of, Decimal(0))
    return Value(whole if give == "total" else whole / len(of), unit)


def bucket(day, by):
    """The month, quarter or year a day is in, as its first day. A weekday is a number, 1 is Monday."""
    if by == "weekday":
        return day.isoweekday()
    month = {"month": day.month, "quarter": 3 * ((day.month - 1) // 3) + 1, "year": 1}.get(by)
    return date(day.year, month, 1) if month else day


def buckets(first, last, by):
    """Every month from one day to another, as its first day. Nothing if there are too many to be meant."""
    out, day = [], bucket(first, by)
    while day <= last and len(out) < MANY:
        out.append(day)
        if by == "value":
            day += timedelta(days=1)
            continue
        month = day.month + {"month": 1, "quarter": 3, "year": 12}[by]
        day = date(day.year + (month - 1) // 12, (month - 1) % 12 + 1, 1)
    return out if len(out) < MANY else []


def in_order(value):
    return (value is None, value if value is not None else 0)


# ---------- for a person ----------

WEEKDAYS = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()


def written(value):
    """A cell. Numbers get two decimals at most."""
    if value is None:
        return "none"
    if isinstance(value, Unknown):
        return "unknown"
    if isinstance(value.of, date):
        return show(value.of)
    cents = value.of.quantize(Decimal("0.01"), ROUND_HALF_UP)
    number = value.of if value.of == value.of.to_integral_value() else cents
    if value.unit == "%":
        return f"{show(number)}%"
    if value.unit and formula.CURRENCY.match(value.unit):
        return show(cents, value.unit)
    if value.unit == formula.DAYS and number == 1:
        return "1 day"
    return f"{show(number)} {value.unit}" if value.unit else show(number)


def bucket_name(value, by):
    if by == "weekday":
        return WEEKDAYS[value - 1]
    if by == "month":
        return f"{value:%b %Y}"
    if by == "quarter":
        return f"Q{(value.month + 2) // 3} {value.year}"
    return str(value.year) if by == "year" else show(value)


def spaced(name):
    return name.replace("_", " ")


def article(name):
    return f"{'an' if name[:1] in 'aeiou' else 'a'} {name}"


def counted_as(cls, records):
    return f"{len(records)} {plural(cls, len(records))}"
