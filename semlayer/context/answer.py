"""Answers a question. The model only turned it into words. From here on everything is code.

1. access   may this person read this, and which rows
2. read     live from the client's database, and from our own Postgres for documents
3. combine  the same thing in two sources is one record. If they disagree, both values are kept
4. rules    links, sums and terms the ontology defines
5. check    is there enough to answer? If not, the person hears what is missing and gets no answer
6. answer   a sentence written from the values, with the place each value came from
"""

import os
from decimal import Decimal

from semlayer import config
from semlayer.audit import receipts, steps
from semlayer.compare import apart
from semlayer.context import ask, ask_table, present, rules, settle, twice
from semlayer.context import completeness as enough
from semlayer.context.combine import Combine, Reader, Result
from semlayer.context.facts import World
from semlayer.context.gather import NotFound, WhichOne, gather, readable, seen_by, spelled_out
from semlayer.context.present import in_words, row, said
from semlayer.context.sources import open_sources
from semlayer.context.table import classes_of, gets
from semlayer.context.wording import plural, spoken, title, writer
from semlayer.governance import policy
from semlayer.knowledge.records import quotes
from semlayer.knowledge.store import system
from semlayer.packs import store
from semlayer.packs.domain import Domain
from semlayer.packs.envelope import fingerprint
from semlayer.packs.mapping import address, words_in
from semlayer.values import name_norm

ADMIN = {"name": "Admin", "role": "admin"}
NOT_ENOUGH = "There is not enough data to answer that."
NOT_THIS = "I cannot work that out."
UNLIKE = "I read the question more than once and came to different results, so I am not sure what you mean. It can mean:"
LEFT_OUT = {
    ask.NO_WORD: "Nothing here is about {}.",
    ask.MISREAD: "I read it as {}, and I am not sure that you mean that.",
    ask.UNTOUCHED: "I am not sure what you mean with {}.",
    ask.SECOND: "I answer one question at a time. Ask {} on its own.",
    ask.OTHER_SUM: "I can list, count, add up and find the largest or the latest, but not {}.",
}


def person(name):
    """A member of the workspace, or the admin."""
    return ADMIN if not name or name_norm(name) == "admin" else {"name": name, "role": "member"}


@steps.question
def answer(question, actor=ADMIN, way=None):
    """The whole way, from the question to the answer. Everything it used is in the result."""
    with system() as db:
        packs = store.installed(db)
    domain, today = Domain(packs[("domain", config.WORKSPACE["domain"])]), config.today()
    if (way or os.getenv("FLOW", "form")) == "query":
        return kept(question, actor, packs, by_query(question, domain, packs, actor, today))
    out, lacks = one_request(question, domain, packs, actor, today)
    if not out:
        both, tries = twice.agreed(
            lambda turn: with_a_table(question, domain, packs, actor, today, turn),
            lambda a, b: nobody_asked(question, domain, today, a, b),
        )
        out = both or unlike(tries)
        out["notes"] += less_sure(both, tries)
        out["request"] |= {"one_request_lacks": lacks, "readings": len(tries)}
    return kept(question, actor, packs, out)


def by_query(question, domain, packs, actor, today):
    """The other way to answer: the model writes a query in words of the ontology. See semlayer/query."""
    from semlayer.query import flow

    return flow.answer(question, domain, packs, actor, today)


def kept(question, actor, packs, out):
    """The answer with everything it leaned on, and a receipt for it."""
    out = {"question": question, "actor": actor} | out
    out["packs"] = {f"{kind} {id}@{p['version']}": fingerprint(p) for (kind, id), p in packs.items()}
    receipts.decision(out)
    return out


def one_request(question, domain, packs, actor, today):
    """(the answer, or None if one request does not hold the whole question, and what it lacks). It is tried first. Most
    questions need no more, and a table costs more time and can go wrong in more ways. It is read twice as well: if the two
    come to different results, the question was not as simple as it looked.

    TABLES=off stops after the one request, and TABLES=only never tries it. That is for comparing the ways."""
    ways, once = os.getenv("TABLES", "on"), os.getenv("READINGS") == "1"
    if ways == "only":
        return None, []
    read = lambda turn: ask.request(question, domain, today, actor, turn)  # noqa: E731
    work_out = lambda request: worked_out(domain, packs, request, None, actor, today)  # noqa: E731
    first, again = (read(0), None) if once or ways == "off" else twice.at_once(read)
    if ways == "off":
        return work_out(first), []
    lacks = [first["cannot"]] if "cannot" in first else [part for part, _ in first["left_out"]]
    if lacks := lacks or ask_table.lacks(question, domain, first, actor, today):
        return None, lacks
    out = work_out(first)
    if (
        once
        or twice.the_same(out, other := work_out(again))
        or twice.the_same(*(what_was_asked(o, first, again) for o in (out, other)))
    ):
        return out, []
    return None, ["a second reading came to something else"]


def what_was_asked(out, *requests):
    """A list, without the columns that are only an extra."""
    if any(r.get("give") != "list" for r in requests):
        return out
    asked = {w for r in requests for w in r["asked"]}
    fits = lambda word: word.partition("#")[0] in asked  # noqa: E731
    return out | {
        "rows": [r | {"raw": {"name": r["name"]} | {w: v for w, v in r["raw"].items() if fits(w)}} for r in out["rows"]]
    }


def nobody_asked(question, domain, today, a, b):
    """Two readings that found the same rows, with other numbers next to them. If the question asks for none of these, the
    rows are the answer, and what only one of the readings says is left out. None if it does."""
    more = apart(a, b)
    if not more or not any(more):
        return None
    says, columns = {}, dict.fromkeys(c for out, some in zip((a, b), more, strict=True) for c in some)
    for c in columns:
        about = [n.removeprefix(f"{c} is ") for out in (a, b) for n in out["notes"] if n.startswith(f"{c} is ")]
        says[c] = ", or ".join(dict.fromkeys(about))
    has = [w for w in a["rows"][0]["shown"] if w not in more[0]]
    if settle.Doubts(question, domain, today, None).asks_to_see(a["things"], has, says):
        return None
    return present.without(a, more[0])


def with_a_table(question, domain, packs, actor, today, turn):
    """Reads the question once, on its own, and works it out."""
    with steps.step("a reading", turn=turn + 1):
        table = ask_table.request(question, domain, today, actor, turn)
        if isinstance(table, dict):
            request, table = {"table": None} | table, None
        else:
            request = {"why": table.why, "about": None, "left_out": [], "table": gets(domain, table)}
        out = worked_out(domain, packs, request, table, actor, today)
        steps.note(status=out["status"], text=out["text"])
    return out


def worked_out(domain, packs, request, table, actor, today):
    out = {"request": ask.plain(request), "stopped_at": None, "stopped_because": None}
    out |= {"rows": [], "notes": [], "gaps": [], "sql": [], "places": []}
    if "cannot" in request:
        where = "pick words for a table" if "table" in request else "pick words"
        why = [f"{request['cannot'].rstrip('.')}."]
        if request.get("unclear"):  # that says nothing about the data
            return out | refused(where, why, "not understood", NOT_THIS, "cannot")
        return out | refused(where, why, ask.NO_WORD)
    if request["left_out"]:
        return out | not_covered(request["left_out"], "table" in request)
    try:
        return out | (work_table(domain, packs, table, actor, today) if table else work(domain, packs, request, actor, today))
    except policy.Denied as error:
        return out | {"status": "denied", "stopped_at": "access", "text": f"{str(error)[:1].upper()}{str(error)[1:]}."}


def unlike(tries):
    """No two readings came to the same result. The person hears how the question was read, and none of the numbers."""
    answered = [t for t in tries if t["status"] in twice.ANSWERED]
    out = {k: answered[0][k] for k in ("request", "gaps", "sql", "places")} | {"rows": [], "notes": []}
    whys = dict.fromkeys(t["request"]["why"] for t in answered)
    return out | refused("compare the readings", [UNLIKE, *whys], "read in several ways", NOT_THIS, "cannot")


def less_sure(both, tries):
    """Two of three readings came to this result. That is wrong more often than two of two, so the person hears what the
    other one made of the question."""
    if not both or both["status"] not in twice.ANSWERED or len(tries) < 3:
        return []
    other = next(t for t in tries if not twice.the_same(t, both))
    found = f"it took it another way: {other['request']['why']}" if other["status"] in twice.ANSWERED else "it found no answer"
    return [f"I am less sure of this one. I read the question three times, and one time {found}"]


def work(domain, packs, request, actor, today):
    cls = request["about"]
    rule_of = lambda c: policy.scope(packs[("governance", config.WORKSPACE["domain"])], domain, actor, c)  # noqa: E731
    with steps.step("access", who=actor["name"], about=cls):
        rule = [r] if (r := rule_of(cls)) else []  # refuses here, before any query is built
        scope = f"only what leads to {actor['name']}" if rule else "every row"
        steps.note(may_read=scope)
    own, terms, never = spelled_out(domain, cls, request["filters"], today)
    asked = [request["measure"], request["order_by"], *(f[0] for f in [*own, *terms]), *(f[0] for tests in never for f in tests)]
    asked, shown = ([w for w in dict.fromkeys(some) if w and w not in domain.terms_of(cls)] for some in (asked, request["show"]))
    words = list(dict.fromkeys([*asked, *shown]))
    receipts.fact_read(actor, "answer a question", cls, words, scope)
    sources, gaps = open_sources(domain, packs)
    world = World(domain, sources, whole=not any(g.get("unsigned") for g in gaps))
    out = {"status": "answered", "scope": scope, "places": places(domain, packs, cls, words), "rows": [], "notes": []}
    reasons, doubtful, where = [], [], "check"
    try:
        with steps.step("find the names", filters=own):
            filters = [(w, *readable(world, cls, w, test, v, rule_of, out["notes"])) for w, test, v in own]
        with steps.step("read and combine", about=cls, words=words):
            found = gather(world, cls, words, [*filters, *terms], rule, never, rule_of)
            steps.note(records=len(found.sure), in_doubt=len(found.maybe), rule=found.rule)
        with steps.step("check"):
            reasons, doubtful = conclude(world, packs, request, found, filters, terms, never, rule, gaps, today, rule_of, out)
            steps.note(missing=reasons)
        out["rule"] = found.rule
    except NotFound as error:
        reasons, doubtful, where = [str(error)], [], "find the names"
    except WhichOne as error:
        out |= {"status": "which", "stopped_at": "find the names"} | said(str(error))
    behind, metrics = leans_on(domain, cls, asked, shown), [w for w in words if w in domain.metrics]
    return finished(out, world, gaps, behind, metrics, reasons, doubtful, where)


def finished(out, world, gaps, behind, metrics, reasons, doubtful, where):
    """The last check, and everything about how the answer came about."""
    # A source that is down or a word nobody holds explains everything else, so it is the only thing said.
    if blind := enough.words(world, behind, metrics, gaps):
        reasons, doubtful, where = blind, [], "check"
    if reasons:
        for made in ("total", "sums"):
            out.pop(made, None)
        out |= refused(where, reasons) | {"rows": doubtful, "notes": []}
    out["gaps"] = [f"{s} could not be read ({why})" for s, why in world.lost.items()]
    out["gaps"] += [f"{word}: {n} value{'s' * (n > 1)} in {s} could not be read" for (s, word), n in world.unread.items()]
    out["gaps"] += [g["why"] for g in gaps if g.get("paused") in behind and not any(g["why"][1:] in r for r in reasons)]
    out["sql"] = [{**q, "params": [sorted(p) if isinstance(p, set) else p for p in q["params"]]} for q in world.log]
    cite(out["rows"])
    return out


def work_table(domain, packs, table, actor, today):
    """The same for a question that takes several requests: every number is worked out on its own, then they are put
    together. See combine.py."""
    rule_of = lambda c: policy.scope(packs[("governance", config.WORKSPACE["domain"])], domain, actor, c)  # noqa: E731
    classes = classes_of(table)
    with steps.step("access", who=actor["name"], about=classes):
        limits = [r for cls in classes if (r := rule_of(cls))]  # refuses here, before any query is built
        scope = f"only what leads to {actor['name']}" if limits else "every row"
        steps.note(may_read=scope)
    sources, gaps = open_sources(domain, packs)
    world = World(domain, sources, whole=not any(g.get("unsigned") for g in gaps))
    reader = Reader(world, packs, gaps, actor, today, rule_of)
    making, found, reasons, where = Combine(reader, table), Result(), [], "check"
    out = {"status": "answered", "scope": scope, "rows": [], "notes": []}
    try:
        with steps.step("find the names"):
            for part in [*table.rows, *table.numbers]:
                reader.find_names(part.of)
            reader.go_together(table)
        with steps.step("read and combine", about=classes, table=gets(domain, table)):
            found = making.run()
            steps.note(rows=len(found.lines))
        with steps.step("check"):
            reasons = found.reasons
            steps.note(missing=reasons)
        if not reasons:
            out["rows"] = present.table_rows(making, found)
            out |= present.table_text(domain, table, found, out["rows"])
            out["things"] = " and ".join(present.thing(r, 2) for r in table.rows)
            out["notes"] = present.table_notes(domain, making, found)
    except NotFound as error:
        reasons, where = [str(error)], "find the names"
    except WhichOne as error:
        out |= {"status": "which", "stopped_at": "find the names"} | said(str(error))
    behind, metrics, out["places"] = {}, [], []
    for cls, words in reader.used.items():
        asked, shown = ([w for w, needed in words.items() if needed == only] for only in (True, False))
        for word, why in leans_on(domain, cls, asked, shown).items():
            behind.setdefault(word, set()).update(why)
        metrics += [w for w in words if w in domain.metrics]
        out["places"] += places(domain, packs, cls, words)
    return finished(out, world, gaps, behind, metrics, reasons, [], where)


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


def refused(where, reasons, kind=None, first=NOT_ENOUGH, status="not_enough"):
    """No answer, the step that found that out, and why. Never a part of an answer: half a sum looks like a whole one."""
    return {"status": status, "stopped_at": where, "stopped_because": kind} | said("\n".join([first, *reasons]))


def not_covered(left_out, table=False):
    """The request does not hold the whole question, so its answer would be the answer to another question."""
    parts = {}
    for part, reason in left_out:
        parts.setdefault(reason, []).append(f'"{part}"')
    if ask.NO_WORD in parts:
        parts.pop(ask.MISREAD, None)  # it was taken for something else because there is no word for it
    reasons = [LEFT_OUT[reason].format(enough.listed(dict.fromkeys(names))) for reason, names in parts.items()]
    kind = next(iter(parts))
    where, kind = "pick words" if kind == ask.UNTOUCHED else "second look", "misread" if kind == ask.MISREAD else kind
    where = "second look at the table" if table else where
    if parts.keys() & {ask.NO_WORD, ask.MISREAD, ask.UNTOUCHED}:
        return refused(where, reasons, kind)
    return refused(where, reasons, kind, NOT_THIS, "cannot")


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
