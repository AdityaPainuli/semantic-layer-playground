"""Sums such as (price - cost) * quantity. The model writes them down, code takes them apart and works them out.

Nothing the model writes is ever run. A formula holds names, numbers, + - * / and brackets, and nothing else. A value
comes with its unit, so that euros and days are not added up by accident.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

A_DAY = r"(?:19|20)\d\d ?- ?(?:0[1-9]|1[0-2]) ?- ?(?:0[1-9]|[12]\d|3[01])(?!\d)"  # 2026-01-31, also with spaces in it
TOKEN = re.compile(rf"\s*(?:(?P<day>{A_DAY})|(?P<number>\d+(?:\.\d+)?)|(?P<name>[A-Za-z_]\w*(?:\.\w+)*)|(?P<sign>[-+*/()]))")
PART = r"\(*[A-Za-z0-9_][A-Za-z0-9_.]*\)*"
WRITTEN = rf"^{PART}( [-+*/] {PART}){{0,8}}$"  # for the form: names, or a sum of names. No sentence fits in here
DAYS = "days"
SIGNS = {*"+-*/"}
CURRENCY = re.compile(r"^[A-Z]{3}$")


class Wrong(ValueError):
    """This is no formula, or it makes no sense. The message says why."""


@dataclass(frozen=True)
class Value:
    """A number or a day. The unit is a currency, "days", what the source calls it, or None."""

    of: Decimal | date
    unit: str | None = None


# A formula as a tree: a Decimal, a day, a name, or (sign, left, right).


def parse(text):
    tokens, at = [], 0
    text = text.strip()
    while at < len(text):
        found = TOKEN.match(text, at)
        if not found:
            raise Wrong(f"'{text[at:].strip()[:20]}' does not belong in a formula")
        tokens.append((found.lastgroup, found[found.lastgroup]))
        at = found.end()

    def take(*signs):
        if tokens and tokens[0][0] == "sign" and tokens[0][1] in signs:
            return tokens.pop(0)[1]
        return None

    def adding():
        left = timing()
        while sign := take("+", "-"):
            left = (sign, left, timing())
        return left

    def timing():
        left = single()
        while sign := take("*", "/"):
            left = (sign, left, single())
        return left

    def single():
        if take("-"):
            return ("-", Decimal(0), single())
        if take("("):
            inner = adding()
            if not take(")"):
                raise Wrong(f"a bracket is not closed in '{text}'")
            return inner
        if not tokens or tokens[0][0] == "sign":
            raise Wrong(f"something is missing in '{text}'")
        kind, value = tokens.pop(0)
        if kind == "day":
            try:
                return date.fromisoformat(value.replace(" ", ""))
            except ValueError:
                raise Wrong(f"there is no such day as {value}") from None
        return Decimal(value) if kind == "number" else value

    tree = adding()
    if tokens:
        raise Wrong(f"'{tokens[0][1]}' is one too many in '{text}'")
    return tree


def names(tree):
    """Every name in it, in order."""
    if isinstance(tree, tuple):
        return list(dict.fromkeys([*names(tree[1]), *names(tree[2])]))
    return [tree] if isinstance(tree, str) else []


def numbers(tree):
    """Every number written in it. The zero in front of a minus is ours."""
    if isinstance(tree, tuple):
        left = [] if tree[0] == "-" and tree[1] == Decimal(0) else numbers(tree[1])
        return [*left, *numbers(tree[2])]
    return [tree] if isinstance(tree, Decimal) else []


def renamed(tree, new):
    """The same formula with other names: new(name) gives the new one."""
    if isinstance(tree, tuple):
        return (tree[0], renamed(tree[1], new), renamed(tree[2], new))
    return new(tree) if isinstance(tree, str) else tree


def text(tree, outer=""):
    """Back to how a person writes it, with only the brackets it needs."""
    if not isinstance(tree, tuple):
        return str(tree)
    sign, left, right = tree
    if sign == "-" and left == Decimal(0):
        return f"-{text(right, '*')}"
    inside = f"{text(left, sign)} {sign} {text(right, sign + ' right')}"
    loose = sign in "+-" and outer[:1] in ("*", "/") or outer in ("- right", "/ right") or outer == "* right" and sign == "/"
    return f"({inside})" if loose else inside


def kind(tree, kind_of):
    """What comes out: "number" or "date". Two days make a number of days, and days can be counted on from a day."""
    if isinstance(tree, Decimal | date):
        return "date" if isinstance(tree, date) else "number"
    if isinstance(tree, str):
        return kind_of(tree)
    sign, left, right = tree[0], kind(tree[1], kind_of), kind(tree[2], kind_of)
    if left == right == "number" or sign == "-" and left == right == "date":
        return "number"
    if sign in "+-" and left == "date" and right == "number":
        return "date"
    raise Wrong(f"'{text(tree)}' mixes a date with something it does not go with")


def work_out(tree, value_of):
    """The result as a Value. None if a part of it is not there, or if something is divided by zero."""
    if isinstance(tree, Decimal | date):
        return Value(tree)
    if isinstance(tree, str):
        return value_of(tree)
    sign, a, b = tree[0], work_out(tree[1], value_of), work_out(tree[2], value_of)
    if a is None or b is None or sign == "/" and b.of == 0:
        return None
    if isinstance(a.of, date):
        if isinstance(b.of, date):
            return Value(Decimal((a.of - b.of).days), DAYS)
        moved = a.of.toordinal() + int(b.of) * (1 if sign == "+" else -1)
        return Value(date.fromordinal(moved))
    if sign in "+-":
        zero = a.of == 0 and a.unit is None or b.of == 0 and b.unit is None
        if a.unit != b.unit and not zero:
            raise Wrong(f"{a.unit or 'a plain number'} and {b.unit or 'a plain number'} cannot be added up")
        return Value(a.of + b.of if sign == "+" else a.of - b.of, a.unit or b.unit)
    if sign == "*":
        return Value(a.of * b.of, both(a.unit, b.unit))
    as_weeks = a.unit == DAYS and isinstance(tree[2], Decimal)  # days / 7 are no days any more
    return Value(a.of / b.of, None if a.unit == b.unit or as_weeks else a.unit)


def one_value(tree):
    """Is it a single name, at most times a number or divided by one? Then there is nothing if the name has no value."""
    return not isinstance(tree, tuple) or tree[0] in "*/" and len(names(tree)) == 1


def in_percent(tree):
    """Is it times 100 already? 100 * late / loans is, and paid / 100 / worth is not."""
    if not isinstance(tree, tuple):
        return False
    sign, a, b = tree
    if sign == "*":
        return Decimal(100) in (a, b) or in_percent(a) or in_percent(b)
    return in_percent(a) and (sign == "/" or in_percent(b))


def both(a, b):
    """The unit of a product. Kilos times a price are money."""
    return next((u for u in (a, b) if u and CURRENCY.match(u)), a or b)
