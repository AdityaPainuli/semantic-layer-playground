"""Is there enough to answer? The same checks as for a request in the form, for a query that the model wrote.

A query says nothing about what it could not know. A bill without a due date is not in the list of late bills, and nobody
hears of it. So code reads from the query which records it is about, and looks at these once more: does every one of them
belong for sure, is every number known, do the sources agree, is the time covered, is a page missing. What it cannot read
from a query, such as a test on something worked out, it leaves alone: a doubt is only raised about records it is sure of."""

import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from sqlglot import exp

from semlayer.context import completeness as enough
from semlayer.context.combine import Reader
from semlayer.context.gather import NotFound, seen_by
from semlayer.context.links import Step
from semlayer.context.present import row
from semlayer.context.table import Node
from semlayer.context.wording import names_of
from semlayer.query.guard import is_thing, origin, scopes
from semlayer.query.words import ID, LINK, TERM, UNIT, WORD
from semlayer.values import norm

DAY = timedelta(days=1)
EVERY = "every one of them"
TESTS = {exp.GT: "above", exp.GTE: "at least", exp.LT: "below", exp.LTE: "at most"}
TURNED = {exp.GT: exp.LT, exp.GTE: exp.LTE, exp.LT: exp.GT, exp.LTE: exp.GTE}
ON_DAYS = {"above": "after", "at least": "on or after", "below": "before", "at most": "on or before"}


class NotRead(Exception):
    """A test that has no form in words of the ontology."""


@dataclass
class Doubts:
    reasons: list = field(default_factory=list)  # why there is no answer
    notes: list = field(default_factory=list)  # what is good to know
    rows: list = field(default_factory=list)  # the records in doubt, with every value the sources give
    conflict: list = field(default_factory=list)  # those values


def doubts(question, asked, shelf, packs, gaps, today, result, behind, wanted=()):
    """result: the rows the query found. behind: for each of them the ids of the records it was made from, if that is known.
    wanted: the columns that the question asks for."""
    reader, out = Reader(shelf.world, packs, gaps, shelf.actor, today, shelf.rule_of), Doubts()
    nothing, used = [], records_behind(behind, shelf)
    empty = is_empty(result, behind)
    for table, node, whole, numbers in nodes(asked, shelf.sheet):
        cls = node.cls
        before, found = len(reader.reasons), []
        if whole:
            try:
                found = reader.passing(node, [c.word for c, _ in numbers])
            except NotFound as error:
                return Doubts([str(error)])
            if not empty and not found and not used.get(table):  # an answer without them: a client with no order at all
                del reader.reasons[before:]
        else:  # only what holds whatever else the query asks for
            rule = [r] if (r := shelf.rule_of(cls)) else []
            why, remarks = enough.files(shelf.world, packs, [cls], gaps, cls, [], rule)
            reader.reasons += why
            reader.notes += remarks
            nothing.append(cls)
        for column, how in numbers:
            unknown(reader, cls, used.get(table, found), column.word, how, out)
    rules_left_over(asked, shelf, reader)
    if not reader.reasons and not out.reasons:
        not_there(question, asked, shelf, [] if empty else result, used, wanted, out)
    if empty and not reader.reasons and nothing and not all(enough.only_live(shelf.world, cls) for cls in nothing):
        reader.reasons.append("Nothing was found, and nobody can say if that is because there is nothing.")
    out.reasons = list(dict.fromkeys(map(open_ended, [*out.reasons, *reader.reasons])))
    out.notes = list(dict.fromkeys([*out.notes, *reader.notes]))
    return out


def open_ended(reason):
    """A time without a first or a last day, in words for a person."""
    reason = reason.replace(f"within {date.min} to ", "until ")
    return re.sub(rf"within (\S+) to {date.max}", r"from \1 on", reason)


def is_empty(result, behind):
    """No record passed. A sum of nothing is still one row of the result, so the records behind it have to tell."""
    return not result or behind is not None and not any(ids for made_from in behind for ids in made_from.values())


def records_behind(behind, shelf):
    """{table: the records that the result was made from}. Empty if nobody can tell."""
    ids = {}
    for made_from in behind or []:
        for table, numbers in made_from.items():
            ids.setdefault(table, dict.fromkeys(numbers)).update(dict.fromkeys(numbers))
    return {table: [r for n in numbers if (r := shelf.records[table].get(n))] for table, numbers in ids.items()}


def unknown(reader, cls, records, word, how, out):
    """Numbers that are added up have to be there, and the sources have to agree on them. For the largest one it is enough
    if no unknown one could be larger."""
    world = reader.world
    records = [r for r in records if world.value(cls, r, word) is not None or not reader.is_empty(cls, r, word)]
    if how != EVERY:
        order, first = how
        if not enough.order(world, cls, records, {"order_by": word, "order": order, "first": first})[1]:
            return
    rows = [row(world, cls, r, [word]) for r in records]
    in_doubt = enough.unsure(rows, word)
    if in_doubt:
        out.reasons += enough.numbers(cls, word, rows)
        out.rows += [r for r in in_doubt if r not in out.rows]
        out.conflict += [e["value"] for r in in_doubt for e in r["either"].get(word, [])]


def not_there(question, asked, shelf, result, used, wanted, out):
    """An empty cell is no answer. In a list one value may be missing, but not all of what was asked for. Only where the
    ontology says what empty means, such as "not back yet", is it an answer."""
    if not result:
        return
    root, sheet = scopes(asked.tree)[-1], shelf.sheet
    for n, chosen in enumerate(getattr(root.expression, "selects", [])):
        if any(r[n] is not None for r in result):
            continue
        node = chosen.unalias()
        at = origin(node, root) if isinstance(node, exp.Column) else None
        name = chosen.alias_or_name.replace("_", " ").strip()
        if not at:
            out.reasons.append(f"There is nothing here to work out the {name} from.")
            continue
        cls, column = sheet.things[at[0]].cls, sheet.things[at[0]].columns[at[1]]
        if column.kind != WORD:
            continue
        word = column.word.partition(".")[0]
        if shelf.domain.empty_means(cls, word):
            continue
        more = any(v is not None for r in result for v in r)
        if more and chosen.alias_or_name not in wanted and not named(name, question):
            continue  # nobody asked for it, such as the number of the bill next to a payment
        if gone := used.get(at[0], []):
            rows = [row(shelf.world, cls, r, [word]) for r in gone]
            out.reasons += enough.numbers(cls, word, rows)
            out.rows += rows
        else:
            out.reasons.append(f"The {name} is not known.")


def named(column, question):
    """Does the question have a word of this column? "Opened" is one for the day it was opened on."""
    said = norm(question).split()
    return any(len(w) > 3 and any(q.startswith(w[:5]) for q in said) for w in norm(column).split())


def rules_left_over(asked, shelf, reader):
    """If the query follows a link that a rule finds, everything the rule could not place may be missing from the answer."""
    for table, columns in asked.uses.items():
        cls = shelf.sheet.things[table].cls
        for name in columns:
            relation = shelf.domain.relations.get(shelf.sheet.things[table].columns[name].word)
            if relation and relation["from"] == cls:
                to = relation["to"]
                rule = [r] if (r := shelf.rule_of(to)) else []
                scope, _ = shelf.world.split(to, names_of(shelf.domain, to), [], rule)
                see = lambda c: seen_by(shelf.world, c, shelf.rule_of)  # noqa: E731
                reader.reasons += enough.leftovers(shelf.world, to, scope, {}, [], see)


# ---------- from a query to the records it is about ----------


def nodes(asked, sheet):
    """Every thing the query reads: (table, its records as a Node, does the Node say all of it, the numbers added up)."""
    out = []
    for scope in scopes(asked.tree):
        select = scope.expression
        if not isinstance(select, exp.Select):
            continue
        here = {name: sheet.things[s.name] for name, s in scope.sources.items() if is_thing(s) and s.name in sheet.things}
        tests, links, open_ones = read(select, here, sheet)
        summed = {}
        for a, how in in_numbers(select, scope):
            for c in a.find_all(exp.Column):
                about = here[c.table].columns.get(c.name) if c.table in here else None
                if (
                    about
                    and about.kind == WORD
                    and "." not in about.word
                    and (about.sql in ("numeric", "bigint") or how != EVERY)
                ):
                    summed.setdefault(c.table, []).append((about, how))
        for name, thing in here.items():
            node, whole = grow(name, here, tests, links, open_ones, set(), sheet.domain)
            out.append((thing.name, node, whole, summed.get(name, [])))
    return out


def in_numbers(select, scope):
    """[(a part of the query that works with numbers, does every one of them matter or only the largest)]"""
    out = [(a, EVERY) for a in scope.find_all(exp.Sum, exp.Avg)]
    for a in scope.find_all(exp.Min, exp.Max):
        alone = isinstance(a.this, exp.Column) and not select.args.get("group")
        out.append((a, ("largest" if isinstance(a, exp.Max) else "smallest", 1) if alone else EVERY))
    limit, order = select.args.get("limit"), select.args.get("order")
    if limit and order and not select.args.get("group") and (n := number(limit.expression)):
        first = order.expressions[0]
        if isinstance(first.this, exp.Column):
            out.append((first.this, ("largest" if first.args.get("desc") else "smallest", int(n))))
    return out


def grow(name, here, tests, links, open_ones, seen, domain):
    """A thing with its own tests, and those of the things its links lead to."""
    node, whole = Node(here[name].cls, list(tests.get(name, []))), name not in open_ones
    for column, other in links.get(name, []):
        if other in seen or other not in here:
            continue
        child, all_of_it = grow(other, here, tests, links, open_ones, {*seen, name}, domain)
        whole = whole and all_of_it
        terms = [t for t in child.tests if t[0] in domain.terms_of(child.cls)]
        node.tests += [(f"{column.word}.{word}", *test) for word, *test in child.tests if (word, *test) not in terms]
        if terms or child.hanging:
            node.hanging.append((Step(node.cls, column.word, child.cls, False), Node(child.cls, terms, child.hanging)))
    return node, whole


def read(select, here, sheet):
    """({alias: tests}, {alias: [(link, alias it leads to)]}, aliases with a test that cannot be said in words)"""
    tests, links, open_ones, by_rule = {}, {}, set(), []
    parts = [(p, None) for p in both(select.args["where"].this)] if select.args.get("where") else []
    for join in select.args.get("joins") or []:
        outer = join.this.alias_or_name if join.side in ("LEFT", "RIGHT", "FULL") else None
        parts += [(p, outer) for p in both(join.args["on"])] if join.args.get("on") else []
    by_part = {}
    for p, outer in parts:
        names = {c.table for c in p.find_all(exp.Column)}
        if isinstance(p, exp.EQ) and isinstance(p.left, exp.Column) and isinstance(p.right, exp.Column) and len(names) == 2:
            for a, b in ((p.left, p.right), (p.right, p.left)):
                column = here[a.table].columns.get(a.name) if a.table in here else None
                if column and column.kind == LINK and b.table in here and here[b.table].columns[b.name].kind == ID:
                    if column.word in sheet.domain.relations:
                        open_ones |= {a.table}  # found by a rule, and not a link that a record has
                        by_rule.append((a.table, b.table))
                    elif outer != b.table:
                        links.setdefault(a.table, []).append((column, b.table))
                    break
            else:
                open_ones |= names
            continue
        if len(names) != 1:
            open_ones |= names or set(here)
            continue
        (name,) = names
        if name not in here:
            open_ones |= set(here)  # a test on something worked out can leave any of them out
        else:
            by_part.setdefault(name, []).append(p)
    for name, some in by_part.items():
        try:
            tests[name] = said(some, here[name], sheet.domain)
        except NotRead:
            open_ones.add(name)
    # A test on one payment also says which bills it is about, and that has no form in words of a bill.
    open_ones |= {to for start, to in by_rule if tests.get(start) or links.get(start)}
    return tests, links, open_ones


def both(node):
    """The parts of an "and"."""
    node = node.unnest()
    return [*both(node.left), *both(node.right)] if isinstance(node, exp.And) else [node]


def said(parts, thing, domain):
    """Tests on one thing: [(word, test, value)]."""
    out, years = [], {}
    for p in parts:
        if isinstance(p, exp.EQ) and isinstance(p.left, exp.Extract) and (n := number(p.right)) is not None:
            years.setdefault(column_of(p.left.expression, thing).word, {})[p.left.name.lower()] = int(n)
            continue
        out.append(one(p, thing))
    for word, asked in years.items():
        if not {"year"} <= asked.keys() <= {"year", "month"}:
            raise NotRead
        first, last = date(asked["year"], asked.get("month", 1), 1), asked.get("month", 12)
        out.append((word, "within", [first, date(asked["year"], last, monthrange(asked["year"], last)[1])]))
    return ranges(out, thing, domain)


def ranges(tests, thing, domain):
    """A first and a last day are one time, and so are the two ends of a period. The checks on what is missing look at that."""
    kinds, out, ends = {c.word: c.sql for c in thing.columns.values()}, [], {}
    for word, test, value in tests:
        if kinds.get(word) != "date" or test not in (*ON_DAYS, "within"):
            out.append((word, test, value))
            continue
        first = {"above": value + DAY, "at least": value}.get(test) if test != "within" else value[0]
        last = {"below": value - DAY, "at most": value}.get(test) if test != "within" else value[1]
        a, b = ends.get(word.partition(".")[0], (date.min, date.max))
        ends[word.partition(".")[0]] = max(a, first or a), min(b, last or b)
    return [*out, *((w, "within", list(span)) for w, span in ends.items())]


def one(p, thing):
    if isinstance(p, exp.Or):  # this one or that one, of the same word
        parts = [one(x.unnest(), thing) for x in p.flatten()]
        if len({(w, t) for w, t, _ in parts}) > 1 or parts[0][1] != "is":
            raise NotRead
        return parts[0][0], "is", [v for *_, some in parts for v in some]
    if (digits := last_digits(p)) and column_of(digits[0], thing):
        return column_of(digits[0], thing).word, "is", [digits[1]]
    if isinstance(p, exp.Column):
        return term(column_of(p, thing), "yes")
    if isinstance(p, exp.Not):
        inner = p.this.unnest()
        if isinstance(inner, exp.Column):
            return term(column_of(inner, thing), "no")
        word, test, value = one(inner, thing)
        turned = {"is": "is not", "is empty": "is not empty"}.get(test)
        if not turned:
            raise NotRead
        return word, turned, value
    if isinstance(p, exp.Is):
        c = column_of(p.this, thing)
        if isinstance(p.expression, exp.Boolean):
            return term(c, "yes" if p.expression.this else "no")
        if c.kind == TERM:
            raise NotRead
        return c.word, "is empty", None
    if isinstance(p, exp.Between):
        c = column_of(p.this, thing)
        low, high = for_column(c, p.args["low"]), for_column(c, p.args["high"])
        if not isinstance(low, date) or not isinstance(high, date):
            raise NotRead
        return c.word, "within", [low, high]
    if isinstance(p, exp.In) and p.expressions:
        c, values = column_of(p.this, thing), [literal(e) for e in p.expressions]
        if c.sql != "text" or not all(isinstance(v, str) for v in values):
            raise NotRead
        return c.word, "is", values
    if isinstance(p, exp.EQ | exp.NEQ):
        left, right = (p.right, p.left) if isinstance(p.left, exp.Literal) else (p.left, p.right)
        if isinstance(left, exp.DateTrunc | exp.TimestampTrunc) and isinstance(p, exp.EQ):
            return within(left, right, thing)
        c = column_of(left, thing)
        if isinstance(right, exp.Boolean):
            return term(c, "yes" if right.this == isinstance(p, exp.EQ) else "no")
        value = for_column(c, right)
        if isinstance(value, date) and isinstance(p, exp.EQ):
            return c.word, "within", [value, value]
        if c.sql != "text" or not isinstance(value, str):
            raise NotRead
        return c.word, "is" if isinstance(p, exp.EQ) else "is not", [value]
    if type(p) in TESTS:
        kind, left, right = type(p), p.left, p.right
        if isinstance(left, exp.Literal | exp.Cast) and not isinstance(right, exp.Literal | exp.Cast):
            kind, left, right = TURNED[kind], right, left
        c = column_of(left, thing)
        value = for_column(c, right)
        if isinstance(value, str):
            raise NotRead
        return c.word, TESTS[kind], value
    raise NotRead


def last_digits(p):
    """right(account_number, 4) = '1882', or account_number like '%1882'"""
    if isinstance(p, exp.EQ) and isinstance(p.left, exp.Right) and isinstance(p.right, exp.Literal) and p.right.is_string:
        return p.left.this, p.right.this
    if isinstance(p, exp.Like | exp.ILike) and isinstance(p.expression, exp.Literal):
        text = p.expression.this
        if text[:1] == "%" and text[1:].isdigit():
            return p.this, text[1:]
    return None


def within(left, right, thing):
    first, part = for_column(column_of(left.this, thing), right), left.text("unit").lower()
    if not isinstance(first, date) or part not in ("month", "year"):
        raise NotRead
    last = date(first.year, 12, 31) if part == "year" else date(first.year, first.month, monthrange(first.year, first.month)[1])
    return column_of(left.this, thing).word, "within", [first, last]


def term(column, value):
    if column.sql != "boolean":
        raise NotRead
    return column.word, "is", [value]


def column_of(node, thing):
    while isinstance(node, exp.Cast | exp.Paren | exp.TsOrDsToDate):
        node = node.this
    column = thing.columns.get(node.name) if isinstance(node, exp.Column) else None
    if not column or column.kind not in (WORD, TERM, LINK) or column.kind == UNIT:
        raise NotRead
    return column


def literal(node):
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Cast):
        value = literal(node.this)
        if node.is_type("date", "timestamp", "timestamptz") and isinstance(value, str):
            return a_day(value)
        return value
    if isinstance(node, exp.Literal):
        return node.this if node.is_string else number(node)
    if isinstance(node, exp.Neg) and (n := number(node.this)) is not None:
        return -n
    raise NotRead


def for_column(column, node):
    """A day may stand there as a text, the database knows what is meant."""
    value = literal(node)
    return a_day(value) if column.sql == "date" and isinstance(value, str) else value


def a_day(text):
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        raise NotRead from None


def number(node):
    try:
        return Decimal(node.this) if isinstance(node, exp.Literal) and not node.is_string else None
    except InvalidOperation:
        return None
