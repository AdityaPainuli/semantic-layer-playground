"""Writes the answer from the rows of a query, with the records behind every row. The model writes none of it."""

import re
from decimal import ROUND_HALF_UP, Decimal

from sqlglot import exp
from sqlglot.optimizer.scope import Scope

from semlayer.context.gather import unit_of
from semlayer.context.present import NAMED, first_lines, said
from semlayer.context.wording import describe, plural
from semlayer.query.guard import is_thing, scopes
from semlayer.query.rows import Failed
from semlayer.query.words import ID, WORD
from semlayer.values import show

SHOWN = 200  # more records than that behind a row are only counted
PERCENT = re.compile(r"percent|pct|share|_rate$")
IDS = "#ids"


def rows_of(written, shelf, found):
    """The rows for a person: ids stay out, every number has its unit, and "from" says where it comes from."""
    asked, sheet = written.asked, shelf.sheet
    root = scopes(asked.tree)[-1]
    about = {s.alias_or_name: stands_for(s.unalias(), root, sheet) for s in asked.tree.selects}
    seen = [n for n in written.names if about.get(n) != ID or len(written.names) == 1]
    units = {n: unit_for(shelf, about.get(n)) for n in seen}
    out = []
    for k, values in enumerate(written.rows):
        row = dict(zip(written.names, values, strict=True))
        one = {"name": "", "shown": {}, "raw": {}, "either": {}, "from": [], "linked": [], "without": []}
        for n in seen:
            unit = (
                row.get(f"{n}_unit") or units[n] or ("%" if PERCENT.search(n) and isinstance(row[n], Decimal | float) else None)
            )
            if n.endswith("_unit") and n.removesuffix("_unit") in row:
                continue
            name = n.replace("_", " ").strip()
            one["shown"][name] = text(row[n], unit)
            one["raw"] |= {name: row[n], f"{name}#unit": unit}
        texts = [v for n, v in one["shown"].items() if isinstance(one["raw"][n], str)]
        one["name"] = ", ".join(texts) or next(iter(one["shown"].values()), "")
        add_records(one, found[k] if found else {}, shelf)
        out.append(one)
    return out


def text(value, unit):
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        value = Decimal(str(value))
    if isinstance(value, Decimal):
        value = value if value == value.to_integral() or unit and unit != "%" else value.quantize(Decimal("0.01"), ROUND_HALF_UP)
        return (
            f"{show(value)}%"
            if unit == "%"
            else show(value, unit)
            if unit and unit.isupper() and len(unit) == 3
            else f"{show(value)}{f' {unit}' if unit else ''}"
        )
    if isinstance(value, str):
        return value.strip()
    return show(value.date() if hasattr(value, "date") and callable(value.date) else value)


def in_words(written, rows):
    """The sentence above the rows, and the one number if there is one."""
    if not rows:
        return said("None. Nothing here is like that.")
    if len(rows) == 1:
        (row,) = rows
        numbers = [v for w, v in row["raw"].items() if "#" not in w]
        head = f"{', '.join(f'{k}: {v}' for k, v in row['shown'].items())}."
        only = (
            numbers[0]
            if len(numbers) == 1 and isinstance(numbers[0], Decimal | int | float) and not isinstance(numbers[0], bool)
            else None
        )
        return said(f"{head[:1].upper()}{head[1:]}") | ({"total": str(only)} if only is not None else {})
    sums = together(written, rows)
    each = [f"{k} {text(v, rows[0]['raw'].get(f'{k}#unit'))}" for k, v in sums.items()]
    tail = f"Together: {', '.join(each)}." if each else ""
    return said(f"{len(rows)} rows.", first_lines(rows), tail) | {"sums": {k: str(v) for k, v in sums.items()}}


def together(written, rows):
    """Amounts of money for each of something can be added up, if every record is behind one row only and none was left out
    by the order. Then the person who asked for one number has it too."""
    tree = written.asked.tree
    if any(tree.args.get(k) for k in ("limit", "having", "distinct", "offset")) or not isinstance(tree, exp.Select):
        return {}
    out = {}
    for s in tree.selects:
        name, node = s.alias_or_name.replace("_", " ").strip(), s.unalias()
        while isinstance(node, exp.Round | exp.Coalesce | exp.Cast):
            node = node.this
        unit = rows[0]["raw"].get(f"{name}#unit")
        values = [r["raw"].get(name) for r in rows]
        single = isinstance(node, exp.Column) and len({repr(r["from"]) for r in rows}) == len(rows)  # a payment in every row
        if (
            (isinstance(node, exp.Sum) or single)
            and unit
            and len(unit) == 3
            and unit.isupper()
            and {r["raw"].get(f"{name}#unit") for r in rows} == {unit}
        ):
            out[name] = sum((v for v in values if v is not None), Decimal(0))
    return out


# ---------- units ----------


def stands_for(node, scope, sheet):
    """What a column of the result holds: ID, or (class, word) if it is an amount or a measure in the unit of that word. None
    if it has no unit. An amount divided by an amount has none, an amount divided by a count is still an amount."""
    node = node.unnest()
    if isinstance(node, exp.Column):
        source = scope.sources.get(node.table)
        if is_thing(source):
            thing = sheet.things[source.name]
            column = thing.columns[node.name]
            return (
                ID
                if column.kind in (ID, "link")
                else (thing.cls, column.word)
                if column.kind == WORD and column.sql == "numeric"
                else None
            )
        if isinstance(source, Scope):
            while source.set_operation_scopes:
                source = source.set_operation_scopes[0]
            inner = next((s for s in source.expression.selects if s.alias_or_name == node.name), None)
            return stands_for(inner.unalias(), source, sheet) if inner else None
        return None
    if isinstance(
        node,
        exp.Sum
        | exp.Avg
        | exp.Min
        | exp.Max
        | exp.Abs
        | exp.Round
        | exp.Cast
        | exp.Neg
        | exp.Window
        | exp.Filter
        | exp.Lag
        | exp.Lead
        | exp.Ceil
        | exp.Floor,
    ):
        return stands_for(node.this, scope, sheet)
    if isinstance(node, exp.Coalesce | exp.Greatest | exp.Least):
        return next((s for n in [node.this, *node.expressions] if n and (s := stands_for(n, scope, sheet))), None)
    if isinstance(node, exp.Case):
        options = [i.args["true"] for i in node.args["ifs"]] + ([node.args["default"]] if node.args.get("default") else [])
        return next((s for n in options if (s := stands_for(n, scope, sheet))), None)
    if isinstance(node, exp.Subquery):
        inner = next((s for s in scopes(scope.expression) if s.expression is node.this), None)
        return stands_for(node.this.selects[0].unalias(), inner, sheet) if inner and isinstance(node.this, exp.Select) else None
    if isinstance(node, exp.Add | exp.Sub):
        return stands_for(node.left, scope, sheet) or stands_for(node.right, scope, sheet)
    if isinstance(node, exp.Mul | exp.Div | exp.Nullif):
        sides = [
            stands_for(n, scope, sheet) for n in ((node.left, node.right) if not isinstance(node, exp.Nullif) else (node.this,))
        ]
        if isinstance(node, exp.Div):
            return sides[0] if not sides[1] else None
        return next((s for s in sides if s), None) if not all(sides) or len(sides) == 1 else None
    return None


def unit_for(shelf, about):
    """The one unit that all the values of a word have here."""
    if not isinstance(about, tuple):
        return None
    cls, word = about
    units = {unit_of(shelf.world, cls, r, word) for r in shelf.records.get(shelf.sheet.table[cls], {}).values()} - {None}
    return next(iter(units)) if len(units) == 1 else None


# ---------- the records behind a row ----------


def behind(asked, rows, shelf):
    """[{table: ids}] for each row of the result, or None. Runs the query once more with one column that collects the ids of
    every record it was made from. If anything else changes by that, nobody uses it."""
    tree = asked.tree.copy()
    try:
        for scope in scopes(tree):
            collect(scope)
        names, found = shelf.fetch(tree.sql("postgres", comments=False))
    except (NoWay, Failed):
        return None
    at = names.index(IDS)
    if [r[:at] + r[at + 1 :] for r in found] != rows:
        return None
    out = []
    for r in found:
        ids = {}
        for one in dict.fromkeys(filter(None, (r[at] or "").split(","))):
            table, _, number = one.partition(":")
            ids.setdefault(table, []).append(int(number))
        out.append(ids)
    return out


class NoWay(Exception):
    pass


def collect(scope):
    select = scope.expression
    if isinstance(select, exp.SetOperation):
        if select.args.get("distinct"):
            raise NoWay
        return
    if not isinstance(select, exp.Select) or scope.is_subquery and not scope.is_derived_table and not scope.is_cte:
        return
    if select.args.get("distinct"):
        if select.args["distinct"].args.get("on") or select.args.get("group"):
            raise NoWay
        select.set("distinct", None)
        plain = [s.unalias().copy() for s in select.selects if not isinstance(s.unalias(), exp.Literal)]
        select.set("group", exp.Group(expressions=plain))
    parts = []
    for name, source in scope.selected_sources.items():
        source = source[1]
        quoted = exp.column(IDS, name, quoted=True) if isinstance(source, Scope) else None
        if is_thing(source):
            parts.append(
                exp.DPipe(
                    this=exp.Literal.string(f"{source.name}:"), expression=exp.cast(exp.column("id", name, quoted=True), "text")
                )
            )
        elif quoted:
            parts.append(quoted)
    if not parts:
        parts = [exp.cast(exp.null(), "text")]
    ids = exp.ConcatWs(expressions=[exp.Literal.string(","), *parts])
    if select.args.get("group") or any(
        a.find_ancestor(exp.Select) is select and not a.find_ancestor(exp.Window) for a in select.find_all(exp.AggFunc)
    ):
        ids = exp.GroupConcat(this=ids, separator=exp.Literal.string(","))
    select.append("expressions", exp.alias_(ids, IDS, quoted=True))


def add_records(one, ids, shelf):
    for table, numbers in ids.items():
        records = [r for n in numbers if (r := shelf.records[table].get(n))]
        cls = shelf.sheet.things[table].cls
        places = [p for r in records[:SHOWN] for p in r["#from"]]
        one["from"] += places
        some = [records] if len(records) > NAMED else [[r] for r in records]
        for those in some:
            says = describe(shelf.world, cls, those[0]) if len(those) == 1 else f"{len(those)} {plural(cls, 2)}"
            one["linked"].append(
                {"class": cls, "says": says, "because": "behind this row", "from": [p for r in those[:SHOWN] for p in r["#from"]]}
            )
