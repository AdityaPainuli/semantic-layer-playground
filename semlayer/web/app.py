"""The page: review what the model suggested, see the ontology beside every mapping, and ask questions."""

import io
import os

import pypdfium2
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse

from semlayer import config
from semlayer.connectors import connect
from semlayer.context.answer import answer, found_at, person
from semlayer.context.rules import words_of
from semlayer.evaluate import wordings
from semlayer.knowledge import store as knowledge
from semlayer.models.router import NoModel, NotAllowed
from semlayer.onboarding import dictionary, flow
from semlayer.onboarding.build import Problem
from semlayer.onboarding.simulated import NAME, Admin
from semlayer.packs import store
from semlayer.packs.domain import Domain
from semlayer.packs.envelope import fingerprint
from semlayer.values import PARTS, TYPES

WAYS = ("form", "query")  # the model fills in a form, or it writes a query in words of the ontology

app = FastAPI(title="semantic-layer-playground")


@app.exception_handler(NoModel)
@app.exception_handler(NotAllowed)
@app.exception_handler(Problem)
@app.exception_handler(store.Refused)
def explain(request: Request, error: Exception):
    return JSONResponse({"error": str(error)[:1].upper() + str(error)[1:]}, 409)


@app.get("/")
def page():
    return FileResponse(config.ROOT / "semlayer" / "web" / "page.html")


# ---------- onboarding ----------


def saved(db, id):
    row = db.execute("select stage, record from onboarding_records where source = %s", [id]).fetchone()
    return (row["stage"], row["record"]) if row else (None, None)


def draft(id):
    """The record of a source that is still open. What was signed can only be changed by starting again."""
    if id not in [s["id"] for s in config.WORKSPACE["source"]]:
        raise HTTPException(404)
    with knowledge.system() as db:
        stage, record = saved(db, id)
        packs = store.installed(db)
    if not record or stage == "signed":
        raise Problem(f"{id} has no open suggestions")
    return record, packs


def keep(record, stage):
    with knowledge.system() as db:
        flow.save(db, record, stage)
    return {"stage": stage, "record": record}


@app.get("/api/state")
def state():
    with knowledge.system() as db:
        sources, by_dictionary = [], dictionary.path().exists() and store.installed(db)
        for s in config.WORKSPACE["source"]:
            stage, record = ("signed", None) if by_dictionary else saved(db, s["id"])
            c = connect(s["id"])
            sources.append({"id": s["id"], "connector": s["connector"], "mode": c.mode, "stage": stage, "record": record})
        files = db.execute("select name, source, status, reasons from files where status <> 'gone' order by name").fetchall()
    asked = [{k: q.get(k) for k in ("ask", "as", "about")} for q in wordings() if q.get("main")]
    return {
        "workspace": {k: v for k, v in config.WORKSPACE.items() if k != "source"},
        "model": bool(os.getenv("LLM_API_KEY")),
        "sources": sources,
        "files": files,
        "questions": asked,
        "way": os.getenv("FLOW", "form"),
        "types": {k: {"name": t[2], "parts": list(PARTS.get(k, {}))} for k, t in TYPES.items()},
    }


@app.post("/api/sources/{id}/suggest")
def suggest(id: str):
    if dictionary.path().exists():
        return {"stage": "signed", "packs": [name(p) for p in dictionary.onboard(id, lambda _: None)]}
    with knowledge.system() as db:
        packs, (stage, _) = store.installed(db), saved(db, id)
    if stage == "signed":
        raise Problem(f"{id} is signed. Start over to do it again")
    if id != config.WORKSPACE["source"][0]["id"] and not packs:
        raise Problem("the first source has to be signed before the second one can be matched to its words")
    return keep(flow.suggestions(flow.start(id), packs), "suggested")


@app.post("/api/sources/{id}/answers")
def answers(id: str, said: dict):
    record, _ = draft(id)
    ids = {d["id"] for d in record["decisions"]}
    for key, value in said.items():
        if key in ids:
            record["answers"][key], record["by"][key] = value, "you"
    flow.follow_ups(record)
    return keep(record, "suggested")


@app.post("/api/sources/{id}/simulate")
def simulate(id: str):
    record, packs = draft(id)
    return keep(Admin(packs).review(record), "suggested")


@app.post("/api/sources/{id}/check")
def check(id: str):
    record, packs = draft(id)
    gates, new = flow.check(record, packs, Admin(packs).owner)
    return {"gates": gates, "packs": [name(p) for p in new]}


@app.post("/api/sources/{id}/sign")
def sign(id: str):
    record, packs = draft(id)
    gates, new = flow.check(record, packs, Admin(packs).owner)
    if not all(g["ok"] for g in gates):
        raise Problem("a check failed, so this cannot be signed")
    signer = "you" if "you" in record["by"].values() else NAME
    with knowledge.system() as db:
        read = flow.sign(db, record, new, signer)
    return {"packs": [name(p) for p in new], "read": read}


@app.post("/api/changes")
def changes():
    with knowledge.system() as db:
        packs = store.installed(db)
        return flow.changes(db, packs) if packs else {}


@app.post("/api/reset")
def reset():
    """Only our own tables, and the made-up client database is loaded again."""
    knowledge.reset()
    return {}


def name(p):
    return f"{p['kind']} {p['id']}@{p['version']}"


# ---------- the ontology beside its mappings ----------


@app.get("/api/ontology")
def ontology():
    with knowledge.system() as db:
        packs = store.installed(db)
        signed = db.execute("select sha256, signer, signed_at from pack_signatures").fetchall()
    if not packs:
        return {"packs": []}
    who = {s["sha256"]: s for s in signed}
    domain = Domain(packs[("domain", config.WORKSPACE["domain"])])
    maps = {id: p["body"] for (kind, id), p in packs.items() if kind == "document_model"}
    classes = []
    for cls, spec in domain.classes.items():
        words = []
        for word, f in spec["fields"].items():
            if "derived" in f:
                continue
            words.append({"word": word, "type": f["type"], "about": f.get("description", ""), "values": f.get("values")})
        words += [{"word": ref, "type": f"link to {to}", "about": ""} for ref, to in domain.refs(cls).items()]
        for w in words:
            w["at"] = {id: found_at(m, domain, cls, w["word"]) for id, m in maps.items()}
        for metric, m in domain.metrics.items():
            if m["of"] == cls:
                words.append(
                    {"word": metric, "type": m["type"], "about": m["description"], "worked_out": sorted(words_of(m["value"]))}
                )
        words += [
            {"word": term, "type": "yes or no", "about": t["definition"], "worked_out": []}
            for term, t in domain.terms_of(cls).items()
        ]
        key = [
            (domain.field(cls, w).get("derived") or {"args": [{"path": w}]})["args"][0]["path"] for w in spec["identity"]["key"]
        ]
        classes.append({"class": cls, "about": spec["description"], "key": key, "words": words})
    listed = [
        {
            "name": name(p),
            "sha": fingerprint(p),
            "signer": who[fingerprint(p)]["signer"],
            "at": who[fingerprint(p)]["signed_at"],
            "pack": p,
        }
        for p in packs.values()
    ]
    rules = [r for r in domain.relations.values() if "match_steps" in r]
    return {
        "packs": listed,
        "sources": list(maps),
        "classes": classes,
        "rules": rules,
        "aliases": domain.pack["body"]["vocabulary"]["aliases"],
    }


# ---------- questions ----------


@app.post("/api/ask")
def ask(said: dict):
    question = str(said.get("question", "")).strip()
    if not question:
        raise Problem("ask something")
    with knowledge.system() as db:
        if ("domain", config.WORKSPACE["domain"]) not in store.installed(db):
            raise Problem("nothing is signed yet, so there are no words to ask with")
    if said.get("way") not in (None, *WAYS):
        raise Problem(f"there are only these ways to answer: {', '.join(WAYS)}")
    return answer(question, person(said.get("as")), said.get("way"))


# ---------- the page behind a value ----------


def document(file):
    for s in config.WORKSPACE["source"]:
        if s["connector"] == "documents":
            path = next((p for p in connect(s["id"]).files() if p.name == file), None)
            if path:
                return path
    raise HTTPException(404)


@app.get("/api/documents/{file}")
def boxes(file: str):
    pdf = pypdfium2.PdfDocument(document(file))
    width, height = pdf[0].get_size()
    pdf.close()
    with knowledge.system() as db:
        found = db.execute(
            "select a.word, a.value, a.quote, a.box, a.matched_by, r.class from record_assertions a join records r on r.id = a.record "
            "join files f on f.sha256 = a.file where f.name = %s and a.withdrawn_at is null order by a.id",
            [file],
        ).fetchall()
    return {"file": file, "width": width, "height": height, "found": found}


@app.get("/api/documents/{file}/page.png")
def picture(file: str):
    pdf, out = pypdfium2.PdfDocument(document(file)), io.BytesIO()
    pdf[0].render(scale=2).to_pil().save(out, "PNG")
    pdf.close()
    return Response(out.getvalue(), media_type="image/png")
