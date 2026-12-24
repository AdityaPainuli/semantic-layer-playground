"""Answers a question. The model only turned it into words. From here on everything is code.

1. access   may this person read this, and which rows
2. read     live from the client's database, and from our own Postgres for documents
3. combine  the same thing in two sources is one record. If they disagree, both values are kept
4. rules    links, sums and terms the ontology defines
5. answer   a sentence written from the values, with the place each value came from and what is missing
"""

from decimal import Decimal

from semlayer import config
from semlayer.audit import receipts
from semlayer.context import ask, rules
from semlayer.context.facts import World
from semlayer.context.sources import open_sources
from semlayer.governance import policy
from semlayer.knowledge.records import quotes
from semlayer.knowledge.store import system
from semlayer.packs import store
from semlayer.packs.domain import Domain
from semlayer.packs.envelope import fingerprint
from semlayer.packs.mapping import address, gives, words_in
from semlayer.values import name_norm, norm, parse, show

ADMIN = {"name": "Admin", "role": "admin"}
NOT_ZERO = "That is not the same as zero."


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
        out |= {"status": "cannot", "text": f"I cannot answer that. {request['cannot'].rstrip('.')}."}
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
    rule = rule_of(cls)  # refuses here, before any query is built
    scope = f"only what leads to {actor['name']}" if rule else "every row"
    must, never = spelled_out(domain, cls, request["filters"], today)
    asked = [request["measure"], request["order_by"], *(f[0] for f in must), *(t[0] for x in never for t in x)]
    asked, shown = ([w for w in dict.fromkeys(some) if w and w not in domain.terms_of(cls)] for some in (asked, request["show"]))
    words = list(dict.fromkeys([*asked, *shown]))
    receipts.fact_read(actor, "answer a question", cls, words, scope)
    sources, gaps = open_sources(domain, packs)
    world, behind = World(domain, sources), leans_on(domain, cls, asked, shown)
    out = {"status": "answered", "scope": scope, "places": places(domain, packs, cls, words), "notes": []}
    try:
        filters = [(w, *readable(world, cls, w, test, v, rule_of, out["notes"])) for w, test, v in must]
        records, linked, rule_note = gather(world, cls, words, [*filters, *([rule] if rule else [])], never, rule_of)
        out |= give(world, request, records, linked)
        out["rule"] = rule_note
        out["notes"] += both_note(records, cls) + loose_ends(rule_note)
    except NotFound as error:
        out |= {"status": "none", "text": f"{error} {NOT_ZERO}", "rows": []}
    except WhichOne as error:
        out |= {"status": "which", "text": str(error), "rows": []}
    out["gaps"] = [f"{s} could not be read ({why})" for s, why in world.lost.items()]
    out["gaps"] += [f"{word}: {n} value{'s' * (n > 1)} in {s} could not be read" for (s, word), n in world.unread.items()]
    read_as = {r["class"] for p in packs.values() for r in p["body"].get("records", {}).values()}
    out["gaps"] += [g["why"] for g in gaps if (g.get("held") and cls in read_as) or g.get("paused") in behind]
    if missing := out_of_reach(packs, world, behind):
        for made in ("total", "sums", "conflict", "without"):
            out.pop(made, None)
        out |= {"status": "unavailable", "rows": [], "notes": []} | said(f"I cannot answer that right now. {missing}")
    elif out["gaps"] and out["status"] == "answered":
        out["status"] = "partial"
    out["sql"] = [{**q, "params": [sorted(p) if isinstance(p, set) else p for p in q["params"]]} for q in world.log]
    cite(out["rows"])
    return out


# ---------- filters ----------


def spelled_out(domain, cls, filters, today):
    """A term such as late stands for the tests the ontology gives it: (what must hold, groups that must not all hold)."""
    must, never = [], []
    for word, test, value in filters:
        term = domain.terms_of(cls).get(word)
        if not term:
            must.append((word, test, value))
            continue
        tests = [(t["path"], t["test"], today if t["value"] == "today" else Decimal(t["value"])) for t in term["tests"]]
        if norm(value) == "yes":
            must += tests
        else:
            never.append(tests)
    return must, never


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
    if world.load(end, [field], [(field, "one of", exact), *limit]):
        return "one of", exact
    # Not the full name. A part of it is fine when only one name has it.
    like = {domain.compared(end, field, r[field]): r[field] for r in world.load(end, [field], [(field, "like", typed), *limit])}
    if not like:
        an = "an" if thing[0] in "aeiou" else "a"
        raise NotFound(f"{'Nothing you may see' if limit else 'No source'} has {an} {thing} like '{value}'.")
    if len(like) > 1:
        raise WhichOne(f"Which {thing} do you mean: {', '.join(sorted(like.values()))}?")
    ((found, name),) = like.items()
    notes.append(f"'{value}' was read as {name}")
    return "one of", domain.spellings(end, found)


# ---------- records, with the rules of the ontology applied ----------


def gather(world, cls, words, filters, never, rule_of):
    """(records that pass, what is linked to each, how the rule did)."""
    domain, named = world.domain, names_of(world.domain, cls)
    metrics, base = [w for w in words if w in domain.metrics], [w for w in words if w not in domain.metrics]
    if not metrics:
        records = world.load(cls, [*base, *named], filters)
        return [r for r in records if not any(world.holds(cls, r, tests) for tests in never)], {}, None
    linked, note, records = {}, None, None
    for name in metrics:
        metric = domain.metrics[name]["value"]
        relation = domain.relations[rules.relation_of(metric)]
        start = relation["from"]
        left_words, right_words = rules.needed(relation)
        # Other records of the same kind compete for the same payment, so only filters both sides share can go first.
        tied = rules.carry(relation, filters)
        records = world.load(cls, [*base, *named, *right_words, *rules.words_of(metric)], [mine for mine, _ in tied])
        lefts = world.load(start, [*left_words, *names_of(domain, start)], [theirs for _, theirs in tied])
        done, unclear = rules.settle(world, relation, lefts, records)
        may_see = seen_by(world, start, rule_of)
        for r in records:
            mine = [(x, done[id(x)][1]) for x in lefts if id(x) in done and done[id(x)][0] is r]
            r[name] = rules.work_out(metric, r, [x for x, _ in mine])
            r["#differs"] = r["#differs"] | either(name, metric, r, [x for x, _ in mine])
            linked[id(r)] = [link_text(world, start, x, step, may_see(x)) for x, step in mine]
        note = {"name": relation["name"], "left": start, "right": cls, "left_rows": len(lefts), "steps": {}}
        for _, step in done.values():
            note["steps"][step] = note["steps"].get(step, 0) + 1
        # A left record that shares the sure facts with a record in the answer but found no place has to be mentioned.
        late = [world.through_link(cls, *f) for f in filters]
        records = [r for r in records if world.holds(cls, r, late) and not any(world.holds(cls, r, t) for t in never)]
        ours = {id(r) for r in records}
        close = [x for x in lefts if id(x) not in done and any(rules.related(world, relation, x, r) for r in records)]
        several = [x for x, fits, _ in unclear if any(id(r) in ours for r in fits)]
        note["several"] = [describe(world, start, x) if may_see(x) else "one you may not open" for x in several]
        note["none"] = [describe(world, start, x) if may_see(x) else "one you may not open" for x in close if x not in several]
    return records, linked, note


def seen_by(world, cls, rule_of):
    """May this person open a linked record? What it adds up to is theirs to know, the record itself may not be."""
    try:
        rule = rule_of(cls)
    except policy.Denied:
        return lambda record: False
    limit = [world.through_link(cls, *rule)] if rule else []
    return lambda record: world.holds(cls, record, limit)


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


def names_of(domain, cls):
    """The words that tell a person which record this is: the key, through its links, with names as written."""
    refs, out = domain.refs(cls), []
    key = domain.classes[cls]["identity"]["key"]
    for word in key or [*(w for w, k in domain.words(cls, 0).items() if k in ("date", "money")), *refs]:
        if word in refs:
            out += [f"{word}.{w}" for w in names_of(domain, refs[word])]
        else:
            derived = domain.field(cls, word).get("derived")
            out.append(derived["args"][0]["path"] if derived else word)
    return out


def describe(world, cls, record):
    out = []
    for word in names_of(world.domain, cls):
        value, kind = world.value(cls, record, word), world.domain.type_of(cls, word)
        if value is None:
            continue
        if kind == "period":
            out.append(f"{show(value[0])} to {show(value[1])}")
        else:
            out.append(f"no. ..{value}" if kind == "masked_ref" else show(value, record.get(f"{word}.currency")))
    return ", ".join(out)


# ---------- the answer ----------


def give(world, request, records, linked):
    cls, what = request["about"], request["measure"]
    if request["order_by"]:
        known = [r for r in records if world.value(cls, r, request["order_by"]) is not None]
        records = sorted(
            known, key=lambda r: world.value(cls, r, request["order_by"]), reverse=request["order"].startswith("largest")
        )
        if 0 < request["first"] < len(records):
            last = world.value(cls, records[request["first"] - 1], request["order_by"])  # equal ones share a place
            records = [
                r for n, r in enumerate(records) if n < request["first"] or world.value(cls, r, request["order_by"]) == last
            ]
    words = [w for w in dict.fromkeys([what, *request["show"], request["order_by"]]) if w]
    rows = [row(world, cls, r, words, linked) for r in records]
    state, asked = spoken(world.domain, request)
    if not rows:
        return {"rows": [], "status": "none"} | said(f"No {state}{plural(cls, 1)} found{asked}. {NOT_ZERO}")
    if request["give"] == "count":
        return {"rows": rows, "total": str(len(rows))} | said(f"{len(rows)} {state}{plural(cls, len(rows))}{asked}.")
    if request["give"] == "total":
        return {"rows": rows} | total(cls, what, rows, state, asked, writer(world.domain, cls, what))
    numbers = [w for w in request["show"] if world.domain.type_of(cls, w) in ask.NUMBERS] if len(rows) > 1 else []
    write = {w: writer(world.domain, cls, w) for w in numbers}
    sums = {w: t["total"] for w in numbers if "total" in (t := total(cls, w, rows, "", "", write[w]))}
    added = ", ".join(f"{title(w)} {write[w](Decimal(v), rows[0]['raw'][f'{w}#unit'])}" for w, v in sums.items())
    lines = [line for r in rows[:5] for line in in_words(r)]
    lines += [f"and {len(rows) - 5} more"] if len(rows) > 5 else []
    head, tail = f"{len(rows)} {state}{plural(cls, len(rows))}{asked}.", f"Together: {added}." if added else ""
    return {"rows": rows, "sums": sums} | said(head, lines, tail)


def in_words(r):
    """One record, and what the rule linked to it."""
    yield f"{r['name']}: {', '.join(f'{title(w)} {v}' for w, v in r['shown'].items())}"
    for x in r["linked"]:
        yield f"  {plural(x['class'], 1)}: {x['says']} ({x['because']})"


def said(head, lines=(), tail=""):
    """The answer in words. "short" is without the lines, for a page that shows the records in a table."""
    return {"text": "\n".join(filter(None, [head, *lines, tail])), "short": "\n".join(filter(None, [head, tail]))}


def row(world, cls, record, words, linked):
    shown, raw, either_way = {}, {}, {}
    for w in words:
        value, unit, write = world.value(cls, record, w), unit_of(world, cls, record, w), writer(world.domain, cls, w)
        raw[w], raw[f"{w}#unit"] = value, unit
        if value is None:
            shown[w] = "unknown"
        elif isinstance(value, tuple):
            shown[w] = f"{show(value[0])} to {show(value[1])}"
        else:
            shown[w] = write(value, unit)
        if w in record["#differs"]:
            either_way[w] = [{"value": str(v), "shown": write(v, unit), "from": place} for v, place in record["#differs"][w]]
            shown[w] = " or ".join(dict.fromkeys(e["shown"] for e in either_way[w]))
    return {
        "name": describe(world, cls, record),
        "shown": shown,
        "raw": raw,
        "either": either_way,
        "from": record["#from"],
        "linked": linked.get(id(record), []),
    }


def unit_of(world, cls, record, word):
    """The currency or unit of a number. What is left takes it from the amount it starts with."""
    domain = world.domain
    base = next(iter(rules.words_of(domain.metrics[word]["value"])), word) if word in domain.metrics else word
    kind = domain.type_of(cls, base)
    part = {"money": "currency", "decimal": "unit"}.get(kind)
    return world.value(cls, record, f"{base}.{part}") if part else None


def writer(domain, cls, word):
    """How a value of this word is written: ₹10.00 for money, 10 kg for a measured number."""
    money = domain.type_of(cls, word) == "money"

    def write(value, unit):
        return show(value, unit) if money or unit is None else f"{show(value)} {unit}"

    return write


def total(cls, what, rows, state, asked, write):
    """Adds up, but only when it can stand behind the sum."""
    disputed = [r for r in rows if what in r["either"]]
    unknown = [r for r in rows if r["raw"][what] is None]
    sure = [r for r in rows if what not in r["either"] and r["raw"][what] is not None]
    units = {r["raw"][f"{what}#unit"] for r in sure}
    add = lambda some: sum((r["raw"][what] for r in some), Decimal(0))  # noqa: E731
    about = f"{state}{plural(cls, 2)}{asked}"
    about = about[:1].upper() + about[1:]
    if len(units) > 1:
        sums = [write(add([r for r in sure if r["raw"][f"{what}#unit"] == u]), u) for u in sorted(units, key=str)]
        return {"status": "units"} | said(f"{about}: {title(what)} {', '.join(sums)}. These cannot be added up.")
    unit = next(iter(units), None)
    if disputed or unknown:
        lines = [
            f"{r['name']}: " + " or ".join(f"{e['shown']} ({where(e['from'])})" for e in r["either"][what]) for r in disputed
        ]
        lines += [f"{r['name']}: no {title(what)} known" for r in unknown]
        why = "the sources disagree on" if disputed else "there is no value for"
        rest = f"The other {len(sure)} {'comes' if len(sure) == 1 else 'come'} to {write(add(sure), unit)}." if sure else ""
        ways = [e["value"] for r in disputed for e in r["either"][what]]
        out = {"status": "conflict" if disputed else "unknown", "without": str(add(sure)), "conflict": ways}
        which = f"{len(lines)} of {len(rows)}" if len(rows) > 1 else "it"
        return out | said(f"{about}: no total {title(what)}, because {why} {which}.", lines, rest)
    some = [r for r in rows if r["raw"][what]]
    all_alike = len(some) in (0, len(rows))
    of, rest = (len(rows), "") if all_alike else (f"{len(some)} of {len(rows)}", ", the rest are zero")
    sentence = f"{about}: {title(what)} {write(add(rows), unit)} in total, from {of} {plural(cls, len(rows))}{rest}."
    return {"total": str(add(rows))} | said(sentence)


def both_note(records, cls):
    both = sum(len({p["source"] for p in r["#from"]}) > 1 for r in records)
    more = sum(len(r["#from"]) > len({p["source"] for p in r["#from"]}) for r in records)
    out = [f"{both} {plural(cls, both)} found in more than one source, counted once"] if both else []
    return out + ([f"{more} {plural(cls, more)} stored more than once in the same source, counted once"] if more else [])


def loose_ends(rule):
    """What the rule could not place. It may change the answer, so it is said."""
    if not rule:
        return []
    kind = lambda n: plural(rule["left"], n)  # noqa: E731
    out = [
        f"{len(x)} {kind(len(x))} {say}: {'; '.join(x[:3])}"
        for x, say in [(rule["several"], "could belong to several, so not counted"), (rule["none"], "found no match")]
        if x
    ]
    return out


def spoken(domain, request):
    """The filters of a request, for a person: ("late ", " for Some Company, due date before 24 Dec 2026")."""
    state, out = "", []
    for word, test, value in request["filters"]:
        name = title(word)
        if word in domain.terms_of(request["about"]):
            state += f"{'' if norm(value) == 'yes' else 'not '}{name} "
        elif test == "within":
            first, last = value
            out.append(f"{name} up to {show(last)}" if first.year < 1900 else f"{name} {show(first)} to {show(last)}")
        elif test == "is" and domain.type_of(request["about"], word) in ("string", "person_name", "enum"):
            out.append(str(value))
        else:
            out.append(f"{name} {'' if test == 'is' else test + ' '}{show(value)}")
    return state, f" for {', '.join(out)}" if out else ""


def title(word):
    """The last part of a word, to read: account.holder.full_name is "full name"."""
    return word.rpartition(".")[2].replace("_", " ")


def plural(cls, n):
    name = "".join(f" {c.lower()}" if c.isupper() else c for c in cls).strip()
    if n == 1:
        return name
    return name[:-1] + "ies" if name.endswith("y") and name[-2] not in "aeiou" else name + ("es" if name.endswith("s") else "s")


def where(place):
    return place.get("file") or f"{place['source']}, {place['table']} {place['row']}"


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


def out_of_reach(packs, world, behind):
    """What an answer cannot do without and cannot read now, in words. A wrong number would be worse than none.

    A word a rule compares has to be readable in every source that has it: a payment that cannot be seen would leave
    its bill open. What tells records apart as well, unless the whole source is down. For the rest one source is enough."""
    now = {s.id: s.m for s in world.sources if s.id not in world.lost}
    nowhere, not_everywhere, blind = {}, {}, set()
    for word, why in sorted(behind.items()):
        cls, _, single = word.partition(".")
        had = [id for (kind, id), p in packs.items() if kind == "document_model" and gives(p["body"], cls, single)]
        gone = [id for id in had if id not in now or not gives(now[id], cls, single)]
        name = title(single.partition(".")[0])
        if gone and why != {"shown"} and not any(gives(m, cls, single) for m in now.values()):
            nowhere.setdefault(cls, {})[name] = True
        elif gone and ("compared" in why or ("key" in why and any(id in now for id in gone))):
            not_everywhere.setdefault(cls, {})[name] = True
            blind |= set(gone)
    missing = " and ".join(f"{plural(cls, 2)} ({', '.join(names)})" for cls, names in (nowhere or not_everywhere).items())
    by = "no source" if nowhere else f"{', '.join(sorted(blind))} cannot"
    return missing and f"It needs {missing}, and {by} {'can give that' if nowhere else 'give all of it'} at the moment."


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
