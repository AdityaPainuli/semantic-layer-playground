"""What was read, by whom, and which exact versions an answer depends on."""

import json

from semlayer.audit.steps import this_question
from semlayer.knowledge.store import system


def fact_read(actor, purpose, cls, words, only_rows):
    """Written before the read, so a read that fails is on record too."""
    with system() as db:
        db.execute(
            "insert into fact_reads (question_id, actor, role, purpose, class, words, only_rows) "
            "values (%s, %s, %s, %s, %s, %s, %s)",
            [this_question(), actor["name"], actor["role"], purpose, cls, sorted(words), only_rows],
        )


def decision(out):
    """The question, the answer with everything it leaned on, and the fingerprint of every pack in use."""
    kept = {
        k: out.get(k)
        for k in ("status", "stopped_at", "stopped_because", "text", "total", "conflict", "notes", "gaps", "rows", "sql")
    }
    with system() as db:
        db.execute(
            "insert into decision_receipts (question_id, actor, question, request, answer, packs) values (%s, %s, %s, %s, %s, %s)",
            [
                this_question(),
                out["actor"]["name"],
                out["question"],
                json.dumps(out["request"]),
                json.dumps(kept, default=str),
                json.dumps(out["packs"]),
            ],
        )
