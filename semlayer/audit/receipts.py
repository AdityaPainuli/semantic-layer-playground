"""What was read, by whom, and which exact versions an answer depends on."""

import json

from semlayer.knowledge.store import system


def fact_read(actor, purpose, cls, words, only_rows):
    """Written before the read, so a read that fails is on record too."""
    with system() as db:
        db.execute(
            "insert into fact_reads (actor, role, purpose, class, words, only_rows) values (%s, %s, %s, %s, %s, %s)",
            [actor["name"], actor["role"], purpose, cls, sorted(words), only_rows],
        )


def decision(out):
    """The question, the answer with everything it leaned on, and the fingerprint of every pack in use."""
    kept = {k: out.get(k) for k in ("status", "text", "total", "conflict", "notes", "gaps", "rows", "sql")}
    with system() as db:
        db.execute(
            "insert into decision_receipts (actor, question, request, answer, packs) values (%s, %s, %s, %s, %s)",
            [
                out["actor"]["name"],
                out["question"],
                json.dumps(out["request"]),
                json.dumps(kept, default=str),
                json.dumps(out["packs"]),
            ],
        )
