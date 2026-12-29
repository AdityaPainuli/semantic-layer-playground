"""The three stops where the model helps: Name, Link and Compare. It only suggests, from closed lists where it can.

Every suggestion is a decision: what it is about, what the model says and why, and what code found when it tested it.
Decisions point at the source (a column, a label), so a person can rename a word without breaking the rest.
"""

import itertools
import re
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from semlayer.connectors.database import TEXTS
from semlayer.models.router import TEXT, ask, one_of, shape
from semlayer.values import PARTS, TYPES, fits, norm, parse, pascal, snake

NONE = "none"
LONG_NUMBER = 6  # digits. A text column with this many in most values may hold an account number
PART_TYPES = {f"{part} of a {kind}": (kind, part) for kind, parts in PARTS.items() for part in parts}


def decision(id, stop, about, suggested, why="", proof="", ok=True, **more):
    return {"id": id, "stop": stop, "about": about, "suggested": suggested, "why": why, "proof": proof, "ok": ok, **more}


def together(jobs):
    """Independent questions go out at the same time."""
    with ThreadPoolExecutor(4) as pool:
        return [t.result() for t in [pool.submit(copy_context().run, job) for job in jobs]]


# ---------- a first source: the model drafts the ontology from the tables ----------

TABLES = """These are the tables of one database, with a few sample rows.

{tables}

For each table:
- one_row_is: what ONE ROW stands for in the real world, in one short line.
- class: a short name for that thing, one or two English words, singular, like Shipment or WarehouseShelf. Use the word people in this business say, not the table's name. Two tables only share a class if their rows are the same kind of thing.
- keep: false if the table only serves the software (logs, jobs, sessions), true if people would ask questions about it."""

COLUMNS = """One row of the table "{table}" is: {one_row_is} We call it {cls}.
The other tables hold: {others}

Columns of "{table}":
{columns}

For every column choose:
- role:
    row_id  a technical row number that means nothing outside this database
    link    it points at a row of another table
    fact    something true about the {cls} that people would ask about
    skip    it only serves the software, such as the time a row was saved
- word: for a fact, a short lower_snake_case English name that a person would understand without seeing the table, with abbreviations written out, like shipped_on or gross_weight. For a link, the part the other thing plays here, like sender or warehouse. If two columns are the two ends of one time span, or an amount and its currency, give both the SAME word.
- type: for a fact, what kind of value it is.
{types}
- meaning: one short line that says what the value tells you. If two columns share a word, say what they tell you together, and write the same line for both. Never repeat a value from the data.
- codes: for a column with short codes, what each code means as one or two plain lower-case words. Look at the other columns of the same row to work it out."""


def name_tables(profile):
    tables = profile["tables"]
    text = "\n\n".join(
        f"{t} ({a['rows']} rows)\n  columns: "
        + ", ".join(f"{c} {x['type']}" for c, x in a["columns"].items())
        + "\n"
        + rows_text(a)
        for t, a in tables.items()
    )
    schema = shape({t: shape({"why": TEXT, "one_row_is": TEXT, "class": TEXT, "keep": {"type": "boolean"}}) for t in tables})
    reply = ask("tables", TABLES.format(tables=text), schema, "personal", think=False)
    out, taken = [], set()
    for t, r in reply.items():
        proof, cls, again = f"{tables[t]['rows']} rows, {len(tables[t]['columns'])} columns", pascal(r["class"]), False
        if r["keep"] and (cls in taken or not cls):
            proof, cls, again = f"{proof}. Another table is called {cls} as well, so this one keeps its own name", pascal(t), True
        taken |= {cls} if r["keep"] else set()
        suggested = {"class": cls, "one_row_is": r["one_row_is"]} if r["keep"] else None
        out.append(decision(f"table:{t}", "name", t, suggested, r["why"], proof, not again))
    return out


def rows_text(about):
    return "\n".join("  " + ", ".join(f"{k}={v}" for k, v in r.items() if v is not None) for r in about["first_rows"])


def name_columns(profile, tables, locale):
    kept = {d["about"]: d["suggested"] for d in tables if d["suggested"]}
    kinds = [k for k in TYPES if k != "period"]
    types = "\n".join([f"    {k}: {TYPES[k][0]}" for k in kinds] + [f"    {p}" for p in PART_TYPES] + ["    none: not a fact"])

    def one(table):
        about, me = profile["tables"][table], kept[table]
        lines, fields = [], {}
        for c, x in about["columns"].items():
            declared = profile["links"].get(f"{table}.{c}")
            notes = [x["type"], f"{x['filled']} of {about['looked_at']} filled", f"{x['different']} different"]
            notes += ["primary key"] if about["key"] == [c] else []
            notes += [f"declared link to {declared}"] if declared else []
            lines.append(f"  {c} ({', '.join(notes)}): " + ", ".join(x["samples"][:6]))
            fields[c] = shape(
                {
                    "why": TEXT,
                    "role": one_of("row_id", "link", "fact", "skip"),
                    "word": TEXT,
                    "type": one_of(*kinds, *PART_TYPES, NONE),
                    "meaning": TEXT,
                }
                | ({"codes": shape({code: TEXT for code in x["codes"]})} if x["codes"] else {})
            )
        others = "; ".join(f"{t}: {k['class']}, {k['one_row_is']}" for t, k in kept.items() if t != table) or "nothing else"
        prompt = COLUMNS.format(
            table=table,
            cls=me["class"],
            one_row_is=me["one_row_is"],
            others=others,
            types=types,
            columns="\n".join(lines) + "\n\nSample rows:\n" + rows_text(about),
        )
        return ask("columns", prompt, shape(fields), "personal")

    out = []
    for table, reply in zip(kept, together([lambda t=t: one(t) for t in kept]), strict=True):
        for column, r in reply.items():
            out.append(column_decision(profile, table, column, r, locale))
    return out


def column_decision(profile, table, column, r, locale):
    about, at = profile["tables"][table]["columns"][column], f"{table}.{column}"
    r = r | {
        "meaning": without_values(r["meaning"], [v for c in profile["tables"][table]["columns"].values() for v in c["samples"]])
    }
    if r["role"] != "fact":
        suggested = {"role": r["role"]} | ({"word": snake(r["word"])} if r["role"] == "link" else {})
        return decision(
            f"column:{at}", "name", at, suggested, r["why"], f"{about['different']} different values", meaning=r["meaning"]
        )
    kind, part = PART_TYPES.get(r["type"], (r["type"], None))
    suggested = {"role": "fact", "word": snake(r["word"]), "type": kind, "part": part, "meaning": r["meaning"]}
    if kind == "enum":
        if r.get("codes"):
            suggested["codes"] = {code: norm(meaning) for code, meaning in r["codes"].items()}
        suggested["values"] = sorted(set(suggested["codes"].values())) if r.get("codes") else sorted(about["samples"])
    read_as = PARTS[kind][part] if part else kind
    good = fits(read_as, about["samples"], locale) if read_as in TYPES else 0
    proof = f"fits {good} of {len(about['samples'])} sample values"
    long_numbers = sum(len(re.sub(r"\D", "", v)) >= LONG_NUMBER for v in about["samples"]) if kind == "string" else 0
    if long_numbers * 2 > len(about["samples"]):
        proof = f"{long_numbers} of {len(about['samples'])} values are long numbers. If this is an account or card number, keep only the last four digits"
        return decision(f"column:{at}", "name", at, suggested, r["why"], proof, False)
    return decision(f"column:{at}", "name", at, suggested, r["why"], proof, good == len(about["samples"]) > 0)


def join_ends(connector, columns, locale):
    """Two dates with the same word are the first and the last day of one period. Which is which, code can see."""
    same = {}
    for d in columns:
        if d["suggested"].get("type") == "date":
            same.setdefault((d["about"].split(".")[0], d["suggested"]["word"]), []).append(d)
    for (table, _), found in same.items():
        if len(found) != 2:
            continue
        names = [d["about"].split(".")[1] for d in found]
        rows = [[parse("date", r[n], locale).get("") for n in names] for r in connector.sample(table)]
        rows = [r for r in rows if None not in r]
        if rows and all(a >= b for a, b in rows):
            found.reverse()
        elif not rows or not all(a <= b for a, b in rows):
            continue
        for d, part, never in zip(found, ("start", "end"), ("after", "before"), strict=True):
            other = next(x for x in found if x is not d)["about"]
            d["suggested"] |= {"type": "period", "part": part}
            d["proof"] += f". Never {never} {other} on {len(rows)} rows, so the two are one period"


def own_words(columns):
    """Inside one table every column needs a word of its own. Only the parts of one value share a word."""
    taken = {}
    for d in columns:
        s, (table, column) = d["suggested"], d["about"].split(".")
        if s["role"] not in ("fact", "link"):
            continue
        used = taken.setdefault(table, {})
        others = used.get(s["word"], [])
        if not s["word"] or any(kind != s.get("type") or part == s.get("part") for kind, part in others):
            word = next(w for n in ("", *range(2, 99)) if (w := f"{snake(column)}{n and f'_{n}'}") not in used)
            d["proof"] = f"{d['proof']}. Another column is called {s['word']} as well, so this one keeps its own name"
            d["suggested"], d["ok"] = s | {"word": word}, False
        used.setdefault(d["suggested"]["word"], []).append((s.get("type"), s.get("part")))


def without_values(text, samples):
    """A description says what a value means. It never quotes one, because packs are shared and data is not."""
    for sample in map(norm, samples):
        if len(sample) > 3 and f" {sample} " in f" {norm(text)} ":
            text = re.split(r",? (?:such as|like|for example|e\.g\.) |\s*\(", text)[0].rstrip(" ,.") + "."
    return text


# ---------- Link ----------

LINKS = """Some columns point at a row of another table, but the database does not say which one.
For each column code listed the tables whose key holds every value of that column. With small row numbers several tables fit by accident, so the meaning has to decide.

{classes}

{columns}

Pick the right target for each column, or none. In "why", say in one short sentence what the column means and why the other tables that fit are an accident."""

FACTS = """These are the things one business keeps, with the words for each.

{classes}

Some things belong together although nothing in the data says so. A person works it out by comparing several facts on both sides. For example, which delivery fulfils which order: the same customer, the same item, a date shortly after.
Find the ONE such connection that matters most for questions people will ask, where one thing settles, fulfils or closes another. "left" is the thing that does it, "right" is the thing it is done to.

Give the facts to compare. Code will do the matching on every row. An empty value never agrees with anything.
- name: UPPER_CASE verb, like FULFILS.
- reference: a written number on the left that names the right one, or none.
- agree: up to 4 other pairs that are the same on both sides when the two belong together. Compare who and what, not dates or amounts. Code counts how often each pair agrees.
- amount: the two amounts to compare, or none.
- left_date and right_date: the two dates that should be close, or none. Code counts how close they are.
- in_parts: true if several left ones can each cover a part of one right one.
- what_is_left: if amounts are compared, a lower_snake_case word for the right amount that is still open after taking off the left amounts, like open_quantity.
- meaning: one short line that explains what_is_left to a person.
- open_word: the one word people use for a right one of which a part is still open, like undelivered. Empty if no amounts are compared.
- late_word: the one word people use for it when its date has passed as well. Empty if no dates are compared."""


def class_text(domain, samples=None, filled=None):
    """The ontology as the model sees it. Words only, never a table or a column."""
    out = []
    for cls, spec in domain.classes.items():
        lines = [f"{cls}: {spec['description']}"]
        for word, kind in domain.words(cls).items():
            end, field = domain.end_of(cls, word)
            about = domain.field(end, field) if field not in domain.metrics else domain.metrics[field]
            values = f" One of: {', '.join(about['values'])}." if about.get("values") else ""
            empty = f" Filled on {filled[cls, word]}." if (cls, word) in (filled or {}) else ""
            empty += f" Empty means: {about['empty']}." if about.get("empty") else ""
            lines.append(f"  {cls}.{word} ({kind}): {about.get('description', '')}{values}{empty}")
        lines += [f"  {cls}.{term} (yes or no): {t['definition']}" for term, t in domain.terms_of(cls).items()]
        out.append("\n".join(lines + ([f"  example: {samples[cls]}"] if samples and samples.get(cls) else [])))
    return "\n\n".join(out)


def demote_links(connector, profile, tables, columns):
    """A column called a link, although no table holds all its values, is a number someone wrote down. Kept as a fact."""
    kept = {d["about"] for d in tables if d["suggested"]}
    for d in columns:
        table, column = d["about"].split(".")
        if d["suggested"]["role"] != "link" or d["about"] in profile["links"]:
            continue
        found = {to: n for to, n in connector.link_candidates(d["about"], profile["tables"]).items() if to.split(".")[0] in kept}
        d["targets"] = found
        full = [to for to, n in found.items() if n.split(" of ")[0] == n.split(" of ")[1]]
        if not full and profile["tables"][table]["columns"][column]["type"] in TEXTS:
            best = ", ".join(f"{n} are in {to}" for to, n in found.items()) or "no table holds them"
            word = d["suggested"]["word"]
            word = word if word.endswith("number") else f"{word}_number"
            d["suggested"] = {"role": "fact", "word": word, "type": "string", "part": None, "meaning": d["meaning"]}
            d["proof"] = f"the model called it a link, but {best}. Kept as a written number"
            d["changed_by_code"] = True
    return columns


def link_columns(profile, tables, columns):
    """Where does each link column point? Code lists the targets that fit every row, the model picks by meaning."""
    kept = {d["about"]: d["suggested"] for d in tables if d["suggested"]}
    out, open_ones = [], {}
    for d in columns:
        if d["suggested"]["role"] != "link":
            continue
        declared = profile["links"].get(d["about"])
        if declared:
            out.append(
                decision(
                    f"link:{d['about']}", "link", d["about"], declared, "the database declares it", "declared by the database"
                )
            )
            continue
        found = d["targets"]
        full = {to: n for to, n in found.items() if n.split(" of ")[0] == n.split(" of ")[1]}
        open_ones[d["about"]] = (d, full, found)
    if open_ones:
        lines = [
            f"{at}: {d['suggested']['word']}, {d['why']}\n  fits: {', '.join(full) or 'nothing'}"
            for at, (d, full, _) in open_ones.items()
        ]
        text = "\n".join(f"{t}: {k['class']}, {k['one_row_is']}" for t, k in kept.items())
        schema = shape({at: shape({"why": TEXT, "target": one_of(*full, NONE)}) for at, (_, full, _) in open_ones.items()})
        reply = ask("links", LINKS.format(classes=text, columns="\n".join(lines)), schema, think=False)
        for at, r in reply.items():
            to, found = r["target"], open_ones[at][2]
            proof = (
                f"{found[to]} values found there"
                if to in found
                else "no table holds every value: " + (", ".join(f"{k} has {v}" for k, v in found.items()) or "none fits")
            )
            others = [t for t in open_ones[at][1] if t != to]
            proof += f", but so are they in {', '.join(others)}" if others and to in found else ""
            out.append(
                decision(
                    f"link:{at}",
                    "link",
                    at,
                    to if to != NONE else None,
                    r["why"],
                    proof,
                    to in found,
                    options=list(open_ones[at][1]),
                )
            )
    return out


def link_facts(domain, samples, filled):
    """A connection no column holds. The model names the facts to compare, code does the matching."""
    words = {cls: domain.words(cls) for cls in domain.classes}

    def pick(*kinds):
        return one_of(*(f"{c}.{w}" for c, ws in words.items() for w, k in ws.items() if k in kinds), NONE)

    plain = [f"{c}.{ref}" for c in words for ref in all_refs(domain, c)] + [
        f"{c}.{w}" for c, ws in words.items() for w, k in ws.items() if k in ("string", "enum", "masked_ref", "person_name")
    ]
    pairs = {"type": "array", "items": shape({"left": one_of(*plain), "right": one_of(*plain)}), "minItems": 1, "maxItems": 4}
    days = [f"{c}.{w}" for c, ws in words.items() for w, k in ws.items() if k == "date"] + [
        f"{c}.{w}.end" for c, ws in words.items() for w, k in ws.items() if k == "period"
    ]
    schema = shape(
        {
            "why": TEXT,
            "left": one_of(*domain.classes),
            "right": one_of(*domain.classes),
            "name": TEXT,
            "reference": shape({"left": pick("string"), "right": pick("string")}),
            "agree": pairs,
            "amount": shape({"left": pick("money", "decimal"), "right": pick("money", "decimal")}),
            "left_date": one_of(*days, NONE),
            "right_date": one_of(*days, NONE),
            "in_parts": {"type": "boolean"},
            "what_is_left": TEXT,
            "meaning": TEXT,
            "open_word": TEXT,
            "late_word": TEXT,
        }
    )
    links = "\nA word that names another thing can be compared as a whole: " + ", ".join(
        p for p in plain if domain.type_of(*p.split(".", 1)) == "link"
    )
    return ask("facts", FACTS.format(classes=class_text(domain, samples, filled) + links), schema, "personal")


def all_refs(domain, cls, depth=2):
    """Every link that can be followed from a class: holder, account.holder."""
    out = []
    for ref, to in domain.refs(cls).items() if depth else ():
        out += [ref, *(f"{ref}.{r}" for r in all_refs(domain, to, depth - 1))]
    return out


KEYS = """These are the things one business keeps.

{classes}

The same thing can also turn up in another system or on paper, where nobody knows this database's row numbers.
For each class pick the facts that would show it is the same one there. Code lists the combinations that are different on every row so far.
Pick by meaning. With few rows a combination can be different by accident. A number that a company hands out is only sure to be unique together with that company. Pick "none" if two rows that agree on everything can still be two real things. A thing that others point at always needs a key, so there "none" is not offered: pick the best one, a person will confirm it.

{listed}"""


def unique_keys(rows, words, links):
    """Sets of words that are different on every row. The smallest ones, and those with the thing they belong to."""
    out = []

    def unique(combo):
        values = [tuple(r[w] for w in combo) for r in rows]
        return bool(values) and all(None not in v for v in values) and len(set(values)) == len(values)

    for size in (1, 2, 3):
        out += [c for c in itertools.combinations(words, size) if not any(set(k) <= set(c) for k in out) and unique(c)]
    wider = [(link, *k) for k in out for link in links if link not in k and len(k) < 3]
    return list(dict.fromkeys([*out, *wider]))[:20]


def pick_keys(domain, candidates):
    """What makes each record unique? Code lists what is unique so far, the model picks by meaning."""
    pointed_at = {to for cls in domain.classes for to in domain.refs(cls).values()}
    fields = {}
    for cls, keys in candidates.items():
        none = [] if cls in pointed_at and keys else [NONE]
        fields[cls] = shape({"why": TEXT, "key": one_of(*(" + ".join(k) for k in keys), *none)})
    schema = shape(fields)
    may_repeat = "" if len(candidates) == 1 else f"{NONE} (two equal ones can both be real) | "
    listed = "\n".join(
        f"{cls}: {'' if cls in pointed_at else may_repeat}" + " | ".join(" + ".join(k) for k in keys)
        for cls, keys in candidates.items()
    )
    return ask("keys", KEYS.format(classes=class_text(domain), listed=listed), schema)


# ---------- a second source: match what is printed to words that exist ----------

DOCUMENT = """We already have words for these things:

{classes}

A folder holds documents. This is what is printed on one of each layout:

{layouts}

What is ONE document of this folder? Pick the class it is a copy of. Pick none if it is a different kind of thing."""

LABELS = """These words already have a meaning:

{words}

Each document in a folder is one {cls}. All documents of one layout, "{title}", print these labels:

{labels}

For each label pick the word that means the same thing.
- Prefer a word that exists. Pick "new" only for a fact about the {cls} that no word covers and that people would ask about.
- Pick "skip" for a part of a sum, a detail of the product, or anything nobody would ask about.
- If you pick "new", give new_word (lower_snake_case, understandable alone), new_type and meaning. Otherwise leave them empty.
Types: {types}"""

NAMES = """Two sources write the names of the same things in their own way.

Names we know: {known}

New names:
{new}

For each new name pick the known name of the same thing, or none if it is a different one."""


def document_class(domain, profile):
    shown = "\n\n".join(
        f'Layout "{x["title"]}"\n' + "\n".join(f"  {label}: {v['samples'][0]}" for label, v in x["labels"].items())
        for x in profile["layouts"]
    )
    r = ask(
        "document",
        DOCUMENT.format(classes=class_text(domain), layouts=shown),
        shape({"why": TEXT, "class": one_of(*domain.classes, NONE)}),
        "personal",
        think=False,
    )
    return decision(
        "document",
        "name",
        "one document",
        None if r["class"] == NONE else r["class"],
        r["why"],
        f"{sum(len(x['training']) + len(x['held_back']) for x in profile['layouts'])} files in {len(profile['layouts'])} layouts",
    )


def name_labels(domain, profile, cls, locale):
    words = {w: k for w, k in domain.words(cls).items() if w not in domain.metrics}
    listed = "\n".join(f"  {w} ({k}): {domain.field(*domain.end_of(cls, w)).get('description', '')}" for w, k in words.items())
    kinds = [k for k in TYPES if k not in ("bool", "enum")]

    def one(layout):
        labels = "\n".join(f"  {label}: {', '.join(dict.fromkeys(v['samples']))}" for label, v in layout["labels"].items())
        fields = {
            label: shape(
                {
                    "why": TEXT,
                    "word": one_of(*words, "new", "skip"),
                    "new_word": TEXT,
                    "new_type": one_of(*kinds, NONE),
                    "meaning": TEXT,
                }
            )
            for label in layout["labels"]
        }
        prompt = LABELS.format(
            words=listed, cls=cls, title=layout["title"], labels=labels, types=", ".join(f"{k} ({TYPES[k][0]})" for k in kinds)
        )
        return ask("labels", prompt, shape(fields), "personal")

    out = []
    for layout, reply in zip(profile["layouts"], together([lambda x=x: one(x) for x in profile["layouts"]]), strict=True):
        for label, r in reply.items():
            at, samples = f"{layout['title']}: {label}", layout["labels"][label]["samples"]
            place = {"layout": layout["title"], "label": label, "where": layout["labels"][label]["where"]}
            if r["word"] == "skip":
                proof = f"printed on {len(samples)} of {len(layout['training'])}"
                out.append(decision(f"label:{at}", "name", at, {"word": None}, r["why"], proof, **place))
                continue
            new = r["word"] == "new"
            kind = r["new_type"] if new else words[r["word"]]
            suggested = {"word": r["word"]}
            if new:
                suggested = {"word": snake(r["new_word"]), "new": True, "type": kind, "meaning": r["meaning"]}
            good = fits(kind, samples, locale) if kind in TYPES else 0
            proof = f"fits {good} of {len(samples)} values"
            out.append(decision(f"label:{at}", "name", at, suggested, r["why"], proof, good == len(samples), **place))
    return out


def same_names(known, new, evidence):
    """Which new names are other spellings of names we know?"""
    schema = shape({n: shape({"why": TEXT, "same_as": one_of(*known, NONE)}) for n in new})
    lines = "\n".join(f"- {n}" + (f" ({evidence[n]})" if evidence.get(n) else "") for n in new)
    return ask("names", NAMES.format(known=", ".join(known), new=lines), schema, think=False)
