"""How an answer is written for a person: the rows with what was found, and the sentences around them."""

from decimal import Decimal

from semlayer.context import table as made
from semlayer.context.combine import Unknown, bucket_name, spaced, written
from semlayer.context.gather import unit_of
from semlayer.context.table import thing
from semlayer.context.wording import describe, plural, title, writer
from semlayer.values import show

NAMED = 8  # with more records than this behind a number, a row only says how many


def said(head, lines=(), tail=""):
    """The answer in words. "short" is without the lines, for a page that shows the records in a table."""
    return {"text": "\n".join(filter(None, [head, *lines, tail])), "short": "\n".join(filter(None, [head, tail]))}


# ---------- a list of records ----------


def row(world, cls, record, words, found=None):
    shown, raw, either_way = {}, {}, {}
    linked = found.linked.get(id(record), []) if found else []
    looked_for = dict.fromkeys(found.linked_classes) if found and id(record) in found.linked else []
    for w in words:
        value, unit, write = world.value(cls, record, w), unit_of(world, cls, record, w), writer(world.domain, cls, w)
        raw[w], raw[f"{w}#unit"] = value, unit
        if value is None:
            shown[w] = "unknown"
        elif isinstance(value, tuple):
            shown[w] = f"{show(value[0])} to {show(value[1])}"
        else:
            shown[w] = write(value, unit)
        if ways := world.differs(cls, record, w):
            either_way[w] = [{"value": str(v), "shown": write(v, unit), "from": place} for v, place in ways]
            shown[w] = " or ".join(dict.fromkeys(e["shown"] for e in either_way[w]))
    return {
        "name": describe(world, cls, record),
        "shown": shown,
        "raw": raw,
        "either": either_way,
        "from": record["#from"],
        "linked": linked,
        "without": [plural(c, 1) for c in looked_for if c not in {x["class"] for x in linked}],
    }


def in_words(r):
    """One record, and what the rule linked to it. If that is nothing it says so, or nobody knows that it was looked for."""
    yield f"{r['name']}: {', '.join(f'{title(w)} {v}' for w, v in r['shown'].items())}"
    for x in r["linked"]:
        yield f"  {plural(x['class'], 1)}: {x['says']} ({x['because']})"
    for name in r["without"]:
        yield f"  no {name} found"


# ---------- a table ----------


def columns(table):
    """{(entry of rows, word): the name above the column}. With two things in a row it also says which one is meant, and with
    two words of the same name whose name it is."""
    out, several = {}, sum(not r.words for r in table.rows) > 1
    for k, r in enumerate(table.rows):
        for word in r.show if not r.words else [None]:
            *path, last = word.split(".") if word else [thing(r)]
            name, near = spaced(last), spaced(path[-1]) if path else thing(r) if several and word else ""
            out[k, word] = name if name.startswith(near) else f"{near} {name}"
    for k, r in enumerate(table.rows):
        if r.words and [*out.values()].count(out[k, None]) > 1:
            cls, word = next(iter(r.words.items()))
            whose = spaced(word.replace(".", " ")) if "." in word else f"{plural(cls, 1)} {spaced(word)}"
            out[k, None] = whose if r.by == "value" else f"{r.by} of {spaced(word.replace('.', ' '))}"
    return out


def titles(table):
    """{name of a number or a formula: the name above its column}. The average price is not called price if the row has one."""
    taken, out = {*columns(table).values()}, {}
    for n in table.numbers:
        out[n.name] = spaced(n.name) if spaced(n.name) not in taken else f"{n.give} {spaced(n.name)}"
    for name, *_ in table.formulas:
        out[name] = spaced(name) if spaced(name) not in taken else f"{spaced(name)} worked out"
    return out


def table_rows(made_by, found):
    """Every row of a table, in the same form as a record of a list."""
    world, table, names, called_so, out = made_by.world, made_by.table, columns(made_by.table), titles(made_by.table), []
    for line in found.lines:
        one = {"name": "", "shown": {}, "raw": {}, "either": {}, "from": [], "linked": [], "without": [], "behind": {}}
        called = []
        for k, r in enumerate(table.rows):
            if r.words:
                value, name = made_by.values[k, line.key[k]], names[k, None]
                text = value_text(made_by, r, line.key[k], value)
                one["shown"][name], one["raw"][name] = text, value
                one["raw"] |= {f"{name}#by": r.by}
                called.append(text)
                continue
            record = made_by.things[k][line.key[k]]
            words = row(world, r.cls, record, r.show)
            called.append(words["name"])
            one["from"] += words["from"]
            for word in r.show:
                empty = words["raw"][word] is None and made_by.reader.is_empty(r.cls, record, word)
                one["shown"][names[k, word]] = "none" if empty else words["shown"][word]
                one["raw"] |= {names[k, word]: words["raw"][word], f"{names[k, word]}#unit": words["raw"][f"{word}#unit"]}
                one["either"] |= {names[k, word]: words["either"][word]} if word in words["either"] else {}
        for name, cell in line.cells.items():
            name, unknown = called_so[name], isinstance(cell, Unknown)
            one["shown"][name] = written(cell)
            one["raw"] |= {
                name: "unknown" if unknown else cell and cell.of,
                f"{name}#unit": None if unknown else cell and cell.unit,
            }
        for n in table.numbers:
            records, because = line.behind.get(n.name, []), called_so[n.name]
            one["behind"][because] = [place for r in records for place in r["#from"]]
            some = [records] if len(records) > NAMED else [[r] for r in records]
            one["linked"] += [behind(world, n.of.cls, those, because) for those in some]
        # No loans, and no last loan either: a row that only says that there is nothing. A loan of 0 days is something, and
        # so is a fee of which nothing was paid. What there was up to then is nothing new.
        own = [n.name for n in table.numbers if n.name in table.trees]
        worked = [line.cells[name] for name in news(table)]
        something = any(line.behind.get(name) for name in own) or any(isinstance(c, Unknown) or c and c.of for c in worked)
        one["nothing"] = bool(own) and not something
        out.append(one | {"name": ", ".join(called)})
    return out


def news(table):
    """The formulas that say something about their own row. A running total only says what there was before, if nothing new
    came, and so does what is worked out from it."""
    old = set()
    for name, tree, how in table.formulas:
        if how == made.SO_FAR or old & {*made.words_in(tree)}:
            old.add(name)
    return [name for name, *_ in table.formulas if name not in old]


def behind(world, cls, records, because):
    """What a number was worked out from, with the place of every record."""
    says = describe(world, cls, records[0]) if len(records) == 1 else f"{len(records)} {plural(cls, 2)}"
    return {"class": cls, "says": says, "because": because, "from": [p for r in records for p in r["#from"]]}


def value_text(made_by, row, part, value):
    if value is None:
        return "not filled in" if part == ("nothing",) else "not known"
    if row.by != "value":
        return bucket_name(value, row.by)
    cls, word = next(iter(row.words.items()))
    return "yes" if value is True else "no" if value is False else writer(made_by.domain, cls, word)(value, part[1])


def table_text(domain, table, found, rows):
    """The sentence above a table, and the one number if there is one."""
    if not table.rows:
        cells = found.lines[0].cells
        first = [name for name, *_ in table.formulas] or list(cells)
        rest = [name for name in cells if name not in first]
        tail = f"Worked out from {', '.join(f'{spaced(n)} {written(cells[n])}' for n in rest)}." if rest else ""
        only = next(iter(cells.values())) if len(cells) == 1 else None
        head = f"{', '.join(f'{spaced(n)}: {written(cells[n])}' for n in first)}."
        return said(f"{head[:1].upper()}{head[1:]}", (), tail) | ({"total": number(only)} if number(only) else {})
    what, lines = " and ".join(thing(r) for r in table.rows), first_lines(rows)
    if table.overall:
        head = overall_text(table, found, what)
        return said(head, lines) | ({"total": number(found.overall)} if number(found.overall) else {})
    if not rows:
        return said(f"None. There is no {what} for which this holds.")
    return said(f"{len(rows)} {'row' if len(rows) == 1 else 'rows'}, one for each {what}.", lines)


def first_lines(rows):
    lines = [f"{r['name']}: {', '.join(f'{k} {v}' for k, v in r['shown'].items())}" for r in rows[:5]]
    return lines + ([f"and {len(rows) - 5} more"] if len(rows) > 5 else [])


def without(out, columns):
    """The same answer, without these columns and what was said about them."""
    kept = lambda some: {k: v for k, v in some.items() if k.partition("#")[0] not in columns}  # noqa: E731
    rows = [r | {part: kept(r[part]) for part in ("shown", "raw", "either", "behind")} for r in out["rows"]]
    notes = [n for n in out["notes"] if not n.startswith(tuple(f"{c} is " for c in columns))]
    return out | {"rows": rows, "notes": notes} | said(out["short"], first_lines(rows))


def overall_text(table, found, what):
    give, of = table.overall
    what = titles(table)[of] if isinstance(of, str) else ""
    one = table.rows[of] if give == "count" and of is not None else table.rows[0] if len(table.rows) == 1 else None
    value, n = written(found.overall), int(found.overall.of) if give == "count" else found.passing
    n = n if n is not None else found.over if found.over is not None else len(found.lines)
    things = thing(one, n) if one and not one.words else "row" if n == 1 else "rows"
    return {
        "count": f"{n} {things}.",
        "share": f"{value}, that is {n} of {found.everyone} {things}.",
        "total": f"{value} {what} in total, over {n} {things}.",
    }.get(give, f"The {give} {what} is {value}, over {n} {things}.")


def number(cell):
    """A plain number for whoever goes on working with it."""
    return str(cell.of) if cell is not None and not isinstance(cell, Unknown) and isinstance(cell.of, Decimal) else None


def table_notes(domain, made_by, found):
    """What every number stands for, and what is good to know next to it."""
    table, world, called = made_by.table, made_by.world, titles(made_by.table)
    out = [f"{called[n.name]} is {made.what_number(domain, table, n)}" for n in table.numbers]
    out += [f"{called[name]} is {spaced(made.formula_text(tree, how))}" for name, tree, how in table.formulas]
    for k, records in found.alone.items():
        if records:
            others = " or ".join(thing(r) for n, r in enumerate(table.rows) if n != k)
            names = "; ".join(describe(world, table.rows[k].cls, r) for r in records[:5])
            more = f" and {len(records) - 5} more" if len(records) > 5 else ""
            out.append(f"{len(records)} {plural(table.rows[k].cls, len(records))} without {others}: {names}{more}")
    return [*out, *found.notes]
