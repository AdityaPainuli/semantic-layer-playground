"""Asks every test question and compares the answer with the one worked out by hand in data/truth.json."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from semlayer import config
from semlayer.context.answer import answer, person


def right(q, out):
    """Is this the known answer? Amounts are compared as numbers, lists by the place each row came from."""
    rows, status = out["rows"], out["status"]
    if q.get("cannot"):
        return status == "cannot"
    if q.get("none"):
        return status == "none"
    if "which" in q:
        return status == "which" and all(name in out["text"] for name in q["which"])
    if "conflict" in q:
        shown = out.get("conflict") or [e["value"] for r in rows for ways in r["either"].values() for e in ways]
        same = {Decimal(v) for v in shown} == {Decimal(v) for v in q["conflict"]}
        return (
            same and "total" not in out and Decimal(out.get("without") or 0) == Decimal(q.get("without", out.get("without") or 0))
        )
    if "rows" in q:
        files = [{p.get("file") for p in r["from"]} for r in rows]
        return len(rows) == len(q["rows"]) and all(any(name in f for f in files) for name in q["rows"])
    if "linked" in q:
        return len(rows) == 1 and any(q["linked"] in x["says"] for x in rows[0]["linked"])
    if "says" in q:
        return len(rows) == 1 and all(s in out["text"] for s in q["says"])
    numbers = [out.get("total"), *out.get("sums", {}).values()]
    if len(rows) == 1 and "total" not in out:
        numbers += rows[0]["raw"].values()
    return any(is_number(v) and Decimal(str(v)) == Decimal(q["total"]) for v in numbers)


def is_number(v):
    return v is not None and str(v).replace(".", "", 1).isdigit()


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
    """Every question in three wordings, then other questions. Only the first two wordings were used to improve anything."""
    truth = json.loads((config.ROOT / "data" / "truth.json").read_text())
    known = [
        q | {"ask": ask, "group": "known", "main": ask == q["ask"]} for q in truth["questions"] for ask in [q["ask"], *q["also"]]
    ]
    unseen = [q | {"group": "unseen", "ask": q["unseen"]} for q in truth["questions"]]
    return known + unseen + [q | {"group": "new"} for q in truth["new_questions"]]


def main():
    results = run(wordings())
    titles = {
        "known": "Wordings I improved the prompts with",
        "unseen": "The same questions in wordings nobody had tried",
        "new": "Questions nobody had tried",
    }
    lines = ["# Test questions", ""]
    for group, title in titles.items():
        some = [r for r in results if r["group"] == group]
        good = f"{sum(r['right'] for r in some)} of {len(some)} right"
        lines += [f"## {title}: {good}", "", "| | Question | What makes it hard | Answer |", "|---|---|---|---|"]
        for r in some:
            asked, text = r["ask"] + (f" (asked by {r['as']})" if r.get("as") else ""), r["answer"]["text"].replace("\n", "<br>")
            lines.append(f"| {'right' if r['right'] else 'WRONG'} | {asked} | {r['about']} | {text} |")
        lines.append("")
    config.ROOT.joinpath("results").mkdir(exist_ok=True)
    (config.ROOT / "results" / "answers.md").write_text("\n".join(lines))
    for group, title in titles.items():
        some = [r for r in results if r["group"] == group]
        print(f"\n{title}")
        for r in some:
            print(f"{'right' if r['right'] else 'WRONG'}  {r['seconds']:5.1f}s  {r['ask']}")
            if not r["right"]:
                print("         " + r["answer"]["text"].replace("\n", "\n         "))
        print(f"{sum(r['right'] for r in some)} of {len(some)} right")
