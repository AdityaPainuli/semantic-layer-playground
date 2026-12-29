"""Is one table the same as another one? For a known answer that somebody else wrote, and for two readings of one question.

The rows can be in any order, and so can the columns. Neither side knows what the other one calls them."""

from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import product

from semlayer.values import norm


def same_result(a, b):
    """Two answers that say the same, or None. It is the one that holds the other: a column more does no harm. One of them
    may also say something twice, such as the days a loan is late under two names."""
    pairs = ((a, b), (b, a))
    return next((large for once in (False, True) for small, large in pairs if holds(large, small, once)), None)


def holds(large, small, once=False):
    """Is everything that the small one says in the large one too?"""
    rows, others, total = values_of(small), values_of(large), small.get("total")
    if total is not None and len(rows) > 1 and plain(total) == str(len(rows)) and large.get("total") is None:
        total = None  # only one of them says how many rows there are, and anybody can count them
    if total is not None:  # one number is what was asked for, and the rows are only behind it
        near = [large.get("total"), *large.get("sums", {}).values()]
        near += [v for _, v in shown(others[0])] if len(others) == 1 else []
        if not any(v is not None and alike([plain(total)], [plain(v)]) for v in near):
            return False
        if len(rows) < 2 or len(others) < 2:
            return True
    known = [[plain(v) for _, v in shown(row)] for row in rows]
    if once and len(known) > 1 and len({*map(len, known)}) == 1:
        known = list(zip(*dict.fromkeys(zip(*known, strict=True)), strict=True))
    return same_rows(known, others)


def apart(a, b):
    """Two answers with the very same rows: what stands in one and not in the other, as (columns of a, columns of b). None if
    the rows are not the same ones."""
    rows = [{r.get("name"): r["raw"] for r in out["rows"]} for out in (a, b)]
    if not rows[0] or rows[0].keys() != rows[1].keys() or not all(rows[0]) or {len(a["rows"]), len(b["rows"])} != {len(rows[0])}:
        return None
    totals = {plain(out["total"]) for out in (a, b) if out.get("total") is not None} - {str(len(rows[0]))}
    if totals and (len(totals) > 1 or a.get("total") is None or b.get("total") is None):
        return None
    words = [[w for w in next(iter(some.values())) if "#" not in w and not w.endswith(".currency")] for some in rows]
    same = lambda w, v: all(alike([plain(rows[0][name].get(w))], [plain(rows[1][name].get(v))]) for name in rows[0])  # noqa: E731
    return [w for w in words[0] if not any(same(w, v) for v in words[1])], [
        v for v in words[1] if not any(same(w, v) for w in words[0])
    ]


def values_of(out):
    """The values of every row. Without those that only say that there is nothing, unless all of them do."""
    return [r["raw"] for r in [r for r in out["rows"] if not r.get("nothing")] or out["rows"]]


def shown(row):
    """The columns that a person sees."""
    columns = [(word, v) for word, v in row.items() if "#" not in word and not word.endswith(".currency")]
    return [(word, one) for word, v in columns for one in (v if isinstance(v, tuple | list) else [v])]


def same_rows(known, found):
    """The same rows in any order. A column more does no harm, a column or a row less does."""
    if len(known) == 1 < len(found):
        return one_below_the_other(known[0], found)
    if len(known) != len(found):
        return False
    if not known:
        return True
    found = [{name: plain(v) for word, value in row.items() for name, v in ways_to_write(row, word, value)} for row in found]
    # {what a column holds: how many columns hold just that}
    columns = Counter(tuple(row.get(c, "none") for row in found) for c in {c for row in found for c in row})
    same = [{c: read for c in columns if (read := alike(values, c))} for values in zip(*known, strict=True)]
    for way in product(*same):
        if all(n <= columns[c] for c, n in Counter(way).items()):
            ours, theirs = (zip(*(fit[c][side] for fit, c in zip(same, way, strict=True)), strict=True) for side in (0, 1))
            if Counter(ours) == Counter(theirs):
                return True
    return False


def one_below_the_other(known, found):
    """This year, last year and the change can stand in one row, or in a row for each year. Then the numbers are the same,
    every one of them and no other."""
    cells = [plain(v) for row in found for word, v in shown(row) if f"{word}#by" not in row and v is not None]
    return len(cells) == len(known) and all(map(is_number, [*known, *cells])) and bool(alike(known, cells))


def alike(known, found):
    """Two columns in the same form, if they hold the same values. Numbers are compared as exactly as the known ones are
    written, with two decimals at least. Nothing at all and 0 are the same for a number: no claims, or claims of 0."""
    numbers = [v for v in known if v != "none"]
    if numbers and all(map(is_number, numbers)) and all(v == "none" or is_number(v) for v in found):
        decimals = min(6, max(2, *(len(v.partition(".")[2]) for v in numbers)))
        rounded = lambda v: Decimal(0 if v == "none" else v).quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP)  # noqa: E731
        known, found = [rounded(v) for v in known], [rounded(v) for v in found]
    return (known, found) if Counter(known) == Counter(found) else None


def ways_to_write(row, word, value):
    """One value as every column it can be in a known answer: a period is two, a month can be a name, a number or a day."""
    if isinstance(value, tuple | list):
        return [((word, n), v) for n, v in enumerate(value)]
    out, by = [(word, value)], row.get(f"{word}#by")
    if row.get(f"{word}#unit") == "%":
        out.append((f"{word} as a part of 1", value / 100))
    if by == "weekday" and value:
        day = date(2024, 1, value)  # the first of that month was a Monday
        out += [(f"{word} {form}", f"{day:{form}}") for form in ("%A", "%a", "%w")]
    elif by in ("month", "quarter", "year") and value:
        quarter = (value.month + 2) // 3
        forms = {"month": ("%Y-%m", "%B", "%b", "%B %Y", "%b %Y", "%m/%Y", "%m", "%m-%Y"), "quarter": (), "year": ("%Y",)}[by]
        out += [(f"{word} {form}", f"{value:{form}}") for form in forms]
        if by == "quarter":
            texts = (
                f"{quarter}",
                f"Q{quarter}",
                f"{value.year}-Q{quarter}",
                f"Q{quarter} {value.year}",
                f"{value.year} Q{quarter}",
            )
            out += [(f"{word} {n}", text) for n, text in enumerate(texts)]
        out += [(f"{word}, the year", value.year)]
    return out


def plain(v):
    """A value from a query and one from an answer, written the same way."""
    text = str(v.date()) if hasattr(v, "date") and callable(v.date) else str(v)
    try:
        return f"{Decimal(text).normalize():f}"
    except InvalidOperation:
        return norm(text)


def is_number(v):
    return v is not None and str(v).removeprefix("-").replace(".", "", 1).isdigit()
