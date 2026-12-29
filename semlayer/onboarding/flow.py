"""The same way in for every source: read it, Name, Link, Compare, Review, Check, Sign.

The model helps at Name, Link and Compare. A person answers at Review. Code does the rest.
"""

import json
import re
from uuid import uuid4

from semlayer import config
from semlayer.audit.steps import connecting, note, step
from semlayer.connectors import connect
from semlayer.context.facts import World
from semlayer.context.rules import needed, settle
from semlayer.context.sources import live, open_sources
from semlayer.governance.policy import tighter
from semlayer.knowledge import records
from semlayer.onboarding import suggest
from semlayer.onboarding.build import Problem, build, by_id, labels, mapping_from_labels, pick, picks
from semlayer.packs import mapping, store
from semlayer.packs.domain import Domain
from semlayer.packs.envelope import fingerprint, satisfied
from semlayer.readers.bind import as_records, read
from semlayer.values import TYPES, last4_sql, norm, parse, show, snake

DAYS = (3, 7, 14, 30, 45, 60, 90, 180, 365)  # how far apart two dates may be


@connecting("read the source")
def start(name):
    """Connect and read: the tables and up to 1,000 rows each, or the pages and the labels printed on them."""
    connector, w = connect(name), config.WORKSPACE
    about = {
        "domain": w["domain"],
        "publisher": w["publisher"],
        "locale": w["locale"],
        "engine": connector.engine,
        "trust": connector.trust,
    }
    profile = connector.profile()
    note(tables={t: a["rows"] for t, a in profile.get("tables", {}).items()}, layouts=len(profile.get("layouts", [])))
    return {
        "id": str(uuid4()),
        "source": name,
        "connector": connector.connector,
        "about": about,
        "profile": profile,
        "decisions": [],
        "answers": {},
        "by": {},
    }


@connecting("suggest")
def suggestions(record, installed, say=lambda text: None):
    """Name, Link and Compare. Fills record["decisions"]."""
    (from_tables if record["connector"] == "database" else from_labels)(record, installed, say)
    note(suggestions=len(record["decisions"]), to_look_at=[d["about"] for d in record["decisions"] if not d["ok"]])
    return record


# ---------- a first source ----------


def from_tables(record, installed, say):
    connector, profile, locale = connect(record["source"]), record["profile"], record["about"]["locale"]
    say("Name: what is one row of each table, and what does each column say")
    with step("name"):
        tables = suggest.name_tables(profile)
        columns = suggest.name_columns(profile, tables, locale)
        suggest.join_ends(connector, columns, locale)
        suggest.demote_links(connector, profile, tables, columns)
        suggest.own_words(columns)
        record["decisions"] = [*tables, *columns]
        note(found={d["about"]: d["suggested"] for d in record["decisions"]})
    say("Link: which column points where, what makes each thing unique, and links no column holds")
    with step("link"):
        links = suggest.link_columns(profile, tables, columns)
        record["decisions"] += links
        unique = keys(record, connector)
        record["decisions"] += unique
        record["decisions"].append(rule(record, connector))
        note(found={d["about"]: [d["suggested"], d["proof"]] for d in [*links, *unique, record["decisions"][-1]]})
    say("Compare: this is the first source, there is nothing to compare it with")
    record["decisions"].append(
        suggest.decision(
            "access",
            "access",
            "who may see what",
            "own",
            "the tighter choice",
            "a member sees what leads to them, an admin sees everything",
            options=["own", "all"],
        )
    )


def keys(record, connector):
    """What makes each thing the same one in another source."""
    draft = Domain(build(record | {"decisions": [*record["decisions"], suggest.decision("access", "access", "", "own")]}, {})[0])
    tables, candidates, where = record["profile"]["tables"], {}, {}
    for d in record["decisions"]:
        if not d["id"].startswith("table:") or not d["suggested"]:
            continue
        table, cls = d["about"], d["suggested"]["class"]
        words = {}
        for c in record["decisions"]:
            if (
                c["id"].startswith(f"column:{table}.")
                and c["suggested"]["role"] in ("fact", "link")
                and c["suggested"].get("part") in (None, "start")
            ):
                words[c["suggested"]["word"]] = (c["about"].split(".")[1], c["suggested"].get("type"))
        rows = [
            {w: parse("masked_ref", r[col], {}).get("") if kind == "masked_ref" else r[col] for w, (col, kind) in words.items()}
            for r in connector.sample(table)
        ]
        candidates[cls] = suggest.unique_keys(rows, list(words), [w for w in words if w in draft.refs(cls)])
        where[cls] = (table, words)
    out = []
    for cls, r in suggest.pick_keys(draft, candidates).items():
        table, words = where[cls]
        key = [] if r["key"] == suggest.NONE else r["key"].split(" + ")
        proof = "two equal rows stay two"
        if key:
            columns = [last4_sql(words[w][0]) if words[w][1] == "masked_ref" else words[w][0] for w in key]
            rows, different, empty = connector.different(table, columns)
            proof = f"different on {different} of {rows} rows, empty on {empty}"
        out.append(
            suggest.decision(
                f"key:{cls}",
                "link",
                cls,
                key,
                r["why"],
                proof,
                not key or different == rows and not empty,
                options=[list(k) for k in candidates[cls]],
                table=table,
                rows=tables[table]["rows"],
            )
        )
    return out


def rule(record, connector):
    """A link no column holds, such as what fulfils what. The model names the facts, code tries them on every row."""
    draft = record | {"decisions": [*record["decisions"], suggest.decision("access", "access", "", "own")]}
    pack, m, _ = build(draft, {})
    domain = Domain(pack)
    world = World(domain, [live(connector, m)[0]])
    samples = {}
    for cls in domain.classes:
        words = [w for w in domain.words(cls) if not domain.type_of(cls, w) == "masked_ref"]
        rows = world.load(cls, words)[:2]
        samples[cls] = " / ".join(
            ", ".join(f"{w}={text_of(world, cls, r, w)}" for w in words if world.value(cls, r, w) is not None) for r in rows
        )
    filled = {}
    for d in record["decisions"]:
        if d["id"].startswith("column:") and d["suggested"].get("word"):
            table, column = d["about"].split(".")
            about = record["profile"]["tables"][table]
            if about["columns"][column]["filled"] < about["looked_at"]:
                cls = next(t["suggested"]["class"] for t in record["decisions"] if t["id"] == f"table:{table}")
                filled[cls, d["suggested"]["word"]] = f"{about['columns'][column]['filled']} of {about['looked_at']} rows"
    r = suggest.link_facts(domain, samples, filled)
    fact, trouble = clean(domain, r)
    if not fact:
        return suggest.decision("rule:main", "link", "main", None, r["why"], trouble, False)
    agree = sort_facts(world, fact)
    counts = try_rule(draft, fact | {"others_can": True, "in_parts": True}, connector)
    fact["others_can"] = bool(counts["steps"].get("the same amount, from someone else"))
    said = ", ".join(f"{n} because {step}" for step, n in counts["steps"].items()) or "nothing matched"
    proof = f"{sum(counts['steps'].values())} of {counts['rows']} rows of {fact['left']} found their {fact['right']}: {said}. {counts['unclear']} fit several, {counts['none']} fit none. {agree}"
    return suggest.decision("rule:main", "link", "main", fact, r["why"], proof, bool(counts["steps"]), counts=counts)


def sort_facts(world, fact):
    """What the model cannot know and code can count: which facts always agree, and how close the two dates are.

    Looks at pairs with the same amount. The one that is closest in time is most likely the right one."""
    left, right = fact["left"], fact["right"]
    side = lambda path: path.split(".", 1)[1]  # noqa: E731
    pairs, amount = fact.pop("agree"), fact["amount"]
    dates = (fact["left_date"], fact["right_date"])
    if not amount or not all(dates):
        fact |= {"always": pairs, "usually": [], "days": 0}
        return "There is no amount with a date to test the facts on."
    words = {s: [side(p[s]) for p in [*pairs, amount]] + [side(d)] for s, d in zip(("left", "right"), dates, strict=True)}
    lefts, rights = world.load(left, words["left"]), world.load(right, words["right"])
    paid, asked, ours, theirs = side(amount["left"]), side(amount["right"]), side(dates[0]), side(dates[1])
    closest = []
    for a in lefts:
        near = [
            (abs((world.value(left, a, ours) - world.value(right, b, theirs)).days), n)
            for n, b in enumerate(rights)
            if world.value(left, a, paid) == world.value(right, b, asked)
            and None not in (world.value(left, a, ours), world.value(right, b, theirs))
        ]
        if near:
            closest.append((*min(near), a))
    gaps = sorted(gap for gap, _, _ in closest)
    if not gaps:
        fact |= {"always": pairs, "usually": [], "days": DAYS[2]}
        return "No two amounts are the same, so there is nothing to count."
    # Twice what is normal for three out of four pairs. The rest may be wrong pairs, and a wrong match is worse than none.
    normal = gaps[(3 * len(gaps) - 1) // 4]
    fact["days"] = next((d for d in DAYS if d >= 2 * normal), DAYS[-1])
    good = [(rights[n], a) for gap, n, a in closest if gap <= fact["days"]]
    same = [
        sum(world.compared_value(left, a, side(p["left"])) == world.compared_value(right, b, side(p["right"])) for b, a in good)
        for p in pairs
    ]
    fact["always"] = [p for p, n in zip(pairs, same, strict=True) if n == len(good)]
    fact["usually"] = [p for p, n in zip(pairs, same, strict=True) if len(good) > n >= len(good) / 2]
    counted = ", ".join(f"{side(p['left']).replace('.', ' ')} on {n}" for p, n in zip(pairs, same, strict=True))
    far = [g for g in gaps if g > fact["days"]]
    apart = f"Three out of four are at most {normal} days apart, so {fact['days']} are allowed" + (
        f" ({len(far)} are further, up to {far[-1]})" if far else ""
    )
    return f"Of {len(good)} pairs with the same amount and the closest date these agree: {counted}. {apart}."


def text_of(world, cls, record, word):
    value = world.value(cls, record, word)
    if world.domain.type_of(cls, word) == "period":
        return " to ".join(show(v) for v in value)
    return show(value, record.get(f"{word}.currency"))


def clean(domain, r):
    """Keeps the pairs that can really be compared. Swaps a pair that was given the wrong way round."""
    left, right = r["left"], r["right"]
    if left == right:
        return None, "both sides are the same class"

    def pair(p):
        a, b = p["left"], p["right"]
        if a.startswith(f"{right}.") and b.startswith(f"{left}."):
            a, b = b, a
        if not (a.startswith(f"{left}.") and b.startswith(f"{right}.")):
            return None
        kinds = [domain.type_of(*x.split(".", 1)) for x in (a, b)]
        if kinds[0] != kinds[1] or None in kinds:
            return None
        if kinds[0] == "link" and end_class(domain, a) != end_class(domain, b):
            return None
        return {"left": a, "right": b}

    reference, amount = pair(r["reference"]), pair(r["amount"])
    agree = []
    for p in (whole(domain, p) for x in r["agree"] if (p := pair(x)) and p not in (reference, amount)):
        agree += [] if p in agree else [p]
    # A word that comes through a link says nothing new once the link itself is compared.
    agree = [
        p
        for p in agree
        if not any(p != q and p["left"].startswith(q["left"] + ".") and p["right"].startswith(q["right"] + ".") for q in agree)
    ]
    dates = pair({"left": r["left_date"], "right": r["right_date"]})
    if not agree or not (amount or reference):
        return None, "nothing that has to agree, or neither a number nor an amount to compare"
    return {
        "left": left,
        "right": right,
        "name": norm(r["name"]).replace(" ", "_").upper(),
        "reference": reference,
        "agree": agree,
        "amount": amount,
        "left_date": dates["left"] if dates else None,
        "right_date": dates["right"] if dates else None,
        "in_parts": r["in_parts"],
        "others_can": False,
        "what_is_left": norm(r["what_is_left"]).replace(" ", "_") if amount else None,
        "meaning": r["meaning"],
        "open_word": snake(r["open_word"]) if amount else "",
        "late_word": snake(r["late_word"]) if amount and dates else "",
    }, ""


def whole(domain, p):
    """The same vendor name on both sides is the same vendor: compare the thing, not its name."""
    ends = [domain.end_of(*p[s].split(".", 1)) for s in ("left", "right")]
    if (
        ends[0] == ends[1]
        and p["left"].count(".") > 1
        and p["right"].count(".") > 1
        and domain.key_words(ends[0][0]) == [ends[0][1]]
    ):
        return {s: p[s].rpartition(".")[0] for s in ("left", "right")}
    return p


def end_class(domain, path):
    cls, *refs = path.split(".")
    for ref in refs:
        cls = domain.refs(cls)[ref]
    return cls


def try_rule(record, fact, connector):
    """Runs the rule on every row and counts what each step settles."""
    trial = record | {"decisions": [*record["decisions"], suggest.decision("rule:main", "link", "main", fact)]}
    pack, m, _ = build(trial, {})
    domain = Domain(pack)
    relation = domain.relations[fact["name"]]
    world = World(domain, [live(connector, m)[0]])
    left_words, right_words = needed(relation)
    lefts, rights = world.load(relation["from"], left_words), world.load(relation["to"], right_words)
    done, unclear = settle(world, relation, lefts, rights)
    steps = {}
    for _, by in done.values():
        steps[by] = steps.get(by, 0) + 1
    return {"rows": len(lefts), "steps": steps, "unclear": len(unclear), "none": len(lefts) - len(done) - len(unclear)}


# ---------- a second source ----------


def from_labels(record, installed, say):
    domain, locale = Domain(installed[("domain", record["about"]["domain"])]), record["about"]["locale"]
    say("Name: what is one document, and which word does each printed label mean")
    with step("name"):
        document = suggest.document_class(domain, record["profile"])
        record["decisions"] = [document]
        if document["suggested"]:
            record["decisions"] += suggest.name_labels(domain, record["profile"], document["suggested"], locale)
        note(found={d["about"]: d["suggested"] for d in record["decisions"]})
    if not document["suggested"]:
        return
    say("Link: the ontology already says how the things on one page belong together")
    say("Compare: other spellings of names we know, and documents the other source also has")
    with step("compare"):
        sources, _ = open_sources(domain, {k: v for k, v in installed.items() if k[1] != record["source"]})
        before = len(record["decisions"])
        record["decisions"] += names(record, domain, World(domain, sources), document["suggested"])
        record["decisions"] += printed_key(record, domain, World(domain, sources), document["suggested"])
        record["decisions"].append(overlap(record, installed, document["suggested"], sources))
        note(found={d["about"]: [d["suggested"], d["proof"]] for d in record["decisions"][before:]})


def names(record, domain, world, root):
    """Names on the pages that no other source writes that way."""
    out = []
    for d in labels(record):
        word = pick(record, d)["word"]
        if not word or pick(record, d).get("new"):
            continue
        cls, field = domain.end_of(root, word)
        if not any(
            f.get("derived", {}).get("fn", "").startswith("alias_canonical") and f["derived"]["args"][0]["path"] == field
            for f in domain.classes[cls]["fields"].values()
        ):
            continue
        layout = next(x for x in record["profile"]["layouts"] if x["title"] == d["layout"])
        for name in dict.fromkeys(layout["labels"][d["label"]]["samples"]):
            out.append((cls, field, name))
    found = []
    for cls in dict.fromkeys(c for c, _, _ in out):
        field = next(f for c, f, _ in out if c == cls)
        known = [r[field] for r in world.load(cls, [field])]
        new = [n for c, _, n in out if c == cls and domain.canonical(cls, n) not in {domain.canonical(cls, k) for k in known}]
        if new and known:
            proof = shared_numbers(record, domain, world, cls, field, root)
            for name, r in suggest.same_names(known, new, proof).items():
                same = None if r["same_as"] == suggest.NONE else r["same_as"]
                found.append(
                    suggest.decision(
                        f"same:{name}",
                        "compare",
                        name,
                        same,
                        r["why"],
                        proof.get(name, "nothing else ties the two together"),
                        **{"class": cls, "options": known},
                    )
                )
    return found


def printed_key(record, domain, world, root):
    """The key of a thing has to be on the pages as well. If it is not, offer the ones that work in both sources."""
    spec, have = domain.classes[root], []
    for reasons, on_page in pages(record, domain, root).values():
        page = next((r for i, r in on_page.values() if set(r) & set(domain.refs(root))), {}) if not reasons or on_page else {}
        have.append(
            {
                w
                for w in [*spec["fields"], *domain.refs(root)]
                if page.get(w if w in domain.refs(root) else domain.spell(root, w)[0]) is not None
            }
        )
    always = set.intersection(*have)
    missing = [
        w
        for w in spec["identity"]["key"]
        if (domain.field(root, w).get("derived") or {"args": [{"path": w}]})["args"][0]["path"] not in always
    ]
    if not missing:
        return []
    words = [w for w in [*domain.refs(root), *spec["fields"]] if w in always]
    raw = world.read(root, [s for w in words for s in ([w] if w in domain.refs(root) else domain.spell(root, w))], [])
    rows = [{w: r.get(w if w in domain.refs(root) else domain.spell(root, w)[0]) for w in words} for r in raw]
    options = suggest.unique_keys(rows, words, list(domain.refs(root)))
    r = suggest.pick_keys(domain, {root: options})[root]
    lost = ", ".join(w.replace("_", " ") for w in missing)
    proof = f"the key so far is {' + '.join(spec['identity']['key'])}, but {sum(not set(missing) <= h for h in have)} of {len(have)} pages print no {lost}. This one is on every page, and different on all {len(rows)} rows of the other source"
    return [
        suggest.decision(
            f"key:{root}", "compare", root, r["key"].split(" + "), r["why"], proof, options=[list(k) for k in options]
        )
    ]


def shared_numbers(record, domain, world, cls, field, root):
    """Hard evidence that two names are one thing: both have the same number under them, such as a customer number."""
    owner, ref = next(
        (
            (c, r)
            for c, s in domain.classes.items()
            for r in s["identity"]["key"]
            if domain.refs(c).get(r) == cls and len(s["identity"]["key"]) > 1
        ),
        (None, None),
    )
    if not owner:
        return {}
    at = 1 + domain.classes[owner]["identity"]["key"].index(ref)

    def number(identity):
        return ", ".join(str(p) for n, p in enumerate(identity) if n not in (0, at))

    theirs = {
        number(r["#identity"]): world.value(owner, r, f"{ref}.{field}")
        for r in world.load(owner, [f"{ref}.{field}"])
        if r["#identity"]
    }
    out = {}
    for _, on_page in pages(record, domain, root).values():
        mine = next((i for i, _ in on_page.values() if i and i[0] == owner), None)
        name = next((r[field] for i, r in on_page.values() if i and i[0] == cls and field in r), None)
        if mine and number(mine) in theirs:
            out[name] = f"{owner} {number(mine)} is under {theirs[number(mine)]} in the other source"
    return out


def pages(record, domain, root, pack=None):
    """Every file read with the draft mapping, in memory only: {file: (reasons to hold, records)}."""
    connector = connect(record["source"])
    m = (pack or mapping_from_labels(record, domain.pack, record["about"]))["body"]
    out = {}
    for path in connector.files():
        found, reasons, _ = read(path, m, domain)
        out[path.name] = (reasons, as_records(found, m, domain) if found else {})
    return out


def overlap(record, installed, root, sources):
    """Which documents does the other source also have, and do they agree?"""
    draft = record | {"decisions": [*record["decisions"], suggest.decision("merge", "compare", root, "count once")]}
    packs = {(p["kind"], p["id"]): p for p in build(draft, installed)}
    domain = Domain(packs.get(("domain", record["about"]["domain"])) or installed[("domain", record["about"]["domain"])])
    found = pages(record, domain, root, packs[("document_model", record["source"])])
    raw = []
    for name, (_, on_page) in found.items():
        identity, values = next(((i, r) for i, r in on_page.values() if i and i[0] == root), (None, None))
        if identity:
            raw.append(
                {
                    "#identity": identity,
                    "#place": {"source": record["source"], "file": name},
                    "#trust": record["about"]["trust"],
                    **values,
                }
            )
    world = World(domain, sources)
    words = [w for w in domain.classes[root]["fields"] if "derived" not in domain.field(root, w)]
    theirs = world.read(root, [s for w in words for s in domain.spell(root, w)] + list(domain.refs(root)), [])
    both = [r for r in world.combine(root, [*theirs, *raw]) if len({p["source"] for p in r["#from"]}) > 1]
    differ = [
        {"word": w, "values": [[show(v, r.get(f"{w}.currency")), p] for v, p in said]}
        for r in both
        for w, said in r["#differs"].items()
    ]
    proof = f"{len(both)} of {len(found)} documents are also in another source. {len(both) - len({json.dumps(d['values'], default=str) for d in differ})} agree, {len(differ)} differ"
    return suggest.decision(
        "merge",
        "compare",
        root,
        "count once",
        "the same key means the same thing",
        proof,
        options=["count once", "keep both"],
        differ=differ,
        both=len(both),
    )


# ---------- Review ----------


def follow_ups(record):
    """What the answers so far open up. A column that a person made a link has to say where it points. And one the model
    had no word for, such as a row number, can be the key once a person gave it a word."""
    tables = record["profile"].get("tables", {})
    had, now = (picks(record, "column", final) for final in (False, True))
    kept, new = {t for t, v in picks(record, "table").items() if v}, []
    for at in [at for at, v in now.items() if v["role"] == "link" != had[at]["role"] and at.split(".")[0] in kept]:
        found = {to: n for to, n in connect(record["source"]).link_candidates(at, tables).items() if to.split(".")[0] in kept}
        full = [to for to, n in found.items() if n.split(" of ")[0] == n.split(" of ")[1]]
        proof = f"every value is in {', '.join(full)}" if full else "no table holds every value"
        new.append(suggest.decision(f"link:{at}", "link", at, None, "you made it a link", proof, False, options=full, added=True))
    others = [d for d in record["decisions"] if not d.get("added")]
    first_key = next((n for n, d in enumerate(others) if d["id"].startswith("key:")), len(others))
    record["decisions"] = [*others[:first_key], *new, *others[first_key:]]
    given = [at for at, v in now.items() if v.get("word") and not had[at].get("word") and one_each(tables, at)]
    for d in others:
        if d["id"].startswith("key:") and "table" in d:
            more = [[now[at]["word"]] for at in given if at.split(".")[0] == d["table"]]
            d["options"] = d.setdefault("drafted", d["options"]) + more


def one_each(tables, at):
    """Is this column different on every row that was looked at?"""
    table, column = at.split(".")
    seen = tables[table]["columns"][column]
    return seen["different"] == seen["filled"] == tables[table]["looked_at"]


# ---------- Check ----------


@connecting("check")
def check(record, installed, owner=None):
    """The gates. Every one has to pass before anything can be signed. owner(file, values) gives the right values of a page."""
    out = []

    def gate(name, problems, passed):
        out.append({"gate": name, "ok": not problems, "says": "; ".join(problems[:4]) or passed})
        note(gates=out, passed=all(g["ok"] for g in out))

    suggested = {d["id"]: d["suggested"] for d in record["decisions"]}
    note(changed_by_a_person={k: [suggested[k], v] for k, v in record["answers"].items() if k in suggested and suggested[k] != v})
    open_ones = [d["about"] for d in record["decisions"] if d["id"] not in record["answers"]]
    try:
        packs = build(record, installed)
        again = build(json.loads(json.dumps(record)), installed)
    except Problem as error:
        gate("The answers fit together", [str(error)], "")
        return out, []
    gate(
        "Every question is answered",
        [f"{len(open_ones)} open: {', '.join(open_ones[:3])}"] if open_ones else [],
        f"{len(record['answers'])} answers",
    )
    gate(
        "Code builds the packs from the answers",
        [] if packs == again else ["two builds differ"],
        f"{len(packs)} packs, the same on every build",
    )
    everything = installed | {(p["kind"], p["id"]): p for p in packs}
    domain = Domain(everything[("domain", record["about"]["domain"])])
    versions = {k: p["version"] for k, p in everything.items()}
    problems = domain_problems(domain)
    for (kind, id), p in everything.items():
        problems += [f"{id} needs {n}" for n in p["requires"] if not satisfied(n, versions)]
        problems += [f"{id}: {x}" for x in mapping.check(domain, p)] if kind == "document_model" else []
    gate(
        "Every word is mapped, or listed as missing",
        problems,
        f"{sum(len(domain.words(c, 0)) for c in domain.classes)} words, {len(everything) - 2} mapping"
        + ("s" if len(everything) > 3 else ""),
    )
    if not problems:
        gate(*trial(record, domain, everything[("document_model", record["source"])], owner))
    gate("No value from the data is in a pack", quoted(record, packs), "only words, codes and approved spellings of names")
    gate(
        "Access rules only get tighter",
        tighter(everything[("governance", record["about"]["domain"])], domain),
        "members only read, and only what is theirs",
    )
    return out, packs


def domain_problems(domain):
    names = [*domain.metrics, *(term for _, term in domain.terms), *(w for c in domain.classes for w in domain.words(c, 0))]
    names += [w for c in domain.classes for w in domain.refs(c)]
    out = [f"'{w}' is not a word like shipped_on" for w in names if not re.fullmatch(r"[a-z][a-z0-9_]*", w)]
    out += [f"'{c}' is not a name like WarehouseShelf" for c in domain.classes if not re.fullmatch(r"[A-Z][A-Za-z0-9]*", c)]
    for cls, spec in domain.classes.items():
        out += [f"{cls}.{w}: no such type as {f.get('type')}" for w, f in spec["fields"].items() if f.get("type") not in TYPES]
        out += [
            f"the key of {cls} uses {w}, which it does not have"
            for w in spec["identity"]["key"]
            if w not in spec["fields"] and w not in spec.get("refs", {})
        ]
    for (cls, term), t in domain.terms.items():
        out += [f"{term} uses {cls}.{x['path']}, which does not exist" for x in t["tests"] if not domain.type_of(cls, x["path"])]
        out += [f"{term} is already a word of {cls}"] if domain.type_of(cls, term) else []
    return out


def quoted(record, packs):
    """Values of the client that ended up in a pack. Names a person approved as other spellings are fine."""
    values, answers = [], record["answers"]
    for table, about in record["profile"].get("tables", {}).items():
        for column, x in about["columns"].items() if answers.get(f"table:{table}") else ():
            fixed = (answers.get(f"column:{table}.{column}") or {}).get("type") == "enum"
            values += [] if fixed else x["samples"]
    for layout in record["profile"].get("layouts", []):
        values += [v for label in layout["labels"].values() for v in label["samples"]]
    out = []
    for p in packs:
        text = f" {norm(json.dumps({k: v for k, v in p['body'].items() if k not in ('vocabulary', 'quality')}))} "
        out += [f"{p['id']} repeats '{v}'" for v in dict.fromkeys(values) if len(norm(v)) > 3 and f" {norm(v)} " in text]
    return out


def trial(record, domain, pack, owner):
    """Does the mapping really work? A database: every row can be read. Documents: the held-back pages are read right."""
    if record["connector"] == "database":
        world, problems, rows = World(domain, [live(connect(record["source"]), pack)[0]]), [], 0
        for alias, about in pack["body"]["records"].items():
            cls, table = about["class"], pack["body"]["tables"][alias]["from"]
            words = [w for w in [*domain.classes[cls]["fields"], *domain.refs(cls)] if "derived" not in domain.field(cls, w)]
            raw = world.read(cls, words, [])
            rows += len(raw)
            if len(raw) != record["profile"]["tables"][table]["rows"]:
                problems.append(
                    f"{len(raw)} of {record['profile']['tables'][table]['rows']} rows of {table} can be read. {world.lost.get(record['source'], '')}"
                )
            problems += [
                f"{table} {r['#place']['row']} has no key"
                for r in raw
                if domain.classes[cls]["identity"]["key"] and not r["#identity"]
            ]
        problems += [f"{word} could not be read {n} times" for (_, word), n in world.unread.items()]
        return "Every row can be read through the mapping", problems, f"{rows} rows in {len(pack['body']['records'])} tables"
    root, m = pick(record, by_id(record, "document")), pack["body"]
    found, problems, right, total = pages(record, domain, root, pack), [], 0, 0
    for name in m["quality"]["sources"]["training"]:
        problems += [f"{name}: {r}" for r in found[name][0]]
    for name in m["quality"]["sources"]["holdout"]:
        reasons, on_page = found[name]
        values = {
            f"{a}.{w}": str(v)
            for a, (_, r) in on_page.items()
            for w, v in r.items()
            if w not in domain.refs(m["records"][a]["class"])
        }
        problems += [f"{name}: {r}" for r in reasons]
        truth = (owner(name, values, record, domain, m) if owner else record.get("owner_key", {}).get(name)) or {}
        problems += [] if truth else [f"{name}: nobody confirmed the values"]
        wrong = [w for w in truth.keys() | values.keys() if truth and truth.get(w) != values.get(w)]
        problems += [f"{name}: {w} is {truth.get(w)}, read as {values.get(w)}" for w in wrong]
        total += len(values)
        right += len(values) - len(wrong) if truth else 0
    return (
        "Pages the mapping never saw are read right",
        problems,
        f"{right} of {total} values on {len(m['quality']['sources']['holdout'])} held-back pages",
    )


# ---------- Sign ----------


@connecting("sign")
def sign(db, record, packs, signer):
    """Sign the packs together with the record they came from, start using them, and read what is new."""
    record = without_samples(record)
    store.sign_and_install(db, packs, fingerprint(record), signer)
    connector = connect(record["source"])
    save(db, record, "signed")
    db.execute(
        "insert into sources (id, connector, mode, snapshot) values (%s, %s, %s, %s) on conflict (id) do update set snapshot = excluded.snapshot",
        [connector.id, connector.connector, connector.mode, json.dumps(connector.snapshot())],
    )
    db.commit()
    installed = store.installed(db)
    domain = Domain(installed[("domain", record["about"]["domain"])])
    records.create_views(db, domain)
    out = []
    for (kind, id), pack in installed.items():
        if kind == "document_model" and connect(id).mode == "on_change":
            out += records.read_documents(db, connect(id), pack["body"], fingerprint(pack), domain)
    db.commit()
    note(packs=[f"{p['kind']} {p['id']}@{p['version']}" for p in packs], signed_by=signer, files=out)
    return out


def changes(db, installed):
    """What is different since a source was signed: {source: [what]}. New files are read with the signed mapping.

    A new column or an unknown page is only reported. What it means is for a person to say, so it is not used until then."""
    domain, out = Domain(next(p for (kind, _), p in installed.items() if kind == "domain")), {}
    for (kind, id), pack in installed.items():
        if kind != "document_model":
            continue
        connector = connect(id)
        if connector.mode == "on_change":
            read_now = records.read_documents(db, connector, pack["body"], fingerprint(pack), domain)
            out[id] = [f"{f['file']}: {f['says']}" for f in read_now]
            continue
        then, now = (
            {f"{t}.{c}": kind for t, columns in shot.items() for c, kind in columns.items()}
            for shot in (
                db.execute("select snapshot from sources where id = %s", [id]).fetchone()["snapshot"],
                connector.snapshot(),
            )
        )
        out[id] = [f"{c}: gone, its word is paused until someone approves a new place for it" for c in then if c not in now]
        out[id] += [f"{c}: new, not used until someone says what it means" for c in now if c not in then]
        out[id] += [f"{c}: was {then[c]}, is now {now[c]}" for c in now if then.get(c, now[c]) != now[c]]
    db.commit()
    return out


def without_samples(record):
    """The client's own values are only needed while the packs are drafted. They are not kept."""
    record = json.loads(json.dumps(record, default=str))
    for table in record["profile"].get("tables", {}).values():
        table["first_rows"] = []
        for column in table["columns"].values():
            column["samples"] = []
    for layout in record["profile"].get("layouts", []):
        for label in layout["labels"].values():
            label["samples"] = []
    return record


def save(db, record, stage):
    db.execute(
        "insert into onboarding_records (source, stage, record) values (%s, %s, %s) on conflict (source) do update set stage = excluded.stage, record = excluded.record, updated_at = now()",
        [record["source"], stage, json.dumps(record, default=str)],
    )
