"""Answers a question with a query that the model writes in words of the ontology.

1. write     the model gets the ontology as tables and writes a query. Code checks it and says what is wrong
2. read      the tables it uses are filled through the signed mapping: every source, the rules, and only what this person may see
3. twice     a second reading, with the ontology in another order. An answer counts if two readings come to the same
4. check     is there enough to answer? The same checks as for a request in the form
5. answer    a sentence from the values, with the records behind every row

If no two readings agree, the person is asked which one they mean."""

import re

from semlayer import config
from semlayer.audit.steps import note, step
from semlayer.compare import alike, is_number, plain, shown
from semlayer.context import twice
from semlayer.context.answer import NOT_THIS, leans_on, places, refused
from semlayer.context.completeness import words as words_there
from semlayer.context.facts import World
from semlayer.context.gather import WhichOne
from semlayer.context.present import said
from semlayer.context.sources import open_sources
from semlayer.governance import policy
from semlayer.query import certain, checks, say, write
from semlayer.query.rows import Shelf
from semlayer.query.words import LINK, TERM, WORD, Sheet

WHICH = "I can read this question in more than one way. Which one do you mean?"
NO_NAME = re.compile(
    "No source has an? |Nothing you may see has an? "
)  # code said that about a name, so it is not about a column
NO_QUERY = "I could not put this into a query that holds."


def answer(question, domain, packs, actor, today):
    both, tries = twice.agreed(lambda turn: reading(question, domain, packs, actor, today, turn), nobody_asked)
    out = lacking(tries) or both or which(tries)
    out["request"] |= {"readings": len(tries)}
    if both and len(tries) > 2 and both["status"] in twice.ANSWERED:
        other = next((t for t in tries if not twice.the_same(t, both)), None)
        if other:
            why = other["request"]["why"] if other["status"] in twice.ANSWERED else "it found no answer"
            out["notes"].append(
                f"I am less sure of this one. I read the question three times, and one time it was different: {why}"
            )
    return out


def lacking(tries):
    """One reading says what the data does not have, and the others answer with something that is near it: the money for the
    drive and not the kilometres. That is no matter of a majority. No number is better than one for another question."""
    no = [t for t in tries if t["stopped_at"] == "write the query" and not NO_NAME.search(str(t["request"].get("sent_back")))]
    yes = [t for t in tries if t["status"] in twice.ANSWERED]
    if not no or not yes:
        return None
    reason = no[0]["text"].split("\n")[1:]
    also = f"I could have answered something near it: {yes[0]['request']['why']}"
    return no[0] | refused("compare the readings", [*reason, also], "one reading found it missing")


def nobody_asked(a, b):
    """Two readings with the same rows that differ only in columns nobody asked for, such as a count next to the names. The
    model says which words of the question a column is for. None if one of the others was asked for."""
    if not a["rows"] or len(a["rows"]) != len(b["rows"]):
        return None
    cells = [[{w: plain(v) for w, v in shown(r["raw"])} for r in out["rows"]] for out in (a, b)]
    if len(a["rows"]) > 1:
        cells[1] = in_order(*cells)
        if not cells[1]:
            return None
    column = lambda side, w: [r[w] for r in cells[side]]  # noqa: E731
    same = [
        (w, v) for w in cells[0][0] for v in cells[1][0] if alike(column(0, w), column(1, v)) and column(0, w) == column(1, v)
    ]
    if any(w in cells[1][0] and (w, w) not in same for w in cells[0][0]):
        return None  # both show it, and not the same
    asked = [set(out["request"].get("asked", ())) for out in (a, b)]
    if not all(asked[side] <= {pair[side] for pair in same} for side in (0, 1)) or not same:
        return None
    if not all(asked) and not only_details(a, b, same):
        return None
    return min(a, b, key=lambda out: len(out["rows"][0]["shown"]))


def only_details(a, b, same):
    """Nobody can tell which column was asked for. Then the rows have to be the same records, and a number that only one of
    them has may be next to it, but not two numbers that differ."""
    behind = [[{x["says"] for x in r["linked"]} for r in out["rows"]] for out in (a, b)]
    if not all(any(x & y for y in behind[1]) for x in behind[0]):
        return False
    alone = [{w for w, _ in shown(out["rows"][0]["raw"])} - {pair[n] for pair in same} for n, out in enumerate((a, b))]
    numbers = [[w for w in some if is_number(plain(out["rows"][0]["raw"][w]))] for some, out in zip(alone, (a, b), strict=True)]
    return not all(numbers)


def in_order(ours, theirs):
    """The rows of the second one in the order of the first one, by a column that tells them apart in both."""
    for w in ours[0]:
        at = [r[w] for r in ours]
        for v in theirs[0]:
            by = {r[v]: r for r in theirs}
            if len({*at}) == len(at) and by.keys() == {*at}:
                return [by[x] for x in at]
    return None


def which(tries):
    """The readings differ. Each one is a sentence the person can choose, and no number is shown."""
    answered = [t for t in tries if t["status"] in twice.ANSWERED]
    options = list(dict.fromkeys(t["request"]["why"] for t in answered))
    base = {k: answered[0][k] for k in ("request", "gaps", "sql", "places", "scope")} | {"rows": [], "notes": []}
    if len(options) < 2:
        other = next(t for t in tries if t["status"] not in twice.ANSWERED)
        return base | refused(
            "compare the readings",
            ["One reading found an answer and the others did not.", *other["text"].split("\n")[1:]],
            "read in several ways",
            NOT_THIS,
            "cannot",
        )
    text = said("\n".join([WHICH, *options]))
    return (
        base
        | {"status": "which", "stopped_at": "compare the readings", "stopped_because": "read in several ways", "options": options}
        | text
    )


def reading(question, domain, packs, actor, today, turn):
    """Reads the question once, on its own."""
    with step("a reading", turn=turn + 1):
        out = one(question, domain, packs, actor, today, turn)
        note(status=out["status"], text=out["text"])
    return out


def one(question, domain, packs, actor, today, turn):
    grants = packs[("governance", config.WORKSPACE["domain"])]
    rule_of = lambda cls: policy.scope(grants, domain, actor, cls)  # noqa: E731
    sources, gaps = open_sources(domain, packs)
    world = World(domain, sources, whole=not any(g.get("unsigned") for g in gaps))
    sheet = Sheet(domain, sources, lambda cls: may_read(rule_of, cls), config.WORKSPACE.get("locale", {}).get("currency", ""))
    limited = any(rule_of(cls) for cls in sheet.table)
    out = {
        "status": "answered",
        "stopped_at": None,
        "stopped_because": None,
        "scope": f"only what leads to {actor['name']}" if limited else "every row",
    }
    out |= {"rows": [], "notes": [], "places": [], "things": "row"}
    with Shelf(sheet, world, rule_of, actor, today) as shelf:
        try:
            made = write.write(question, shelf, write.company(), today, turn)
            out |= finish(made, shelf, packs, gaps, today)
        except WhichOne as error:
            out |= {
                "status": "which",
                "stopped_at": "find the names",
                "request": {"why": "", "left_out": [], "query": ""},
            } | said(str(error))
    out["gaps"] = [f"{s} could not be read ({why})" for s, why in world.lost.items()]
    out["gaps"] += [f"{word}: {n} value{'s' * (n > 1)} in {s} could not be read" for (s, word), n in world.unread.items()]
    out["sql"] = [{**q, "params": [sorted(p) if isinstance(p, set) else p for p in q["params"]]} for q in world.log]
    return out


def may_read(rule_of, cls):
    try:
        rule_of(cls)
    except policy.Denied:
        return False
    return True


def finish(made, shelf, packs, gaps, today):
    """From a checked query to an answer, or to the reason why there is none."""
    out = {
        "request": {
            "why": made.why,
            "left_out": [],
            "query": made.asked.tree.sql("postgres", pretty=True, identify=False, comments=False) if made.asked else "",
            "sent_back": made.said,
            "asked": [s["column"].replace("_", " ").strip() for s in checks.asked_for(made.question, made.shows)],
        }
    }
    if made.cannot:
        return out | refused("write the query", [f"{made.cannot.rstrip('.')}."], "no word for it")
    if made.open:
        return out | refused("check the query", [NO_QUERY, *made.open], "no query held", NOT_THIS, "cannot")
    domain, behind, metrics = shelf.domain, {}, []
    for table, columns in made.asked.uses.items():
        thing = shelf.sheet.things[table]
        words = asked_of(domain, thing, columns)
        for word, why in leans_on(domain, thing.cls, words, []).items():
            behind.setdefault(word, set()).update(why)
        metrics += [w for w in words if w in domain.metrics]
        out.setdefault("places", []).extend(places(domain, packs, thing.cls, words))
    with step("check"):
        found = None
        reasons, notes = words_there(shelf.world, behind, metrics, gaps), []
        if not reasons:
            behind_rows = say.behind(made.asked, made.rows, shelf)
            wanted = [s["column"] for s in checks.asked_for(made.question, made.shows)]
            found = certain.doubts(made.question, made.asked, shelf, packs, gaps, today, made.rows, behind_rows, wanted)
            reasons, notes = found.reasons, found.notes
        reasons += [
            f"{len(x)} of them could belong to more than one."
            for (t, c), x in shelf.unclear.items()
            if x and c in made.asked.uses.get(t, ())
        ]
        note(missing=reasons)
    if reasons:
        doubtful = {"rows": found.rows, "conflict": found.conflict} if found and found.rows else {}
        return out | refused("check", reasons) | doubtful
    if certain.is_empty(made.rows, behind_rows) and not any(v for r in made.rows for v in r):
        made.rows, behind_rows = [], []  # the sum of nothing
    rows = say.rows_of(made, shelf, behind_rows)
    return out | {"rows": rows, "notes": [*made.notes, *notes]} | say.in_words(made, rows)


def asked_of(domain, thing, columns):
    """The words of the ontology behind these columns, for the checks and for the page that shows where they live."""
    out = []
    for name in columns:
        c = thing.columns[name]
        if c.kind == TERM:
            out += [t["path"] for t in domain.terms_of(thing.cls)[c.word]["tests"]]
        elif c.kind == WORD or c.kind == LINK and c.word not in domain.relations:
            out.append(c.word.partition(".")[0])
    return list(dict.fromkeys(out))
