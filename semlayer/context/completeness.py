"""Is there enough to answer? Runs after everything is read and before a word of the answer is written.

An answer is given only when everything it rests on is here and is certain:

1. words     some source gives every word it needs, and every source that holds one could be read
2. files     no new or held file may belong in it
3. records   for every record it is clear whether it belongs in it, and none may be counted twice
4. numbers   every number it uses is known, and the sources agree on it
5. order     an unknown number cannot change which one is the largest or the latest
6. time      nothing is missing before, between or after the records in the time asked for
7. leftovers no linked record points to one we do not have, such as a payment without its bill

If one of these fails, the person hears what is missing and gets no answer, not even a part of one.
Every check returns its reasons as sentences. An empty list means it found nothing wrong.
"""

from datetime import date, timedelta

from semlayer.context import rules
from semlayer.context.wording import describe, names_of, plural, some, title, where
from semlayer.packs.mapping import gives
from semlayer.values import norm, show

DAY = timedelta(days=1)
NAMED = 3  # how many records a reason names


# ---------- 1. words ----------


def words(world, behind, metrics, gaps):
    """A source that was never connected, one that is down, and a column that is gone all mean the same: we cannot know."""
    domain, now = world.domain, readable_now(world)
    signed = {s.id: s.whole for s in world.sources}
    why_paused = {(g["source"], g["paused"]): g["why"] for g in gaps if "paused" in g}
    needed = {w: why for w, why in behind.items() if why != {"shown"} and w.partition(".")[2] in vital(domain, w)}

    def sources(models, word):
        cls, _, single = word.partition(".")
        return [id for id, m in models.items() if gives(m, cls, single)]

    down, paused, nowhere = {}, [], {}
    for word, why in sorted(needed.items()):
        cls, _, single = word.partition(".")
        had, has = sources(signed, word), sources(now, word)
        if not had and why & {"asked", "key"}:
            nowhere.setdefault(cls, []).append(title(single.partition(".")[0]))
        for id in had:
            if id in world.lost:
                down.setdefault(id, set()).add(cls)
            elif id not in has and (why & {"compared", "key"} or not has):
                paused.append(why_paused.get((id, word), f"{id} no longer gives {word}"))
    for name in metrics:
        relation = domain.relations[rules.relation_of(domain.metrics[name]["value"])]
        if not can_apply(domain, signed, relation, name):
            for cls, side in zip((relation["from"], relation["to"]), rules.needed(relation), strict=True):
                missing = [title(w) for w in sorted(side) if not has_path(domain, signed, cls, w)]
                if missing:
                    nowhere.setdefault(cls, []).extend(missing)
    out = [
        f"{g['source']} is not connected yet, so nobody knows what it holds. Sign its mapping first."
        for g in gaps
        if "unsigned" in g
    ]
    out += [
        f"{id} could not be read just now, and it holds {listed(plural(c, 2) for c in sorted(all))}." for id, all in down.items()
    ]
    out += [f"{why[:1].upper()}{why[1:]}." for why in dict.fromkeys(paused)]
    for cls, missing in nowhere.items():
        known = any(r["class"] == cls for m in signed.values() for r in m["records"].values())
        what = f"the {listed(dict.fromkeys(missing))} of {a(cls)}" if known else f"any {plural(cls, 2)}"
        out.append(f"No source here has {what}.")
    return out


def vital(domain, word):
    """The single values a word cannot do without. A currency or a unit may be missing."""
    cls, _, single = word.partition(".")
    first = single.partition(".")[0]
    parts = domain.spell(cls, first)
    return parts if domain.type_of(cls, first) == "period" else parts[:1]


def has_path(domain, models, cls, path):
    """Does any source give this word, and every link on the way to it?"""
    first, _, rest = path.partition(".")
    if not all(any(gives(m, cls, s) for m in models.values()) for s in vital(domain, f"{cls}.{first}")):
        return False
    return has_path(domain, models, domain.refs(cls)[first], rest) if rest and first in domain.refs(cls) else True


def can_apply(domain, models, relation, metric=None):
    """Can this rule be used at all: one whole step, and the numbers that are added up?"""
    start, end = relation["from"], relation["to"]
    steps = [
        all(has_path(domain, models, start, c["from"]) and has_path(domain, models, end, c["to"]) for c in step["match"])
        for step in relation["match_steps"]
    ]
    if not any(steps):
        return False
    value = domain.metrics[metric]["value"] if metric else None
    return not value or (
        all(has_path(domain, models, end, w) for w in rules.words_of(value))
        and has_path(domain, models, start, rules.added_by(value))
    )


def readable_now(world):
    return {s.id: s.m for s in world.sources if s.id not in world.lost}


# ---------- 2. files ----------


def files(world, packs, classes, gaps, cls, filters, rule):
    """(reasons, remarks). A file nobody has read may belong in the answer, unless its page names someone or something else."""
    out, remarks = [], []
    for g in gaps:
        if "file" not in g:
            continue
        held = {r["class"] for r in packs[("document_model", g["source"])]["body"]["records"].values()}
        if not held & set(classes):
            continue
        others = names_others(world, cls, [*filters, *rule], g["text"])
        if not others:  # a member does not hear which file it is, it may not be theirs
            out.append(f"{'One file could not be used' if rule else g['why']}, and it may belong in this answer.")
        elif not rule:
            remarks.append(f"{g['why']}. It names {others}, so it changes nothing here")
    return list(dict.fromkeys(out)), remarks


def names_others(world, cls, filters, text):
    """The known names on a page, if none of them is what the question is about."""
    domain, page = world.domain, f" {norm(text)} "
    for word, op, value in filters:
        end, field = domain.end_of(cls, word)
        if field in domain.refs(end):  # what a person may see ends at a link
            end, field = domain.refs(end)[field], ""
        name = next((w for w in names_of(domain, end) if domain.type_of(end, w) in ("string", "person_name")), None)
        if end == cls or not name or "." in name:
            continue
        known = [r for r in world.load(end, [name, *([field] if field else [])]) if r.get(name)]
        spelled = lambda r: domain.spellings(end, domain.compared(end, name, r[name]))  # noqa: B023, E731
        named = [r for r in known if any(f" {s} " in page for s in spelled(r))]
        if named and all(world.judge(end, r, [(field, op, value)])[0] is False for r in named):
            return listed(sorted(r[name] for r in named))
    return ""


# ---------- 3. records ----------

UNCLEAR = {
    "unknown": "the {} is not known",
    "differs": "the sources disagree on the {}",
    "partly": "only a part of the {} is in the time asked for",
}


def records(world, cls, sure, maybe):
    """Records that may or may not belong, and records that may be the same as another one."""
    groups, out = {}, []
    for r, ((word, why), *_) in maybe:
        groups.setdefault(UNCLEAR[why].format(title(word)), []).append(r)
    for why, unsure in groups.items():
        out.append(f"It is unclear if {some(cls, unsure)} should be in it, because {why}: {called(world, cls, unsure)}.")
    key = world.domain.classes[cls]["identity"]["key"]
    nameless = [r for r in sure if key and not r["#identity"]]
    if nameless:
        missing = [title(w) for w in key if any(world.value(cls, r, w) is None for r in nameless)]
        why = f"the {listed(missing)} is not known" if missing else "a part of what identifies it is not known"
        out.append(f"{some(cls, nameless).capitalize()} may be counted twice, because {why}: {called(world, cls, nameless)}.")
    return out


# ---------- 4. numbers ----------


def numbers(cls, word, rows):
    """A value that is missing, or on which the sources disagree. Both values are shown, with the place they come from."""
    out, one = [], len(rows) == 1
    disputed = [r for r in rows if word in r["either"]]
    unknown = [r for r in rows if word not in r["either"] and r["raw"][word] is None]
    if disputed:
        ways = [f"{r['name']}: " + " or ".join(f"{e['shown']} ({where(e['from'])})" for e in r["either"][word]) for r in disputed]
        of = "" if one else f" for {len(disputed)} of {len(rows)} {plural(cls, 2)}"
        out.append(f"The sources disagree on the {title(word)}{of}. {cut(ways)}.")
    if unknown:
        of = rows[0]["name"] if one else f"{len(unknown)} of {len(rows)} {plural(cls, 2)}: {cut(r['name'] for r in unknown)}"
        out.append(f"The {title(word)} is not known for {of}.")
    return out


def unsure(rows, word):
    """The rows whose value is missing or in dispute."""
    return [r for r in rows if word in r["either"] or r["raw"][word] is None]


# ---------- 5. order ----------


def order(world, cls, found, request):
    """(the records in order, reasons). Equal ones share a place. Unknown ones come last when all are listed."""
    word, first, largest = request["order_by"], request["first"], request["order"].startswith("largest")
    said = {id(r): [v for v, _ in world.differs(cls, r, word)] or [world.value(cls, r, word)] for r in found}
    known = [r for r in found if None not in said[id(r)]]
    ranked = sorted(known, key=lambda r: said[id(r)][0], reverse=largest)
    if not first:
        return ranked + [r for r in found if None in said[id(r)]], []

    def beats(x, y, best):
        """Could x come before y? With best, x is taken at its best and y at its worst."""
        if None in said[id(x)] or None in said[id(y)]:
            return best
        x, y = said[id(x)], said[id(y)]
        if largest:
            return max(x) > min(y) if best else min(x) > max(y)
        return min(x) < max(y) if best else max(x) < min(y)

    def winners(best):
        return [r for r in found if sum(beats(x, r, best) for x in found if x is not r) < first]

    surely, maybe = winners(best=True), winners(best=False)
    if len(surely) == len(maybe):
        return [r for r in ranked if any(r is s for s in surely)], []
    open_ones = [r for r in maybe if len(set(said[id(r)])) > 1 or None in said[id(r)]]
    why = "is not known" if any(None in said[id(r)] for r in open_ones) else "is in dispute"
    return ranked, [f"The {title(word)} {why} for {some(cls, open_ones)} that could come first: {called(world, cls, open_ones)}."]


# ---------- 6. time ----------


def time(world, cls, filters, who, rule, today):
    """Is the time asked for covered by the records that are here?

    A bill covers a period, so a missing one leaves a hole in its account. Without a first day the check starts at the
    first bill, and it ends with the one that should be here by now. A payment covers no period: the list of them is
    complete from its first one on, and nobody can tell what came before."""
    domain, key = world.domain, world.domain.classes[cls]["identity"]["key"]
    kinds = domain.words(cls, 0)
    spans = [(word, *span(op, value)) for word, op, value in filters if kinds.get(word) in ("date", "period")]
    period = next((w for w in key if kinds.get(w) == "period"), None)
    if not period:
        return [s for word, first, _ in spans if first and not key for s in starts(world, cls, word, first)]
    due = next((w for w, kind in kinds.items() if kind == "date"), None)
    accounts, holes = {}, {}
    for r in world.load(cls, [*names_of(domain, cls), *([due] if due else [])], who, rule):
        if r.get(f"{period}.start") and r.get(f"{period}.end"):
            accounts.setdefault(tuple(r.get(w) for w in key if w != period), []).append(r)
    for same in accounts.values():
        same.sort(key=lambda r: (r[f"{period}.start"], r[f"{period}.end"]))
        line = [(r[f"{period}.start"], r[f"{period}.end"], (r.get(due) if due else None) or r[f"{period}.end"]) for r in same]
        for word, first, last in spans or [(due, None, None)]:
            for hole in missing(line, first, last, today, word == period):
                holes.setdefault(hole, []).append(account(world, cls, same[0], period))
    return [f"There is no {plural(cls, 1)} {hole} here for {cut(dict.fromkeys(names))}." for hole, names in holes.items()]


def span(op, value):
    """The first and the last day of a time filter, None where it is open."""
    if op == "within":
        return value[0] if value[0].year >= 1900 else None, value[1] if value[1].year < 9000 else None
    return (value + DAY, None) if op == "after" else (None, value - DAY)


def missing(line, first, last, today, by_period):
    """The stretches one account has no record for. line: (first day, last day, due date) of each, in order.

    Asked by period, a hole is where no period lies. Asked by due date, it is where a missing one would have been due:
    one period before the first, between the two around a hole, and one period after the last."""
    start, end, due = line[0]
    out, step = [], end - start + DAY
    if first and first <= (start - DAY if by_period else due - step):
        out.append(f"before {show(start)}")
    reached, reached_due = end, due
    for s, e, d in line[1:]:
        if s > reached + DAY:
            hole = (reached + DAY, s - DAY) if by_period else (reached_due + step, d - (e - s + DAY))
            if hole[0] <= (last or date.max) and hole[1] >= (first or date.min):
                out.append(f"between {show(reached + DAY)} and {show(s - DAY)}")
        if e >= reached:
            reached, reached_due, step = e, d, e - s + DAY
    # Up to a day: the next period starts right after the last one. So far: the next one is only missed once it is due.
    following = reached + DAY if by_period and last else reached_due + step
    if following <= min(last or today, today):
        out.append(f"after {show(reached)}")
    return out


def starts(world, cls, word, first):
    """Where the list of a source begins, if that is after the first day asked for."""
    begins = {}
    for r in world.load(cls, [word]):
        for place in r["#from"] if r.get(word) else []:
            begins[place["source"]] = min(r[word], begins.get(place["source"], date.max))
    return [f"The {plural(cls, 2)} in {source} only start on {show(day)}." for source, day in begins.items() if day > first]


def account(world, cls, record, period):
    """What a series of records belongs to, such as one account."""
    refs = world.domain.refs(cls)
    ends = [(refs[w], record.get(w)) for w in world.domain.classes[cls]["identity"]["key"] if w != period and w in refs]
    return ", ".join(describe(world, to, r) for to, id in ends if (r := world.known.get(to, {}).get(id))) or "it"


# ---------- 7. leftovers ----------


def leftovers(world, cls, scope, placed, filters, may_see):
    """A payment that fits no bill says that a bill is missing. One that fits several leaves all of them open."""
    out, ours = [], {r["#identity"] for r in scope} - {None}
    for relation in world.domain.relations.values():
        if relation["to"] != cls or not relation.get("match_steps") or not ours:
            continue
        if relation["name"] not in placed and not can_apply(world.domain, readable_now(world), relation):
            continue
        lefts, rights, done, unclear = placed.get(relation["name"]) or rules.place(world, relation, filters)
        start, near = relation["from"], [r for r in rights if r["#identity"] in ours]
        several = [x for x, fits, _ in unclear if any(r["#identity"] in ours for r in fits)]
        tied = {id(x) for x, *_ in unclear}
        alone = [x for x in lefts if id(x) not in done and id(x) not in tied and rules.close(world, relation, x, near)]
        see = may_see(start)
        say = lambda xs: cut(describe(world, start, x) if see(x) else "one you may not open" for x in xs)  # noqa: B023, E731
        if several:
            out.append(f"{some(start, several).capitalize()} could belong to more than one {plural(cls, 1)}: {say(several)}.")
        if alone:
            fits = "fits" if len(alone) == 1 else "fit"
            out.append(
                f"{some(start, alone).capitalize()} {fits} no {plural(cls, 1)} here, so {a(cls)} may be missing: {say(alone)}."
            )
    return out


# ---------- none ----------


def only_live(world, cls):
    """Do these records come from nothing but databases? Then those that are not there do not exist. Not if the ontology
    knows documents that hold such records as well: there may be one that nobody has read."""
    domain, sources = world.domain, [s for s in world.sources if any(r["class"] == cls for r in s.m["records"].values())]
    on_paper = [kind["class"] for kind in domain.pack["body"].get("document_kinds", {}).values()]
    for kind in on_paper:  # and what it is linked to stands on the same page
        on_paper += [to for to in domain.refs(kind).values() if to not in on_paper]
    return world.whole and bool(sources) and all(s.live for s in sources) and cls not in on_paper


def none_for_sure(world, cls, subject, state, rule):
    """Nothing passed. "None" is an answer only if the records it was looked for in are here: how it was made sure, or None.

    subject  who, what and when. If nothing is known about that, nobody can say none
    state    the rest, such as late or paid by card: it can be false for every record we have"""
    domain, key = world.domain, world.domain.classes[cls]["identity"]["key"]
    if state:
        seen = world.load(cls, names_of(domain, cls), subject, rule)
        return (
            f"All {some(cls, seen)} it could be were checked."
            if len(seen) > 1
            else "The only one it could be was checked."
            if seen
            else None
        )
    times = [f for f in subject if domain.type_of(cls, f[0]) == "date"]
    if only_live(world, cls) and not any(domain.type_of(cls, f[0]) == "period" for f in subject):
        here = world.load(cls, [w for w, *_ in times], [], rule)  # it is all there, only not from before its first day
        begins = [
            (span(op, value)[0], min((d for r in here if (d := world.value(cls, r, w))), default=None)) for w, op, value in times
        ]
        sure = here and all(begin is None or day and day <= begin for begin, day in begins)
        return f"All {some(cls, here)} were checked." if sure else None
    if key:
        return None
    apart = [f for f in subject if f not in times]
    if all(world.load(cls, [], [f], rule) for f in apart) and world.load(cls, [], [], rule):
        return f"The {plural(cls, 2)} here were all checked."
    return None


# ---------- an answer, and what is good to know next to it ----------


def beside(world, cls, request, found, rows, filters):
    """How far the records reach if no time was asked for, and what a list lacks."""
    out = [reason for w in request.get("asked", request["show"][:1]) if unsure(rows, w) for reason in numbers(cls, w, rows)]
    key, kinds = world.domain.classes[cls]["identity"]["key"], world.domain.words(cls, 0)
    timed = any(kinds.get(w) in ("date", "period") for w, *_ in filters)
    over_all = request["give"] != "list" or request["order_by"]  # a sum, a number of records, the largest, the latest
    whole = over_all and request["measure"] not in world.domain.metrics and not timed
    word = next((w for w, kind in kinds.items() if kind == "period" and w in key or kind == "date" and not key), None)
    if whole and word and not any(w in world.domain.terms_of(cls) for w, *_ in request["filters"]):
        days = [d for r in found.sure for d in world.ends(cls, r, word) if d]
        out.append(f"This covers the {plural(cls, 2)} that are here, from {show(min(days))} to {show(max(days))}")
    return out


# ---------- wording ----------


def called(world, cls, records):
    """Records by name. One without any known part of its name is called by its place in the source."""
    return cut(describe(world, cls, r) or where(r["#from"][0]) for r in records)


def cut(names):
    names = list(names)
    return "; ".join(names[:NAMED]) + (f" and {len(names) - NAMED} more" if len(names) > NAMED else "")


def listed(names):
    *most, last = names
    return f"{', '.join(most)} and {last}" if most else last


def a(cls):
    name = plural(cls, 1)
    return f"{'an' if name[0] in 'aeiou' else 'a'} {name}"
