"""Turns signed mappings into sources a question can read. Stops reading a word when its column is gone."""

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
    pack, gone = pause(pack, columns) if columns is not None else (pack, [])
    return Source(connector.id, pack["body"], connector.run, database_place(connector.id), pack["body"]["trust"]), gone


def stored(id, pack, domain):
    """Values read from documents, in our own Postgres."""

    def run(query, params):
        with system() as db:
            return db.execute(query, params).fetchall()

    return Source(id, view_mapping(domain, pack["body"]), run, document_place(id), pack["body"]["trust"])


def open_sources(domain, packs):
    """Every source with a signed mapping: (sources, gaps to tell the person about)."""
    out, gaps = [], []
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
            with system() as db:
                for r in db.execute("select name, reasons from files where source = %s and status = 'held' order by name", [id]):
                    gaps.append(
                        {
                            "source": id,
                            "held": r["name"],
                            "why": f"{r['name']} is held and not counted: {'; '.join(r['reasons'])}",
                        }
                    )
    return out, gaps
