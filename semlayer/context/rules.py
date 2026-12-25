"""Rules of the ontology that no column holds: which record settles which, and what is left after that."""

from datetime import timedelta
from decimal import Decimal


def needed(relation):
    """The words a rule compares, on each side."""
    pairs = [c for step in relation["match_steps"] for c in step["match"]]
    return {c["from"] for c in pairs}, {c["to"] for c in pairs}


def is_amount(domain, relation, pair):
    return domain.type_of(relation["from"], pair["from"]) in ("money", "decimal")


def carry(relation, filters):
    """Filters on the right side that hold for the left side too, because every step ties the two together."""
    out = []
    for word, op, value in filters:
        tied = [
            {
                c["from"] + word[len(c["to"]) :]
                for c in step["match"]
                if "test" not in c and "within_days" not in c and (word == c["to"] or word.startswith(c["to"] + "."))
            }
            for step in relation["match_steps"]
        ]
        same = set.intersection(*tied)
        if same:
            out.append(((word, op, value), (min(same), op, value)))
    return out


def settle(world, relation, lefts, rights):
    """Which left record belongs to which right one. Steps run in order, the surest first. A tie is left for a person."""
    start, end = relation["from"], relation["to"]
    amount = next((c for step in relation["match_steps"] for c in step["match"] if is_amount(world.domain, relation, c)), None)
    still_open = {id(r): world.value(end, r, amount["to"]) for r in rights} if amount else {}
    done, unclear = {}, {}

    side = world.compared_value

    def holds(c, left, right):
        a, b = side(start, left, c["from"]), side(end, right, c["to"])
        if a is None or b is None:
            return False
        if "within_days" in c:
            return abs((a - b).days) <= c["within_days"]
        if is_amount(world.domain, relation, c):
            return a < still_open[id(right)] if c.get("test") == "lt" else a == b == still_open[id(right)]
        return a == b

    for step in relation["match_steps"]:
        days = next((c for c in step["match"] if "within_days" in c), None)
        for left in lefts:
            if id(left) in done:
                continue
            fits = [r for r in rights if all(holds(c, left, r) for c in step["match"])]
            if len(fits) > 1 and days and relation.get("if_several") == "closest":
                gap = {id(r): abs((side(start, left, days["from"]) - side(end, r, days["to"])).days) for r in fits}
                fits = [r for r in fits if gap[id(r)] == min(gap.values())]
            if len(fits) == 1:
                done[id(left)] = (fits[0], step["name"])
                unclear.pop(id(left), None)
                if amount and still_open[id(fits[0])] is not None:
                    still_open[id(fits[0])] -= world.value(start, left, amount["from"])
            elif fits:
                unclear[id(left)] = (left, fits, step["name"])
    return done, list(unclear.values())


def place(world, relation, filters, left_words=(), right_words=()):
    """Reads both sides of a rule and settles it: (left records, right records, where each belongs, ties).

    Other records of the same kind compete for the same payment, so only filters both sides share are applied here.
    Records nobody can judge by them stay in, a match may still be found."""
    start, end = relation["from"], relation["to"]
    mine, theirs = needed(relation)
    tied = carry(relation, filters)
    rights = world.split(end, [*right_words, *theirs], [f for f, _ in tied])
    lefts = world.split(start, [*left_words, *mine], [f for _, f in tied])
    lefts, rights = ([*sure, *(r for r, _ in maybe)] for sure, maybe in (lefts, rights))
    return lefts, rights, *settle(world, relation, lefts, rights)


def close(world, relation, left, rights):
    """Could a record that found no place belong next to these? Same company, and a day close to one of theirs.

    Not if one of them lacks a value the rule compares: then that one may be its place."""
    end, same = relation["to"], [r for r in rights if related(world, relation, left, r)]
    compared = [w for w in needed(relation)[1] if not world.domain.may_be_empty(end, w)]
    if any(world.compared_value(end, r, w) is None for r in same for w in compared):
        return False
    days = next((c for step in relation["match_steps"] for c in step["match"] if "within_days" in c), None)
    day = days and world.value(relation["from"], left, days["from"])
    theirs = [d for r in same if days and (d := world.value(end, r, days["to"]))]
    if not day or not theirs:
        return bool(same)
    span = timedelta(days=days["within_days"])
    return min(theirs) - span <= day <= max(theirs) + span


def related(world, relation, left, right):
    """Do two records share the facts that every step of the rule asks for, such as the same company?"""
    first, *others = relation["match_steps"]
    shared = [c for c in first["match"] if all(c in step["match"] for step in others)]
    values = [
        (world.compared_value(relation["from"], left, c["from"]), world.compared_value(relation["to"], right, c["to"]))
        for c in shared
    ]
    return bool(values) and all(a is not None and a == b for a, b in values)


def relation_of(metric):
    """The link a metric adds up over, or None."""
    if "via" in metric:
        return metric["via"]
    return next((r for v in metric.get("args", []) if (r := relation_of(v))), None)


def added_by(metric):
    """The word of the linked records that a metric adds up."""
    if "via" in metric:
        return metric["args"][0]["path"]
    return next((w for v in metric.get("args", []) if (w := added_by(v))), None)


def words_of(metric):
    """The words of the record itself that a metric needs."""
    if "path" in metric:
        return {metric["path"]}
    return set() if "via" in metric else {w for v in metric["args"] for w in words_of(v)}


def work_out(metric, record, linked):
    """The ontology's sum for one record. None if a number is missing."""
    if "path" in metric:
        return record.get(metric["path"])
    if "via" in metric:
        return sum((x[metric["args"][0]["path"]] for x in linked), Decimal(0))
    a, b = (work_out(v, record, linked) for v in metric["args"])
    return None if a is None or b is None else {"add": a + b, "sub": a - b, "mul": a * b}[metric["op"]]
