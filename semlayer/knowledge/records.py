"""The only writer of values read from documents, and the views questions read them through.

Every value is stored as what one document says: the value, the words on the page and the place. Nothing is
overwritten. A newer reading of the same file withdraws the older one.
"""

import json

from semlayer.context.facts import q
from semlayer.packs.mapping import words_in
from semlayer.readers.bind import as_records, read
from semlayer.values import masked, snake

CASTS = {"money": "numeric", "decimal": "numeric", "date": "date", "int": "int", "bool": "boolean"}


def write(db, source, name, sha, found, reasons, page_text, m, mapping_sha, domain):
    """One document, all or nothing. A full account number is not stored anywhere, not even in the page text."""
    secret = {f.quote for f in found if domain.type_of(m["records"][f.record]["class"], f.word) == "masked_ref"}
    for number in secret:
        page_text = page_text.replace(number, masked(number))
    with db.transaction():
        # Reading a file again replaces what was read from it before.
        db.execute("update record_assertions set withdrawn_at = now() where withdrawn_at is null and file = %s", [sha])
        db.execute(
            "insert into files (sha256, source, name, status, reasons, mapping) values (%s, %s, %s, %s, %s, %s) "
            "on conflict (sha256) do update set name = excluded.name, status = excluded.status, reasons = excluded.reasons, mapping = excluded.mapping, read_at = now()",
            [sha, source, name, "held" if reasons else "read", json.dumps(reasons), mapping_sha],
        )
        db.execute(
            "insert into passages values (%s, 1, %s) on conflict (file, page) do update set text = excluded.text",
            [sha, page_text],
        )
        if reasons:
            return
        ids = {}
        records = as_records(found, m, domain)
        for alias, (identity, _) in records.items():
            cls = m["records"][alias]["class"]
            ids[alias] = db.execute(
                "insert into records (class, identity) values (%s, %s) on conflict (class, identity) do update set class = excluded.class returning id",
                [cls, json.dumps(identity)],
            ).fetchone()["id"]
        for f in found:
            db.execute(
                "insert into record_assertions (record, file, word, value, page, quote, box, matched_by, trust, mapping) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    *(ids[f.record], sha, f.word, str(f.value), f.page, masked(f.quote) if f.quote in secret else f.quote),
                    *(list(f.box), f.matched_by, m["trust"], mapping_sha),
                ],
            )
        for alias, about in m["records"].items():
            for ref, to in about.get("links", {}).items():
                db.execute(
                    "insert into record_links values (%s, %s, %s, %s) on conflict (record, ref, file) do update set to_record = excluded.to_record",
                    [ids[alias], ref, ids[to], sha],
                )


def read_documents(db, connector, m, mapping_sha, domain):
    """Read every file that is new, changed, or was read with an older mapping. Says what happened to each."""
    known = {r["sha256"]: r for r in db.execute("select * from files where source = %s", [connector.id])}
    here, out = {}, []
    for path in connector.files():
        sha = connector.sha(path)
        if sha in here:
            out.append({"file": path.name, "says": f"the same file as {here[sha]}, not read again", "held": []})
            continue
        here[sha], old = path.name, known.get(sha)
        if old and old["mapping"] == mapping_sha and old["status"] != "gone":
            db.execute("update files set name = %s where sha256 = %s", [path.name, sha])
            continue
        found, reasons, text = read(path, m, domain)
        write(db, connector.id, path.name, sha, found, reasons, text, m, mapping_sha, domain)
        out.append({"file": path.name, "says": f"held: {'; '.join(reasons)}" if reasons else "read", "held": reasons})
    for sha, old in known.items():
        if sha not in here and old["status"] != "gone":
            db.execute("update record_assertions set withdrawn_at = now() where withdrawn_at is null and file = %s", [sha])
            db.execute("update files set status = 'gone' where sha256 = %s", [sha])
            if old["name"] not in here.values():
                out.append({"file": old["name"], "says": "gone, its values are not used any more", "held": []})
    return out


def create_views(db, domain):
    """One view per class, with ontology words as columns. The stored rows stay the same whatever the classes are."""
    db.execute("drop schema if exists views cascade; create schema views")
    for cls in domain.classes:
        words = [s for w, f in domain.classes[cls]["fields"].items() if "derived" not in f for s in domain.spell(cls, w)]
        columns = [
            f"(max(a.value) filter (where a.word = '{w}'))::{CASTS.get(domain.type_of(cls, w), 'text')} as {q(w)}" for w in words
        ]
        links = [
            f"(select l.to_record from record_links l where l.record = a.record and l.file = a.file and l.ref = '{ref}') as {q(ref)}"
            for ref in domain.refs(cls)
        ]
        db.execute(
            f"create view views.{q(snake(cls))} as select a.record, f.name as file, {', '.join(columns + links)} "
            "from record_assertions a join records r on r.id = a.record join files f on f.sha256 = a.file "
            f"where r.class = '{cls}' and a.withdrawn_at is null and f.status = 'read' group by a.record, a.file, f.name"
        )


def view_mapping(domain, m):
    """How to query what was read from documents: the same mapping form, pointing at our own views."""
    records, tables = {}, {}
    for alias, about in m["records"].items():
        cls = about["class"]
        view = snake(cls)
        links = {
            ref: {"to": snake(domain.refs(cls)[ref]), "on": {ref: "record", "file": "file"}} for ref in about.get("links", {})
        }
        columns = {s: [s] for w in words_in(m, alias) for s in domain.spell(cls, w)}
        old = tables.get(view, {}).get("columns", {})
        records[view] = {"class": cls, "links": records.get(view, {}).get("links", {}) | links}
        tables[view] = {"from": f"views.{view}", "row_key": ["record", "file"], "columns": old | columns}
    return {"source": m["source"], "locale": m["locale"], "records": records, "tables": tables, "trust": m["trust"]}


def quotes(db, record, file):
    """What the page says for each word of one record."""
    rows = db.execute(
        "select a.word, a.value, a.quote, a.page, a.box, a.matched_by from record_assertions a join files f on f.sha256 = a.file where a.record = %s and f.name = %s and a.withdrawn_at is null order by a.id",
        [record, file],
    ).fetchall()
    return {r.pop("word"): r for r in rows}
