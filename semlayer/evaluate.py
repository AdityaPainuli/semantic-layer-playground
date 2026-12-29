"""Asks every test question and compares the answer with the known one. Then all of them again with one source missing,
or with many more rows.

The questions are in data/truth.json and data/questions.json of the workspace. A known answer is written there, or it comes
from a query that somebody else wrote for the same question."""

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from decimal import Decimal

import psycopg

from semlayer import config
from semlayer.compare import alike, is_number, plain, same_rows
from semlayer.context.answer import answer, person
from semlayer.knowledge.store import load
from semlayer.packs import store
from semlayer.values import norm

TITLES = {
    "known": "Wordings I improved the prompts with",
    "unseen": "The same questions in other wordings",
    "new": "Other questions",
    "refusing": "Questions I built the refusal rule with",
    # Written by another model from the data alone. The first number is from the one time I asked them before fixing anything.
    "held out": "Questions I never saw, 39 of 40 right the first time",
    "numbers": "More of those, about account numbers, 25 of 32 right the first time",
    "who": "More of those, about account numbers, who paid and when, 26 of 32 right the first time",
    # The insurance questions, by what is still missing to answer them.
    "fits": "What it can answer today",
    "in one row": "Needs several things in one row, such as agent, policy and claim",
    "per thing": "Needs a number for each policy, agent, holder or claim",
    "worked out": "Needs an average, a ratio or a number of days",
    # The made-up companies.
    "practice": "Questions I tuned on",
    "new company": "Written by another model, and nothing was tuned on them",
}
ANSWERED = ("answered", "units")


def right(q, out):
    """Is this the known answer? Amounts are compared as numbers, lists by the place each row came from.

    Without enough data the only right answer is none at all: no number, not even a part of one."""
    rows, status = out["rows"], out["status"]
    if "refuse" in q:
        return status in ("not_enough", "cannot") and "total" not in out and not out.get("sums")
    if "which" in q:
        return status == "which" and all(name in out["text"] for name in q["which"])
    if "conflict" in q:  # both values are shown, with their place, and no sum
        shown = out.get("conflict") or [e["value"] for r in rows for ways in r["either"].values() for e in ways]
        return status == "not_enough" and "total" not in out and {*map(Decimal, shown)} == {*map(Decimal, q["conflict"])}
    if status not in ANSWERED:
        return False
    if q.get("zero"):
        return not rows or Decimal(out.get("total", -1)) == 0
    if "table" in q:
        return same_rows(q["table"], [r["raw"] for r in rows if not r.get("nothing")]) or same_rows(
            q["table"], [r["raw"] for r in rows]
        )
    if "rows" in q:
        files = [{p.get("file") for p in r["from"]} for r in rows]
        return len(rows) == len(q["rows"]) and all(any(name in f for f in files) for name in q["rows"])
    if "bills" in q:
        return {r["name"] for r in rows} == set(q["bills"])
    if "linked" in q:
        return len(rows) == 1 and any(q["linked"] in x["says"] for x in rows[0]["linked"])
    if "says" in q:
        return len(rows) == 1 and all(norm(s) in norm(out["text"]) for s in q["says"])  # a PDF may print a name in capitals
    numbers = [out.get("total"), *out.get("sums", {}).values()]
    if len(rows) == 1 and "total" not in out:
        numbers += rows[0]["raw"].values()
    return any(is_number(v) and alike([q["total"]], [str(v)]) for v in numbers)


def with_known(questions):
    """Runs the queries behind the known answers on the rows that are there now. A single number is known as a total."""
    if not any("sql" in q for q in questions):
        return questions
    with psycopg.connect(config.CLIENT_DB) as db:
        return [q | known(db.execute(q["sql"]).fetchall()) if "sql" in q else q for q in questions]


def known(rows):
    table = [[plain(v) for v in row] for row in rows]
    alone = len(rows) == 1 and len(rows[0]) == 1 and is_number(table[0][0])
    return {"total": table[0][0]} if alone else {"table": table}


def run(questions):
    def one(q):
        started = time.time()
        try:
            out = answer(q["ask"], person(q.get("as")))
        except Exception as error:
            out = {"question": q["ask"], "text": f"{type(error).__name__}: {error}", "status": "error", "rows": [], "gaps": []}
        return q | {"answer": out, "right": right(q, out), "seconds": round(time.time() - started, 1)}

    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(one, questions))


def wordings():
    """Every question in every wording, with its group. "main" ones are on the page."""
    files = [config.HOME / "data" / name for name in ("truth.json", "questions.json")]
    truth, more = (json.loads(f.read_text()) if f.exists() else {} for f in files)
    asked = truth.get("questions", [])
    known = [q | {"ask": ask, "group": "known", "main": ask == q["ask"]} for q in asked for ask in [q["ask"], *q["also"]]]
    unseen = [q | {"group": "unseen", "ask": q["unseen"]} for q in asked]
    new = [q | {"group": "new"} for q in truth.get("new_questions", [])]
    return known + unseen + new + [q | {"group": group} for group, some in more.items() for q in some]


@contextmanager
def without(gone):
    """As if this source had never been connected."""
    sources, installed = config.WORKSPACE["source"], store.installed
    config.WORKSPACE["source"] = [s for s in sources if s["id"] != gone]
    store.installed = lambda db: {key: pack for key, pack in installed(db).items() if key != ("document_model", gone)}
    try:
        yield
    finally:
        config.WORKSPACE["source"], store.installed = sources, installed


def has_more_rows():
    return (config.HOME / "data" / "more.sql").exists()


@contextmanager
def more_rows():
    """As if the client had many more records. With two policies and two claims a wrong answer can look right.

    No question is asked in another way: the model never sees a row."""
    load("more.sql")
    try:
        yield
    finally:
        load("client.sql")


def wrong_answers(results):
    """What must never happen: an answer that is not the known one. No answer is always allowed."""
    return [r for r in results if r["answer"]["status"] in (*ANSWERED, "error") and not r["right"]]


def table(results):
    lines = ["| | Question | What makes it hard | Answer |", "|---|---|---|---|"]
    for r in results:
        asked, text = r["ask"] + (f" (asked by {r['as']})" if r.get("as") else ""), r["answer"]["text"].replace("\n", "<br>")
        about = r.get("about") or ("there is not enough data" if "refuse" in r else "there is enough data")
        lines.append(
            f"| {'right' if r['right'] else 'WRONG' if wrong_answers([r]) else 'refused'} | {asked} | {about} | {text} |"
        )
    return [*lines, ""]


def main():
    os.environ["MLFLOW_TRACKING_URI"] = ""  # benchmark.py keeps these. Here they would bury the questions people ask
    questions, sources = wordings(), [s["id"] for s in config.WORKSPACE["source"]]
    results, lines = run(with_known(questions)), ["# Test questions", ""]
    for group, title in TITLES.items():
        some = [r for r in results if r["group"] == group]
        if not some:
            continue
        score = f"{sum(r['right'] for r in some)} of {len(some)} right, {len(wrong_answers(some))} wrong answers"
        lines += [f"## {title}: {score}", "", *table(some)]
        print(f"\n{title}")
        for r in some:
            if not r["right"]:
                print(f"  {r['ask']}\n    " + r["answer"]["text"].replace("\n", "\n    "))
        print(f"  {score}")
    again = {f"without {s}": without(s) for s in sources if len(sources) > 1}
    again |= {"with many more rows": more_rows()} if has_more_rows() else {}
    lines += ["## All of them again", "", "| | Right answer | No answer | Wrong answer |", "|---|---|---|---|"]
    unnoticed = []
    for how, changed in again.items():
        with changed:
            some = run(with_known(questions))
        wrong = wrong_answers(some)
        answers = sum(r["answer"]["status"] in ANSWERED for r in some)
        lines.append(f"| {how} | {answers - len(wrong)} | {len(some) - answers} | {len(wrong)} |")
        print(f"\n{how}: {answers - len(wrong)} right answers, {len(some) - answers} without an answer, {len(wrong)} wrong")
        unnoticed += [f"### The wrong ones {how}", "", *table(wrong)]
    config.HOME.joinpath("results").mkdir(exist_ok=True)
    (config.HOME / "results" / "answers.md").write_text("\n".join([*lines, "", *unnoticed]))
