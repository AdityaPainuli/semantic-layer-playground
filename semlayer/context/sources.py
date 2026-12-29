"""Turns signed mappings into sources a question can read. Stops reading a word when its column is gone."""

from semlayer import config
from semlayer.audit.steps import note, step
from semlayer.connectors import connect
from semlayer.context.facts import Source
from semlayer.knowledge.records import view_mapping
from semlayer.knowledge.store import system
from semlayer.packs.mapping import pause


def database_place(id):
    def place(m, alias, row):
        return {"source": id, "table": m["tables"][alias]["from"], "row": row}

    return place


def document_place(id):
    def place(m, alias, row):
        record, _, file = row.partition(" ")
        return {"source": id, "file": file, "record": int(record)}

    return place


def live(connector, pack):
    """The client's database, through its mapping. Returns the source and the words that are paused."""
    try:
        columns = {t: set(c) for t, c in connector.snapshot().items()}
    except Exception:  # it is down. The query will fail too, and the answer will say so
        columns = None
    whole = pack["body"]
    pack, gone = pause(pack, columns) if columns is not None else (pack, [])
    place = database_place(connector.id)
    return Source(connector.id, pack["body"], connector.run, place, whole["trust"], whole, live=True), gone


def stored(id, pack, domain):
    """Values read from documents, in our own Postgres."""

    def run(query, params):
        with system() as db:
            return db.execute(query, params).fetchall()

    return Source(id, view_mapping(domain, pack["body"]), run, document_place(id), pack["body"]["trust"])


@step("open the sources")
def open_sources(domain, packs):
    """Every source with a signed mapping: (sources, gaps to tell the person about)."""
    signed = {id for kind, id in packs if kind == "document_model"}
    out, gaps = [], [{"source": s["id"], "unsigned": True} for s in config.WORKSPACE["source"] if s["id"] not in signed]
    for (kind, id), pack in packs.items():
        if kind != "document_model":
            continue
        connector = connect(id)
        if connector.mode == "live":
            source, gone = live(connector, pack)
            gaps += [
                {
                    "source": id,
                    "paused": word,
                    "why": f"{column} is no longer in {id}, so {word} is not read there until someone approves the change",
                }
                for word, column in gone
            ]
            out.append(source)
        else:
            out.append(stored(id, pack, domain))
            gaps += waiting(connector)
    note(sources=[s.id for s in out], gaps=gaps)
    return out, gaps


def waiting(connector):
    """Files that are not in the answers: held because nobody could read them, or changed since the folder was last read."""
    with system() as db:
        known = db.execute(
            "select f.*, coalesce(p.text, '') as text from files f left join passages p on p.file = f.sha256 and p.page = 1 "
            "where source = %s and status <> 'gone' order by name",
            [connector.id],
        ).fetchall()
    here, read = connector.snapshot(), {r["sha256"] for r in known}
    held = [(r["name"], f"is held, {'; '.join(r['reasons'])}", r["text"]) for r in known if r["status"] == "held"]
    new = [(name, "is new or changed, and has not been read yet", "") for name, sha in here.items() if sha not in read]
    gone = [(r["name"], "is no longer in the folder", r["text"]) for r in known if r["sha256"] not in here.values()]
    return [{"source": connector.id, "file": name, "why": f"{name} {why}", "text": text} for name, why, text in held + new + gone]
