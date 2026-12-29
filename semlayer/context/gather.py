"""Reads the records one request is about: the names in it are looked up, and the rules of the ontology are applied."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from semlayer.audit import steps
from semlayer.context import ask, rules
from semlayer.context import completeness as enough
from semlayer.context.wording import describe, names_of, plural, title
from semlayer.governance import policy
from semlayer.values import norm, parse


class NotFound(steps.Stop):
    pass


class WhichOne(steps.Stop):
    pass


# ---------- filters ----------


def spelled_out(domain, cls, filters, today):
    """A term such as late stands for the tests the ontology gives it: (plain filters, tests that must hold, groups that
    must not all hold)."""
    own, must, never = [], [], []
    for word, test, value in filters:
        term = domain.terms_of(cls).get(word)
        if not term:
            if test == "within" and value[1] == today and domain.type_of(cls, word) == "period":
                value = [value[0], date.max]  # "so far" also means the period that is running now
            if test != "within" or enough.span(test, value) != (None, None):
                own.append((word, test, value))
            continue
        tests = [(t["path"], t["test"], today if t["value"] == "today" else Decimal(t["value"])) for t in term["tests"]]
        if norm(value) == "yes":
            must += tests
        else:
            never.append(tests)
    return own, must, never


def readable(world, cls, word, test, value, rule_of, notes):
    """What the person typed, in the form the sources are compared in. Looks names up, but only where they may look."""
    if test != "is":
        return test, value
    domain, (end, field) = world.domain, world.domain.end_of(cls, word)
    kind = domain.type_of(cls, word)
    if kind in ask.NUMBERS:
        return "one of", [value]
    if kind == "bool":
        return "one of", [norm(value) == "yes"]
    if kind == "enum":
        return "one of", [norm(value)]
    thing = plural(end, 1) if domain.key_words(end) == [field] else title(field)
    if kind == "masked_ref":
        try:
            return "one of", list(parse(kind, value, {}).values())
        except ValueError as error:
            raise NotFound(f"{str(error)[:1].upper()}{str(error)[1:]}.") from None
    rule = rule_of(end)
    typed, limit = domain.compared(end, field, value), [rule] if rule else []
    exact = domain.spellings(end, typed)
    if world.load(end, [field], [(field, "one of", exact)], limit):
        return "one of", exact
    # Not the full name. A part of it is fine when only one name has it.
    like = {domain.compared(end, field, r[field]): r[field] for r in world.load(end, [field], [(field, "like", typed)], limit)}
    if not like:
        an = "an" if thing[0] in "aeiou" else "a"
        raise NotFound(f'{"Nothing you may see" if limit else "No source"} has {an} {thing} like "{value}".')
    if len(like) > 1:
        raise WhichOne(f"Which {thing} do you mean: {', '.join(sorted(like.values()))}?")
    ((found, name),) = like.items()
    notes.append(f"'{value}' was read as {name}")
    return "one of", domain.spellings(end, found)


# ---------- records, with the rules of the ontology applied ----------


@dataclass
class Found:
    """What was read for one question."""

    sure: list = field(default_factory=list)  # records that pass every filter
    maybe: list = field(default_factory=list)  # (record, doubts): nobody can tell if it passes
    scope: list = field(default_factory=list)  # the same before what the rules say, such as still open
    linked: dict = field(default_factory=dict)  # what belongs to each record, in words
    placed: dict = field(default_factory=dict)  # how each rule was settled
    linked_classes: list = field(default_factory=list)  # what the rules add up, such as payments
    rule: dict | None = None  # how the last rule did, for the page


def gather(world, cls, words, filters, rule, never, rule_of):
    """Reads the records and applies the rules of the ontology. Nothing is left out in silence: see Found.maybe."""
    domain, named = world.domain, names_of(world.domain, cls)
    metrics, base = [w for w in words if w in domain.metrics], [w for w in words if w not in domain.metrics]
    out = Found()
    if not metrics:
        sure, maybe = world.split(cls, [*base, *named], filters, rule)
        judged = [(r, True, []) for r in sure] + [(r, None, doubts) for r, doubts in maybe]
        out.scope = [r for r, *_ in judged]
    for name in metrics:
        metric = domain.metrics[name]["value"]
        relation = domain.relations[rules.relation_of(metric)]
        start = relation["from"]
        out.linked_classes.append(start)
        placed = rules.place(world, relation, filters, names_of(domain, start), [*base, *named, *rules.words_of(metric)])
        lefts, records, done, _ = out.placed[relation["name"]] = placed
        may_see = seen_by(world, start, rule_of)
        for r in records:
            mine = [(x, done[id(x)][1]) for x in lefts if id(x) in done and done[id(x)][0] is r]
            r[name] = rules.work_out(metric, r, [x for x, _ in mine])
            r["#differs"] = r["#differs"] | either(name, metric, r, [x for x, _ in mine])
            out.linked[id(r)] = [link_text(world, start, x, step, may_see(x)) for x, step in mine]
        out.rule = {"name": relation["name"], "left": start, "right": cls, "left_rows": len(lefts), "steps": {}}
        for _, step in done.values():
            out.rule["steps"][step] = out.rule["steps"].get(step, 0) + 1
        first = [f for f in filters if f[0] not in domain.metrics]
        ready, limit = ([world.through_link(cls, *f) for f in some] for some in (filters, rule))
        seen = [r for r in records if world.holds(cls, r, rule, limit)]
        ready_first = [r for f, r in zip(filters, ready, strict=True) if f in first]
        out.scope = [r for r in seen if world.judge(cls, r, first, ready_first)[0] is not False]
        judged = [(r, *world.judge(cls, r, filters, ready)) for r in out.scope]
    for r, passes, doubts in judged:
        ruled_out = [world.judge(cls, r, tests) for tests in never]
        if passes is False or any(met for met, _ in ruled_out):
            continue
        doubts = [*doubts, *(d for met, why in ruled_out if met is None for d in why)]
        if doubts:
            out.maybe.append((r, doubts))
        else:
            out.sure.append(r)
    return out


def seen_by(world, cls, rule_of):
    """May this person open a linked record? What it adds up to is theirs to know, the record itself may not be."""
    try:
        rule = rule_of(cls)
    except policy.Denied:
        return lambda record: False
    limit = [rule] if rule else []
    ready = [world.through_link(cls, *f) for f in limit]
    return lambda record: world.holds(cls, record, limit, ready)


def link_text(world, cls, record, step, visible):
    if not visible:
        return {"class": cls, "says": "from someone else, you may not open it", "because": step, "from": []}
    return {"class": cls, "says": describe(world, cls, record), "because": step, "from": record["#from"]}


def either(name, metric, record, linked):
    """If sources disagree on a number the sum needs, the result for each of them."""
    out = []
    for word in rules.words_of(metric):
        for value, place in record["#differs"].get(word, []):
            out.append((rules.work_out(metric, record | {word: value}, linked), place))
    return {name: out} if out else {}


def unit_of(world, cls, record, word):
    """The currency or unit of a number. What is left takes it from the amount it starts with."""
    domain = world.domain
    base = next(iter(rules.words_of(domain.metrics[word]["value"])), word) if word in domain.metrics else word
    kind = domain.type_of(cls, base)
    part = {"money": "currency", "decimal": "unit"}.get(kind)
    return world.value(cls, record, f"{base}.{part}") if part else None
