"""Commands.

semlayer setup                       create our tables and load the made-up client database
semlayer onboard <source>            Name, Link, Compare, then the simulated admin reviews, then Check and Sign
semlayer ask "question" [--as NAME]  ask as the admin, or as a member of the workspace
semlayer changes                     what is different in the sources since they were signed. Reads new PDFs
semlayer eval                        run every test question, then all of them again with one source missing or more rows
semlayer run                         all of the above, from nothing
semlayer web                         the page on http://127.0.0.1:8060
semlayer mlflow                      MLflow on http://127.0.0.1:5050, to look inside a question and compare runs
semlayer benchmark [--without <source>] [--more-rows]  every test question once more, kept in MLflow with all its steps

WORKSPACE_FOLDER=insurance in front of any of these runs it on the insurance set.
"""

import json
import sys
import time

from semlayer import config
from semlayer.audit import steps
from semlayer.knowledge import store as knowledge
from semlayer.onboarding import dictionary, flow
from semlayer.onboarding.simulated import NAME, Admin, scored
from semlayer.packs import store


def onboard(name, say=print):
    """One source from start to signed, with the simulated admin in the person's chair. With a data dictionary there is nothing
    to guess and nothing to review."""
    if dictionary.path().exists():
        return None, [], dictionary.onboard(name, say)
    with knowledge.system() as db:
        installed = store.installed(db)
    record = flow.suggestions(flow.start(name), installed, say)
    admin = Admin(installed)
    admin.review(record)
    s = scored(record)
    say(
        f"Review: the simulated admin found {len(s['right'])} suggestions right, corrected {len(s['corrected'])}, turned down {len(s['extra'])}"
    )
    for id, was, now in [*s["corrected"], *s["extra"]]:
        say(f"  {id}: was {json.dumps(was, ensure_ascii=False)}, now {json.dumps(now, ensure_ascii=False)}")
    if theirs := admin.compared(record):
        suggested, there = (sum(found[n] for found in theirs) for n in (1, 2))
        say(f"Of {len(theirs)} words and links in the ontology that came with the data:")
        say(f"  {suggested} suggested right, {there} there after the review")
    say("Check: the gates")
    gates, packs = flow.check(record, installed, admin.owner)
    for g in gates:
        say(f"  {'pass' if g['ok'] else 'FAIL'}  {g['gate']}: {g['says']}")
    if not all(g["ok"] for g in gates):
        raise SystemExit(f"{name} was not signed")
    say("Sign: " + ", ".join(f"{p['kind']} {p['id']}@{p['version']}" for p in packs))
    with knowledge.system() as db:
        for f in flow.sign(db, record, packs, NAME):
            say(f"  {f['file']}: {f['says']}")
    return record, gates, packs


def beside_theirs(theirs):
    """What the model found of the ontology that came with the data, as a table."""
    lines = ["# Their ontology, word by word", "", "| Theirs | Suggested right | There after the review |", "|---|---|---|"]
    return "\n".join([*lines, *(f"| {word} | {'yes' if s else 'no'} | {'yes' if n else 'no'} |" for word, s, n in theirs), ""])


def show_answer(out):
    from semlayer.context.wording import title

    print(f"\n{out.get('short', out['text'])}\n")
    if out["rows"] and out["status"] == "not_enough":
        print("  Records in doubt:")
    for r in out["rows"]:
        print(f"  {r['name']}: {', '.join(f'{title(k)} {v}' for k, v in r['shown'].items())}")
        for place in r["from"]:
            print(f"      from {place.get('file') or place['source'] + ', ' + place['table'] + ' ' + place['row']}")
        for x in r["linked"]:
            print(f"      {x['class'].lower()} {x['says']} ({x['because']})")
        for name in r["without"]:
            print(f"      no {name} found")
    for note in [*out["notes"], *out["gaps"]]:
        print(f"  {note}")


def main():
    command, *rest = sys.argv[1:] or ["help"]
    started = time.time()
    if command in ("onboard", "ask", "changes", "eval", "benchmark", "web"):
        knowledge.tables()
    if command == "setup":
        knowledge.reset()
        print("Our tables are ready and the client's database is loaded")
    elif command == "onboard" and rest:
        onboard(rest[0])
        print(f"{time.time() - started:.0f} s")
    elif command == "ask" and rest:
        from semlayer.context.answer import answer, person

        who = rest[rest.index("--as") + 1] if "--as" in rest else None
        show_answer(answer(rest[0], person(who)))
    elif command == "changes":
        with knowledge.system() as db:
            for source, found in flow.changes(db, store.installed(db)).items():
                print(f"{source}: " + ("\n  ".join(["", *found]) if found else "nothing changed"))
    elif command == "eval":
        from semlayer.evaluate import main as evaluate

        evaluate()
    elif command == "run":
        knowledge.reset()
        results = config.HOME / "results"
        results.mkdir(exist_ok=True)
        for source in config.WORKSPACE["source"]:
            print(f"\n== {source['id']}")
            record, _, _ = onboard(source["id"])
            if record and (theirs := Admin({}).compared(record)):
                (results / "ontology.md").write_text(beside_theirs(theirs))
        with knowledge.system() as db:
            for (kind, id), pack in store.installed(db).items():  # a copy to read, the signed ones are in Postgres
                path = results / f"{kind}.{id}.json"
                first = {k: pack[k] for k in ("schema", "kind", "id", "version", "title", "description") if k in pack}
                path.write_text(json.dumps(first | pack, indent=2, ensure_ascii=False) + "\n")
        from semlayer.evaluate import main as evaluate

        evaluate()
    elif command == "web":
        import uvicorn

        steps.keeper()  # if MLflow is switched on and not there, it says so now
        uvicorn.run("semlayer.web.app:app", host="127.0.0.1", port=8060)
    elif command == "mlflow":
        from semlayer.benchmark import screen

        screen()
    elif command == "benchmark":
        from semlayer.benchmark import main as benchmark

        benchmark(rest[rest.index("--without") + 1] if "--without" in rest else None, "--more-rows" in rest)
        print(f"{time.time() - started:.0f} s")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
