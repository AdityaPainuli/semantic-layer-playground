"""What code can see in a query without knowing the answer.

A query can be fine for a database and still wrong: it compares with a value that does not exist, it adds the same row up
twice, it ties two things together by numbers that only look alike, or it counts what was called off. Each check says what it
found in words for the one who wrote the query. Names are not sent back: code looks up how they are written and puts that in."""

import re
from decimal import Decimal

from sqlglot import exp

from semlayer.context.gather import NotFound, WhichOne, readable
from semlayer.context.wording import names_of
from semlayer.query.guard import origin, scopes
from semlayer.query.rows import Failed
from semlayer.query.words import ID, LINK, TERM, WORD
from semlayer.values import norm

NAMES = ("string", "person_name", "masked_ref")
DIGITS = re.compile(r"(?<![\w-])\d{3,}(?![\w-])")  # a number on its own, not a part of a longer one such as AB-2612-9118


# ---------- names and closed lists ----------


def names(asked, shelf, notes):
    """Puts every name in as the sources write it. Returns what is wrong with the others.

    "Tate" stands for the only company that has it in its name. With two of them the person has to say which one, and that
    is raised from here."""
    wrong, sheet = [], shelf.sheet
    for scope in scopes(asked.tree):
        for node in list(scope.find_all(exp.EQ, exp.NEQ, exp.In)):
            column, others = compared(node)
            at = origin(column, scope) if column is not None else None
            if not at or not others:
                continue
            about = sheet.things[at[0]].columns[at[1]]
            if about.kind != WORD or about.sql != "text":
                continue
            cls = sheet.things[at[0]].cls
            written = []
            for v in others:
                try:
                    written += [v] if about.values and v in about.values else spelled(shelf, *at, cls, about, v, notes)
                except NotFound as error:
                    there = where_it_is(shelf, v) if not about.values else []
                    wrong.append(f"{error}{f' It is in {there[0]}.' if there else ''}")
            if wrong:
                continue
            put(node, column, written)
    return list(dict.fromkeys(wrong))


def where_it_is(shelf, name):
    """The columns that things are called by and that have this name. For a query that looked in the wrong one."""
    out = []
    for table, thing in shelf.sheet.things.items():
        called = names_of(shelf.domain, thing.cls)
        for c in thing.columns.values():
            kind = shelf.domain.type_of(thing.cls, c.word) if c.kind == WORD and c.word in called else None
            if kind in ("string", "person_name") or kind == "masked_ref" and DIGITS.fullmatch(name.strip("%. ")):
                try:
                    readable(shelf.world, thing.cls, c.word, "is", name.strip("%. "), shelf.rule_of, [])
                    out.append(f"{table}.{c.name}")
                except NotFound:
                    continue
                except WhichOne:
                    out.append(f"{table}.{c.name}")
    return out


def said_to_be_missing(question, text, shelf):
    """The model cannot see names, so it cannot know that one is missing. Names it says that about are looked up."""
    out = []
    for name in dict.fromkeys(re.findall(r"['\"“‘]([^'\"“”‘’]{3,})['\"”’]", text)):
        if not name.isdigit() and norm(name) in norm(question) and (there := where_it_is(shelf, name)):
            out.append(f"{name} is there, in {there[0]}. You cannot see names, code looks them up. Write the query.")
    for number in dict.fromkeys(n for n in DIGITS.findall(text) if n in DIGITS.findall(question)):
        if there := where_it_is(shelf, number):
            out.append(
                f"{number} is there, in {there[0]}. If the question means that, write the query. If it gives the number to "
                "something else, which has no column here, it is missing: say so."
            )
    return out


def compared(node):
    """(the column, the texts it is compared with). (None, []) if that is not what this is."""
    left, others = node.this, node.expressions if isinstance(node, exp.In) else [node.expression]
    if isinstance(left, exp.Literal) and len(others) == 1:
        left, others = others[0], [left]
    while isinstance(left, exp.Lower | exp.Upper | exp.Trim | exp.Cast):
        left = left.this
    others = [o.this if isinstance(o, exp.Lower | exp.Upper | exp.Cast) else o for o in others]
    if not isinstance(left, exp.Column) or not all(isinstance(o, exp.Literal) and o.is_string for o in others):
        return None, []
    return left, [o.this for o in others]


def spelled(shelf, table, column, cls, about, value, notes):
    """The ways this name is written in the table."""
    if about.values:
        same = [v for v in about.values if norm(v) == norm(value)]
        if not same:
            raise NotFound(f"{table}.{column} is never '{value}'. It is one of: {', '.join(map(repr, about.values))}.")
        return same
    world, kind = shelf.world, shelf.domain.type_of(cls, about.word)
    if kind not in NAMES:
        return [value]
    said = []
    exact = set(readable(world, cls, about.word, "is", value, shelf.rule_of, said)[1])
    notes += [n for n in said if n not in notes]
    end, last = shelf.domain.end_of(cls, about.word)
    here = [v for v in shelf.values(table, column) if shelf.domain.compared(end, last, v) in exact]
    return here or [value]


def put(node, column, written):
    """column = 'name' as column in ('Name Ltd', 'NAME LIMITED'), when it is written in two ways."""
    texts = [exp.Literal.string(v) for v in dict.fromkeys(written)]
    if len(texts) == 1 and not isinstance(node, exp.In):
        node.set("this", column.copy())
        node.set("expression", texts[0])
        return
    found = exp.In(this=column.copy(), expressions=texts)
    if isinstance(node, exp.In):
        node.set("this", column.copy())
        node.set("expressions", texts)
    else:
        node.replace(exp.Not(this=found) if isinstance(node, exp.NEQ) else found)


# ---------- links ----------


def ties(asked, sheet):
    """Things are tied together by a link of the ontology, or because both have a link to the same thing. The ids are only
    numbers, so a database does not mind when a claim is compared with an amount."""
    out = []
    for scope in scopes(asked.tree):
        for eq in scope.find_all(exp.EQ):
            if isinstance(eq.left, exp.Column) and isinstance(eq.right, exp.Column):
                out += tie(sheet, origin(eq.left, scope), origin(eq.right, scope))
        for within in scope.find_all(exp.In):
            inner = within.args.get("query")
            inner = inner.this if isinstance(inner, exp.Subquery) else inner
            if inner is not None and isinstance(within.this, exp.Column) and len(getattr(inner, "selects", [])) == 1:
                first = inner.selects[0].unalias()
                there = next((s for s in scopes(asked.tree) if s.expression is inner), None)
                if there and isinstance(first, exp.Column):
                    out += tie(sheet, origin(within.this, scope), origin(first, there))
    return list(dict.fromkeys(out))


def tie(sheet, a, b):
    """What a pair of columns stands for has to be the same kind of thing."""
    if not a or not b or a == b:
        return []
    about = [sheet.things[table].columns[column] for table, column in (a, b)]
    if not {c.kind for c in about} & {ID, LINK}:
        return []
    ends = [
        sheet.things[table].cls if c.kind == ID else c.to if c.kind == LINK else None
        for (table, _), c in zip((a, b), about, strict=True)
    ]
    if ends[0] == ends[1]:
        return []
    says = [
        f"{table}.{column}" + (f" is the id of one {sheet.table[end]}" if end else " is no id")
        for (table, column), end in zip((a, b), ends, strict=True)
    ]
    return [f"{' and '.join(says)}, so they cannot be compared. Follow the links that are written with an arrow."]


def looser(asked, sheet):
    """A payment and an account with the same member and the same company need not belong together. If a rule that somebody
    signed leads from one to the other, that is the way to go."""
    out = []
    for scope in scopes(asked.tree):
        for eq in scope.find_all(exp.EQ):
            if not isinstance(eq.left, exp.Column) or not isinstance(eq.right, exp.Column):
                continue
            ends = [origin(c, scope) for c in (eq.left, eq.right)]
            if not all(ends) or ends[0][0] == ends[1][0] or {kind(sheet, e) for e in ends} != {LINK}:
                continue
            for a, b in (ends, ends[::-1]):
                if way := signed_way(sheet, a[0], b[0]):
                    out.append(
                        f"{a[0]} and {b[0]} are only tied by having the same {a[1].removesuffix('_id')}. That does not mean that they "
                        f"belong together. A signed rule says which do: {' -> '.join(way)}. Go that way, unless the question means all of them."
                    )
                    break
    return out[:1]


def kind(sheet, at):
    return sheet.things[at[0]].columns[at[1]].kind


def signed_way(sheet, start, end):
    """The links from one thing to another, if one of them is a rule of the ontology. At most three."""
    ways = [([], start)]
    for _ in range(3):
        ways = [
            ([*way, f"{at}.{c.name}"], sheet.table[c.to])
            for way, at in ways
            for c in sheet.things[at].columns.values()
            if c.kind == LINK and c.to in sheet.table
        ]
        for way, at in ways:
            links = [sheet.things[t].columns[n].word for t, _, n in (w.partition(".") for w in way)]
            if at == end and any(w in sheet.domain.relations for w in links):
                return way
    return None


def ids_alone(asked, sheet):
    """Nobody outside knows the id of a thing, so a number from the question is never one."""
    out = []
    for scope in scopes(asked.tree):
        for node in scope.find_all(exp.EQ, exp.NEQ, exp.In, exp.Like, exp.ILike):
            sides = [node.this, *(node.expressions if isinstance(node, exp.In) else [node.expression])]
            if not any(isinstance(side, exp.Literal) for side in sides):
                continue
            for c in sides[0].find_all(exp.Column) if not isinstance(sides[0], exp.Literal) else sides[1].find_all(exp.Column):
                at = origin(c, scope)
                if at and kind(sheet, at) in (ID, LINK):
                    out.append(
                        f"{'.'.join(at)} only ties tables together. A number in the question is never an id, it is part of a name or a "
                        "number that the thing goes by."
                    )
    return list(dict.fromkeys(out))


def turned_round(asked, sheet):
    """A yes or no is shown under its own name. "missing" shown as "is there" says the opposite of what is true."""
    out, root = [], scopes(asked.tree)[-1]
    for s in asked.tree.selects:
        node = s.unalias()
        at = origin(node, root) if isinstance(node, exp.Column) else None
        if not at or sheet.things[at[0]].columns[at[1]].sql != "boolean":
            continue
        own, given = set(at[1].lower().split("_")), set(s.alias_or_name.lower().split("_"))
        if not own <= given or {"not", "no", "never"} & (given - own):
            out.append(
                f"{'.'.join(at)} is a yes or no, and you show it as {s.alias_or_name}, which may say the opposite. Show it as "
                f"{at[1]}."
            )
    return out


# ---------- the same row more than once ----------


def added_twice(asked, shelf):
    """Runs the joins of every sum once more and counts how often each row comes up. Policies joined with their claims give a
    policy with two claims twice, and its premium too."""
    out, tree = [], asked.tree
    for select in tree.find_all(exp.Select):
        parts = [p for p in (select.args.get("from_"), *(select.args.get("joins") or [])) if p]
        if len(parts) < 2:
            continue
        sums = [
            a
            for a in select.find_all(exp.Sum, exp.Avg, exp.Count)
            if a.find_ancestor(exp.Select) is select and not a.find(exp.Distinct) and not a.find_ancestor(exp.Window)
        ]
        sums = [(a, {c.table for c in a.find_all(exp.Column) if c.table}) for a in sums]
        if not any(names for _, names in sums):
            continue
        often = how_often(tree, select, shelf)
        for a, names in sums:
            known = [n for n in names if n in often]
            if known and all(often[n][0] > often[n][1] for n in known):
                rows, different = often[known[0]]
                out.append(
                    f"{a.sql('postgres').replace(chr(34), '')} takes the same row of {known[0]} more than once: the joins give {rows} rows for "
                    f"{different} different ones. Add each list up on its own first, one row for each thing, and then join the sums."
                )
    return list(dict.fromkeys(out))


def how_often(tree, select, shelf):
    """{name in this query: (how many rows of it the joins give, how many different ones)}"""
    one, names = select.copy(), []
    for part in [one.args.get("from_"), *(one.args.get("joins") or [])]:
        source = part.this
        name = source.alias_or_name
        if isinstance(source, exp.Subquery):
            inner = source.this.copy()
        elif isinstance(source, exp.Table) and not isinstance(source.this, exp.Func):
            inner = exp.select("*").from_(exp.to_table(source.name, quoted=True))
        else:
            continue
        numbered = exp.select("t0.*", 'row_number() over () as "#n"').from_(inner.subquery("t0"))
        part.set("this", numbered.subquery(exp.to_identifier(name, quoted=True)))
        names.append(name)
    for gone in ("group", "having", "order", "limit", "offset", "distinct", "windows", "qualify"):
        one.set(gone, None)
    column = lambda name: f'"{name}"."#n"'  # noqa: E731
    one.set("expressions", [])
    one = one.select(*(f"count({d}{column(n)})" for n in names for d in ("", "distinct ")), dialect="postgres")
    if (made := tree.args.get("with_")) and select is not tree:
        one.set("with_", made.copy())
    try:
        ((*found,),) = shelf.fetch(one.sql("postgres", comments=False))[1]
    except Failed:  # it leans on the query around it. Then nobody looked, and nothing is said
        return {}
    return {n: (found[2 * i], found[2 * i + 1]) for i, n in enumerate(names)}


# ---------- what does not count ----------


def in_or_out(states):
    """What was called off hardly ever counts. What is only planned may, so that is left to the question."""
    listed = lambda kind: ", ".join(f"'{v}'" for v, k in states.items() if (k == "called off") is kind)  # noqa: E731
    out = (
        [f"Called off: {listed(True)}. Leave these out, unless the question is about them or about everything."]
        if listed(True)
        else []
    )
    if listed(False):
        out.append(
            f"Not yet: {listed(False)}. Your query takes these in too. Decide if the question means them, and say it in why."
        )
    return " ".join(out)


def called_off(asked, shelf):
    """Records that nothing came of are still records: a cancelled order, a trip that is only planned. If there are such ones
    and the query never looks at the word that says so, whoever wrote it has to decide."""
    out, domain, sheet = [], shelf.domain, shelf.sheet
    for table, used in asked.uses.items():
        thing = sheet.things[table]
        terms = {c.word for c in thing.columns.values() if c.kind == TERM and c.name in used}
        looked_at = {c.word for c in thing.columns.values() if c.name in used}
        for c in thing.columns.values():
            states = domain.did_not_happen(thing.cls, c.word) if c.kind == WORD else {}
            if (
                not states
                or c.word in looked_at
                or any(t["path"] == c.word for w in terms for t in domain.terms_of(thing.cls)[w]["tests"])
            ):
                continue
            shelf.fill({table: {*used, c.name}})
            there = {v: states[v] for v in states if v in shelf.values(table, c.name)}
            if there:
                out.append(f"{table}.{c.name} can say that nothing came of it. {in_or_out(there)}")
        for word, other in domain.taken_off(thing.cls).items():
            amounts = [
                c.name
                for c in thing.columns.values()
                if c.word in domain.words(thing.cls, 0) and c.sql == "numeric" and c.name in used
            ]
            column = next((c.name for c in thing.columns.values() if c.kind == WORD and c.word == word), None)
            if amounts and column and word not in looked_at:
                shelf.fill({table: {*used, column}})
                if there := [v for v in other if v in shelf.values(table, column)]:
                    out.append(
                        f"With {table}.{column} {' or '.join(map(repr, there))} the {amounts[0]} goes the other way. Your query does not look at it."
                    )
    return out


def called_off_with(asked, shelf):
    """A line of a rental that was cancelled was never out either, but only the rental says so. For things that are a part of
    another one: the other one is in what identifies them."""
    out, domain, sheet = [], shelf.domain, shelf.sheet
    for table in asked.uses:
        cls = sheet.things[table].cls
        for link, to in domain.refs(cls).items():
            whole = sheet.table.get(to)
            if link not in domain.key_words(cls) or not whole or whole in asked.uses:
                continue
            for c in sheet.things[whole].columns.values():
                states = domain.did_not_happen(to, c.word) if c.kind == WORD else {}
                if not states:
                    continue
                shelf.fill({whole: {c.name}})
                if there := {v: states[v] for v in states if v in shelf.values(whole, c.name)}:
                    out.append(
                        f"Every {table} is a part of a {whole}, and {whole}.{c.name} can say that nothing came of it. "
                        f"Your query does not look at the {whole}. {in_or_out(there)}"
                    )
    return out


def still_to_come(asked, shelf):
    """Who has left since January is not somebody whose last day is next month. For a test on the first or the last day of a
    thing that has a beginning in the past and no end."""
    out, domain, sheet = [], shelf.domain, shelf.sheet
    for scope in scopes(asked.tree):
        low, high = {}, set()
        for node in scope.find_all(exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between, exp.EQ, exp.Extract):
            left = node.expression if isinstance(node, exp.Extract) else node.this
            at = origin(left, scope) if isinstance(left, exp.Column) else None
            if not at:
                continue
            if isinstance(node, exp.GT | exp.GTE) and not node.expression.find(exp.Column):
                low[at] = node.expression.sql("postgres")
            elif not isinstance(node, exp.GT | exp.GTE):
                high.add(at)
        for (table, column), since in low.items():
            cls, c = sheet.things[table].cls, sheet.things[table].columns[column]
            if (table, column) in high or c.word not in (domain.runs(cls) or {}).values() or str(shelf.today) in since:
                continue
            days = [shelf.world.value(cls, r, c.word) for r in shelf.records[table].values()]
            if n := sum(d is not None and d > shelf.today for d in days):
                out.append(
                    f"{n} of {table} have a {column} after {shelf.today}. Your query takes them in. If the question is about what has happened, leave them out."
                )
    return out


def not_begun(asked, shelf):
    """Things that hold from one day on, such as somebody who starts next month. Everybody thinks of those who left, and the
    ontology says when a thing is over. Hardly anybody thinks of those who are not here yet."""
    out, domain, sheet = [], shelf.domain, shelf.sheet
    for table, used in asked.uses.items():
        thing, runs = sheet.things[table], domain.runs(sheet.things[table].cls)
        first = next((c for c in thing.columns.values() if runs and c.word == runs["from"]), None)
        if not first or first.name in used:
            continue
        shelf.fill({table: {*used, first.name}})
        days = [shelf.world.value(thing.cls, r, first.word) for r in shelf.records[table].values()]
        if n := sum(d is not None and d > shelf.today for d in days):
            out.append(
                f"{n} of {table} only begin after {shelf.today} ({table}.{first.name}). Your query takes them in as if they "
                "were there already. If the question is about how things are now, leave them out."
            )
    return out


# ---------- numbers from nowhere ----------

WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()
KNOWN = {
    *map(
        Decimal,
        "0 1 2 3 4 5 6 7 8 9 10 11 12 24 28 29 30 31 52 60 100 365 366 0.5 0.01 0.25 1000 3600 86400 365.25 30.44".split(),
    )
}


def made_up(question, asked, shelf):
    """A number that the query works with has to come from the question or from the calendar. A salary of 100000 that nobody
    wrote down makes a fine profit, and it is worth nothing."""
    said = {Decimal(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", f"{question} {shelf.sheet.text()}")}
    said |= {Decimal(n) for n, w in enumerate(WORDS) if w in norm(question).split()}
    said |= {n / 100 for n in said} | {1 + n / 100 for n in said} | {1 - n / 100 for n in said}
    out = []
    for node in asked.tree.find_all(exp.Mul, exp.Div, exp.Add, exp.Sub):
        for side in (node.left, node.right):
            side = side.unnest()
            if isinstance(side, exp.Literal) and not side.is_string and Decimal(side.this) not in KNOWN | said:
                out.append(
                    f"{side.this} is not in the question and not in the data. If the data does not have it, say what is missing and write no query."
                )
    return list(dict.fromkeys(out))


# ---------- the result ----------


def why_empty(asked, shelf):
    """Nothing fits. Leaves one test out at a time and counts what there would be, so it shows which one is to blame: a word
    the data does not use, or two tests that no single record can pass."""
    if not isinstance(asked.tree, exp.Select) or found(asked.tree, shelf) != 0:
        return []
    out, days = [], []
    for n, test in enumerate(own_tests(asked.tree)):
        less = asked.tree.copy()
        own_tests(less)[n].replace(exp.true())
        if more := found(less, shelf):
            out.append(f"{more} without {test.sql('postgres', comments=False).replace(chr(34), '')}")
            days += there_are(test, asked, shelf)
    if not out:
        return []
    return [
        f"Nothing fits. There would be this many rows: {'; '.join(out)}. {' '.join(dict.fromkeys(days))} Is every test what the "
        "question means, and on the right record? Two tests on one record both have to be true for that same one. If it is right "
        "as it is, keep it. Never leave out what the question says."
    ]


def found(tree, shelf):
    """How many rows the joins and the conditions leave, before anything is added up."""
    bare = tree.copy()
    for part in ("group", "having", "order", "limit", "offset", "distinct"):
        bare.set(part, None)
    bare.set("expressions", [exp.Literal.number(1)])
    try:
        return len(shelf.fetch(bare.sql("postgres", comments=False))[1])
    except Failed:
        return None


def there_are(test, asked, shelf):
    """From when to when the days of a column go, for a query that looked in the wrong year."""
    out, root = [], scopes(asked.tree)[-1]
    for c in test.find_all(exp.Column):
        at = origin(c, root)
        if at and shelf.sheet.things[at[0]].columns[at[1]].sql == "date" and (days := [d for d in shelf.values(*at) if d]):
            out.append(f"{'.'.join(at)} goes from {min(days)} to {max(days)}.")
    return out


def said_in(asked, question):
    """{column: text} for each test on a text that the question has."""
    out = {}
    for test in own_tests(asked.tree) if isinstance(asked.tree, exp.Select) else []:
        for text in test.find_all(exp.Literal):
            if text.is_string and norm(text.this.strip("%")) and norm(text.this.strip("%")) in norm(question):
                out |= {c.name: text.this.strip("%") for c in test.find_all(exp.Column)}
    return out


def dropped(before, asked):
    """What was tested as long as nothing fitted, and is not tested any more. That is the answer to another question."""
    tested = {c.name for test in asked.tree.find_all(exp.EQ, exp.In, exp.Like, exp.ILike) for c in test.find_all(exp.Column)}
    return [
        f'The question says "{text}", and your query does not test {column} any more. If nothing fits all of it, that is the answer.'
        for column, text in before.items()
        if column not in tested
    ]


def own_tests(tree):
    """The parts of the conditions of a query, without those that only tie two things together."""
    where = tree.args.get("where")
    whole = [where.this] if where else []
    whole += [j.args["on"] for j in tree.args.get("joins") or [] if j.args.get("on") and not j.side]
    parts = [p for w in whole for p in (w.flatten() if isinstance(w, exp.And) else [w])]
    return [
        p for p in parts if not (isinstance(p, exp.EQ) and isinstance(p.left, exp.Column) and isinstance(p.right, exp.Column))
    ]


def one_row_each(names, rows, row_is):
    """The columns that tell the rows apart have to do that."""
    at = [names.index(c) for c in row_is if c in names]
    if missing := [c for c in row_is if c not in names]:
        return [f"The result has no column {', '.join(missing)}, but row_is names it."]
    different = len({tuple(str(r[i]) for i in at) for r in rows})
    if len(rows) > 1 and at and different < len(rows):
        return [
            f"You say that {', '.join(row_is)} tells the rows apart, but there are {len(rows)} rows and only {different} different ones by that."
        ]
    if len(rows) > 1 and not at:
        return [f"You say that there is one row, and there are {len(rows)}."]
    return []


def asked_for(question, shows):
    """The columns that the question asks for, in its own words. What the model adds on its own is not one of them."""
    return [s for s in shows if norm(s["words"]) and norm(s["words"]) in norm(question)]


def shows_it_all(question, names, shows):
    return [
        f'"{s["words"]}" should be in the column {s["column"]}, and the result has no such column.'
        for s in asked_for(question, shows)
        if s["column"] not in names
    ]
