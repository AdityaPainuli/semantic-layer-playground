"""Answers a question. The model only turned it into words. From here on everything is code.

1. access   may this person read this, and which rows
2. read     live from the client's database, and from our own Postgres for documents
3. combine  the same thing in two sources is one record. If they disagree, both values are kept
4. rules    links, sums and terms the ontology defines
5. check    is there enough to answer? If not, the person hears what is missing and gets no answer
6. answer   a sentence written from the values, with the place each value came from
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from semlayer import config
from semlayer.audit import receipts
from semlayer.context import ask, rules
from semlayer.context import completeness as enough
from semlayer.context.facts import World
from semlayer.context.sources import open_sources
from semlayer.context.wording import describe, names_of, plural, spoken, title, writer
from semlayer.governance import policy
from semlayer.knowledge.records import quotes
from semlayer.knowledge.store import system
from semlayer.packs import store
from semlayer.packs.domain import Domain
from semlayer.packs.envelope import fingerprint
from semlayer.packs.mapping import address, words_in
from semlayer.values import name_norm, norm, parse, show

ADMIN = {"name": "Admin", "role": "admin"}
NOT_ENOUGH = "There is not enough data to answer that."
NOT_THIS = "I cannot work that out."
LEFT_OUT = {
    ask.NO_WORD: "Nothing here is about {}.",
    ask.MISREAD: "I read it as {}, and I am not sure that you mean that.",
    ask.UNTOUCHED: "I am not sure what you mean with {}.",
    ask.SECOND: "I answer one question at a time. Ask {} on its own.",
    ask.OTHER_SUM: "I can list, count, add up and find the largest or the latest, but not {}.",
}


class NotFound(Exception):
    pass


class WhichOne(Exception):
    pass


def person(name):
    """A member of the workspace, or the admin."""
    return ADMIN if not name or name_norm(name) == "admin" else {"name": name, "role": "member"}


def answer(question, actor=ADMIN):
    """The whole way, from the question to the answer. Everything it used is in the result."""
    with system() as db:
        packs = store.installed(db)
    domain, today = Domain(packs[("domain", config.WORKSPACE["domain"])]), config.today()
    request = ask.request(question, domain, today, actor)
    out = {"question": question, "actor": actor, "request": ask.plain(request)}
    out |= {"rows": [], "notes": [], "gaps": [], "sql": [], "places": []}
    if "cannot" in request:
        out |= refused([f"{request['cannot'].rstrip('.')}."])
    elif request["left_out"]:
        out |= not_covered(request["left_out"])
    else:
        try:
            out |= work(domain, packs, request, actor, today)
        except policy.Denied as error:
            out |= {"status": "denied", "text": f"{str(error)[:1].upper()}{str(error)[1:]}."}
    out["packs"] = {f"{kind} {id}@{p['version']}": fingerprint(p) for (kind, id), p in packs.items()}
    receipts.decision(out)
    return out


def work(domain, packs, request, actor, today):
    cls = request["about"]
    rule_of = lambda c: policy.scope(packs[("governance", config.WORKSPACE["domain"])], domain, actor, c)  # noqa: E731
    rule = [r] if (r := rule_of(cls)) else []  # refuses here, before any query is built
    scope = f"only what leads to {actor['name']}" if rule else "every row"
    own, terms, never = spelled_out(domain, cls, request["filters"], today)
    asked = [request["measure"], request["order_by"], *(f[0] for f in [*own, *terms]), *(f[0] for tests in never for f in tests)]
    asked, shown = ([w for w in dict.fromkeys(some) if w and w not in domain.terms_of(cls)] for some in (asked, request["show"]))
    words = list(dict.fromkeys([*asked, *shown]))
    receipts.fact_read(actor, "answer a question", cls, words, scope)
    sources, gaps = open_sources(domain, packs)
    world = World(domain, sources)
    out = {"status": "answered", "scope": scope, "places": places(domain, packs, cls, words), "rows": [], "notes": []}
    reasons = []
    try:
        filters = [(w, *readable(world, cls, w, test, v, rule_of, out["notes"])) for w, test, v in own]
        found = gather(world, cls, words, [*filters, *terms], rule, never, rule_of)
        reasons, doubtful = conclude(world, packs, request, found, filters, terms, never, rule, gaps, today, rule_of, out)
        out["rule"] = found.rule
    except NotFound as error:
        reasons, doubtful = [str(error)], []
    except WhichOne as error:
        out |= {"status": "which"} | said(str(error))
    # A source that is down or a word nobody holds explains everything else, so it is the only thing said.
    behind, metrics = leans_on(domain, cls, asked, shown), [w for w in words if w in domain.metrics]
    if blind := enough.words(world, behind, metrics, gaps):
        reasons, doubtful = blind, []
    if reasons:
        for made in ("total", "sums"):
            out.pop(made, None)
        out |= refused(reasons) | {"rows": doubtful, "notes": []}
    out["gaps"] = [f"{s} could not be read ({why})" for s, why in world.lost.items()]
    out["gaps"] += [f"{word}: {n} value{'s' * (n > 1)} in {s} could not be read" for (s, word), n in world.unread.items()]
    out["gaps"] += [g["why"] for g in gaps if g.get("paused") in behind and not any(g["why"][1:] in r for r in reasons)]
    out["sql"] = [{**q, "params": [sorted(p) if isinstance(p, set) else p for p in q["params"]]} for q in world.log]
    cite(out["rows"])
    return out


def conclude(world, packs, request, found, filters, terms, never, rule, gaps, today, rule_of, out):
    """Checks if there is enough, and writes the answer into out if so. Returns (reasons, the rows behind them)."""
    cls, domain, measure = request["about"], world.domain, request["measure"]
    words = [w for w in dict.fromkeys([measure, *request["show"], request["order_by"]]) if w]
    rows_of = lambda records: [row(world, cls, r, words, found) for r in records]  # noqa: E731
    # Who, what and when. If the question gives a record's own name or number, no other record can belong in the answer.
    subject = [f for f in filters if "." in f[0] or domain.type_of(cls, f[0]) in (*ask.NAMES, "date", "period")]
    by_its_name = any("." not in f[0] and domain.type_of(cls, f[0]) in ask.NAMES for f in filters)

    reasons, chosen = enough.records(world, cls, found.sure, found.maybe), found.sure
    if request["order_by"]:
        chosen, why = enough.order(world, cls, found.sure, request)
        reasons += why
    rows, doubtful = rows_of(chosen), rows_of(r for r, _ in found.maybe)
    # A sum needs every number. In a list one value may be missing, but not all of what was asked for.
    all_unsure = [w for w in request.get("asked", request["show"][:1]) if rows and len(enough.unsure(rows, w)) == len(rows)]
    for word in [measure] if measure else all_unsure:
        reasons += enough.numbers(cls, word, rows)
        doubtful += [r for r in enough.unsure(rows, word) if r not in doubtful]
        out["conflict"] = [e["value"] for r in rows for e in r["either"].get(word, [])]
    remarks = []
    if not by_its_name:
        needed, tests = [cls, *found.linked_classes], [*filters, *terms]
        why, remarks = enough.files(world, packs, needed, gaps, cls, filters, rule)
        reasons += why + enough.time(world, cls, tests, [f for f in subject if "." in f[0]], rule, today)
        reasons += enough.leftovers(world, cls, found.scope, found.placed, tests, lambda c: seen_by(world, c, rule_of))
    state, told = spoken(domain, request)
    if not rows and not reasons:
        sure = enough.none_for_sure(world, cls, subject, len(subject) < len(filters) or terms or never, rule)
        if not sure:
            return [f"No source has {enough.a(cls)}{told}."], doubtful
        out |= ({"total": "0"} if request["give"] != "list" else {}) | said(f"No {state}{plural(cls, 1)} found{told}. {sure}")
    if reasons or not rows:
        return list(dict.fromkeys(reasons)), doubtful
    out |= give(world, request, rows, state, told)
    out["notes"] += both_note(found.sure, cls) + remarks + enough.beside(world, cls, request, found, rows, filters)
    return [], []


def refused(reasons, first=NOT_ENOUGH, status="not_enough"):
    """No answer, and why. Never a part of an answer: half a sum looks like a whole one."""
    return {"status": status} | said("\n".join([first, *reasons]))


def not_covered(left_out):
    """The request does not hold the whole question, so its answer would be the answer to another question."""
    parts = {}
    for part, reason in left_out:
        parts.setdefault(reason, []).append(f'"{part}"')
    if ask.NO_WORD in parts:
        parts.pop(ask.MISREAD, None)  # it was taken for something else because there is no word for it
    reasons = [LEFT_OUT[reason].format(enough.listed(dict.fromkeys(names))) for reason, names in parts.items()]
    if parts.keys() & {ask.NO_WORD, ask.MISREAD, ask.UNTOUCHED}:
        return refused(reasons)
    return refused(reasons, NOT_THIS, "cannot")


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


# ---------- the answer ----------


def give(world, request, rows, state, asked):
    """The answer, once it is certain that there is one."""
    cls, what = request["about"], request["measure"]
    if request["give"] == "count":
        return {"rows": rows, "total": str(len(rows))} | said(f"{len(rows)} {state}{plural(cls, len(rows))}{asked}.")
    if request["give"] == "total":
        return {"rows": rows} | total(cls, what, rows, state, asked, writer(world.domain, cls, what))
    numbers = [w for w in request["show"] if world.domain.type_of(cls, w) in ask.NUMBERS] if len(rows) > 1 else []
    numbers = [w for w in numbers if not enough.unsure(rows, w)]  # no sum if one of them is missing
    write = {w: writer(world.domain, cls, w) for w in numbers}
    sums = {w: t["total"] for w in numbers if "total" in (t := total(cls, w, rows, "", "", write[w]))}
    added = ", ".join(f"{title(w)} {write[w](Decimal(v), rows[0]['raw'][f'{w}#unit'])}" for w, v in sums.items())
    lines = [line for r in rows[:5] for line in in_words(r)]
    lines += [f"and {len(rows) - 5} more"] if len(rows) > 5 else []
    head, tail = f"{len(rows)} {state}{plural(cls, len(rows))}{asked}.", f"Together: {added}." if added else ""
    return {"rows": rows, "sums": sums} | said(head, lines, tail)


def in_words(r):
    """One record, and what the rule linked to it. If that is nothing it says so, or nobody knows that it was looked for."""
    yield f"{r['name']}: {', '.join(f'{title(w)} {v}' for w, v in r['shown'].items())}"
    for x in r["linked"]:
        yield f"  {plural(x['class'], 1)}: {x['says']} ({x['because']})"
    for name in r["without"]:
        yield f"  no {name} found"


def said(head, lines=(), tail=""):
    """The answer in words. "short" is without the lines, for a page that shows the records in a table."""
    return {"text": "\n".join(filter(None, [head, *lines, tail])), "short": "\n".join(filter(None, [head, tail]))}


def row(world, cls, record, words, found):
    shown, raw, either_way = {}, {}, {}
    linked = found.linked.get(id(record), [])
    looked_for = dict.fromkeys(found.linked_classes) if id(record) in found.linked else []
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


def unit_of(world, cls, record, word):
    """The currency or unit of a number. What is left takes it from the amount it starts with."""
    domain = world.domain
    base = next(iter(rules.words_of(domain.metrics[word]["value"])), word) if word in domain.metrics else word
    kind = domain.type_of(cls, base)
    part = {"money": "currency", "decimal": "unit"}.get(kind)
    return world.value(cls, record, f"{base}.{part}") if part else None


def total(cls, what, rows, state, asked, write):
    """Adds up numbers that are all known, in one unit."""
    add = lambda some: sum((r["raw"][what] for r in some), Decimal(0))  # noqa: E731
    units = {r["raw"][f"{what}#unit"] for r in rows}
    about = f"{state}{plural(cls, 2)}{asked}"
    about = about[:1].upper() + about[1:]
    if len(units) > 1:
        sums = [write(add([r for r in rows if r["raw"][f"{what}#unit"] == u]), u) for u in sorted(units, key=str)]
        return {"status": "units"} | said(f"{about}: {title(what)} {', '.join(sums)}. These cannot be added up.")
    count = [r for r in rows if r["raw"][what]]
    all_alike = len(count) in (0, len(rows))
    of, rest = (len(rows), "") if all_alike else (f"{len(count)} of {len(rows)}", ", the rest are zero")
    sentence = f"{about}: {title(what)} {write(add(rows), next(iter(units)))} in total, from {of} {plural(cls, len(rows))}{rest}."
    return {"total": str(add(rows))} | said(sentence)


def both_note(records, cls):
    both = sum(len({p["source"] for p in r["#from"]}) > 1 for r in records)
    more = sum(len(r["#from"]) > len({p["source"] for p in r["#from"]}) for r in records)
    out = [f"{both} {plural(cls, both)} found in more than one source, counted once"] if both else []
    return out + ([f"{more} {plural(cls, more)} stored more than once in the same source, counted once"] if more else [])


# ---------- what was used ----------


def leans_on(domain, cls, asked, shown):
    """Every Class.word behind an answer, and why it is needed: {word: reasons}.

    asked      a filter, the number to add up, the order
    shown      only printed next to each record
    compared   a rule of the ontology compares it
    key        it tells one record from another"""
    out, seen = {}, set()
    todo = [*((cls, w, "asked") for w in asked), *((cls, w, "shown") for w in shown)]
    todo += [(cls, w, "key") for w in domain.classes[cls]["identity"]["key"]]
    while todo:
        at, word, why = todo.pop()
        if (at, word, why) in seen:
            continue
        seen.add((at, word, why))
        first, _, rest = word.partition(".")
        if word in domain.metrics:
            metric = domain.metrics[word]["value"]
            relation = domain.relations[rules.relation_of(metric)]
            left, right = rules.needed(relation)
            todo += [(at, w, "compared") for w in (*rules.words_of(metric), *right)]
            todo += [(relation["from"], w, "compared") for w in left]
        elif first in domain.refs(at):  # a link is followed by what identifies the record at the other end
            to = domain.refs(at)[first]
            out.setdefault(f"{at}.{first}", set()).add(why)
            todo += [(to, w, "compared" if why == "compared" else "key") for w in domain.classes[to]["identity"]["key"]]
            todo += [(to, rest, why)] if rest else []
        else:
            for single in domain.spell(at, word):
                out.setdefault(f"{at}.{single}", set()).add(why)
    return out


def places(domain, packs, cls, words):
    """Where each word lives in each source, straight from the signed mappings. A rule adds the words it compares."""
    wanted, compared = [], []
    for word in dict.fromkeys(words):
        if word not in domain.metrics:
            wanted.append((f"{cls}.{word}", cls, word, None))
            continue
        metric = domain.metrics[word]["value"]
        relation = domain.relations[rules.relation_of(metric)]
        wanted += [(f"{cls}.{word}", cls, base, None) for base in sorted(rules.words_of(metric))]
        sides = zip((relation["from"], relation["to"]), rules.needed(relation), strict=True)
        compared += [(f"{c}.{w}", c, w, relation["name"]) for c, side in sides for w in sorted(side)]
    out = []
    for word, at, path, rule in [*wanted, *dict.fromkeys(compared)]:
        end, field = domain.end_of(at, path)
        found = {id: found_at(p["body"], domain, end, field) for (kind, id), p in packs.items() if kind == "document_model"}
        out.append({"word": word, "from": f"{end}.{field}", "sources": found, "rule": rule})
    return out


def found_at(m, domain, cls, field):
    """The column or the printed labels behind one word of one source, or None."""
    for alias, about in m["records"].items():
        if about["class"] != cls:
            continue
        table = m.get("tables", {}).get(alias)
        if table:
            hits = [address(m, alias, s) for s in domain.spell(cls, field)]
            columns = list(dict.fromkeys(column for h in hits if h for column in h[2]))
            columns += list(m["records"][alias]["links"].get(field, {}).get("on", {}))
            if columns:
                return ", ".join(f"{table['from']}.{c}" for c in columns)
            continue
        spec = words_in(m, alias).get(field)
        if spec:
            return (
                "printed as " + ", ".join(f'"{x}"' for x in spec["labels"]) if "labels" in spec else "the first line of the page"
            )
        if field in about.get("links", {}):
            return "on the same page"
    return None


def cite(rows):
    """The words on the page behind each value that came from a document."""
    with system() as db:
        for r in rows:
            for place in [*r["from"], *(p for x in r["linked"] for p in x["from"])]:
                if "record" in place:
                    place["quotes"] = quotes(db, place["record"], place["file"])
