"""Both sources go through the same stops, and nothing is signed that does not hold."""

import copy
import json

import pytest

from semlayer import config
from semlayer.knowledge.store import system
from semlayer.onboarding import build, flow, simulated
from semlayer.packs import mapping, store
from semlayer.packs.domain import Domain
from semlayer.packs.envelope import fingerprint

DB, PDF, DOMAIN = "client-db", "paper-bills", config.WORKSPACE["domain"]


def failed(gates):
    return [g["gate"] for g in gates if not g["ok"]]


def test_every_gate_passes_for_both_sources(signed):
    for _, gates, packs in signed.values():
        assert not failed(gates)
        assert packs


def test_the_second_source_extends_the_ontology_and_keeps_its_words(signed, domain):
    before = Domain(next(p for p in signed[DB][2] if p["kind"] == "domain"))
    assert domain.pack["version"] == "1.1.0"
    for cls in before.classes:
        for word, kind in before.words(cls).items():
            assert domain.type_of(cls, word) == kind


def test_the_ontology_names_no_table_column_or_label(signed, packs):
    record_db, record_pdf = signed[DB][0], signed[PDF][0]
    said = json.dumps(packs[("domain", DOMAIN)]["body"])
    for table, about in record_db["profile"]["tables"].items():
        for column in about["columns"]:
            assert f"{table}.{column}" not in said
    for d in build.labels(record_pdf):
        if ":" in d["about"] and " " in d["label"]:
            assert f'"{d["label"]}"' not in said


def test_every_word_is_mapped_or_listed_as_missing_in_every_source(packs, domain):
    maps = {id: p for (kind, id), p in packs.items() if kind == "document_model"}
    assert set(maps) == {DB, PDF}
    for pack in maps.values():
        assert mapping.check(domain, pack) == []


def test_a_forgotten_word_stops_the_signature(packs, domain):
    pack = copy.deepcopy(packs[("document_model", DB)])
    word = next(iter(pack["body"]["not_mapped"]))
    del pack["body"]["not_mapped"][word]
    assert mapping.check(domain, pack) == [f"{word}: not mapped, and not listed as missing"]


def test_the_same_answers_build_the_same_packs_after_the_samples_are_gone(signed):
    record, _, packs = signed[DB]
    again = build.build(json.loads(json.dumps(flow.without_samples(record))), {})
    assert [fingerprint(p) for p in again] == [fingerprint(p) for p in packs]


def test_no_sample_values_are_kept_after_signing(signed):
    with system() as db:
        for r in db.execute("select record from onboarding_records").fetchall():
            for table in r["record"]["profile"].get("tables", {}).values():
                assert table["first_rows"] == [] and all(c["samples"] == [] for c in table["columns"].values())
            for layout in r["record"]["profile"].get("layouts", []):
                assert all(label["samples"] == [] for label in layout["labels"].values())


def test_a_link_that_is_left_out_fails_the_check(signed):
    """If the admin says a column is a plain number, the rule that needs the link cannot be built."""
    record = copy.deepcopy(signed[DB][0])
    link = next(d for d in record["decisions"] if d["id"].startswith("link:") and "options" in d)
    record["answers"][link["id"]] = None
    gates, packs = flow.check(record, {})
    assert failed(gates) and not packs


def test_an_open_question_stops_the_signature(signed):
    record = copy.deepcopy(signed[DB][0])
    del record["answers"]["access"]
    gates, _ = flow.check(record, {})
    assert failed(gates) == ["Every question is answered"]


def test_a_wrong_label_is_caught_on_the_held_back_pages(signed):
    """Point a due date at another label with a date in it, and the pages the mapping never saw give it away."""
    record, _, packs = signed[PDF]
    first = {(p["kind"], p["id"]): p for p in signed[DB][2]}
    record = copy.deepcopy(record)
    owner = simulated.Admin(first).owner
    amount = next(
        d
        for d in build.labels(record)
        if record["answers"][d["id"]]["word"] and record["answers"][d["id"]]["word"].startswith("amount")
    )
    other = next(
        d
        for d in build.labels(record)
        if d["layout"] == amount["layout"] and record["answers"][d["id"]]["word"] is None and "charges" in d["label"].lower()
    )
    record["answers"][other["id"]], record["answers"][amount["id"]] = record["answers"][amount["id"]], {"word": None}
    gates, _ = flow.check(record, first, owner)
    assert "Pages the mapping never saw are read right" in failed(gates)


def test_a_changed_pack_is_refused(signed):
    with system() as db:
        db.execute("update pack_revisions set pack = jsonb_set(pack, '{title}', '\"changed\"') where kind = 'governance'")
        with pytest.raises(store.Refused, match="changed after it was signed"):
            store.installed(db)
        db.rollback()


def test_a_pack_signed_by_someone_else_is_refused(signed):
    with system() as db:
        db.execute("update pack_signatures set public_key = repeat('0', 64)")
        with pytest.raises(store.Refused, match="not signed by this workspace's admin"):
            store.installed(db)
        db.rollback()


def test_access_rules_can_only_get_tighter(packs, domain):
    from semlayer.governance.policy import tighter

    pack = copy.deepcopy(packs[("governance", DOMAIN)])
    pack["body"]["actions"].append("write")
    assert tighter(pack, domain) == ["write is not allowed"]


def test_most_suggestions_stand_as_they_are(signed):
    """The model does the drafting. If a person had to redo a fifth of it, something is wrong with the prompts."""
    for record, _, _ in signed.values():
        s = simulated.scored(record)
        assert len(s["right"]) >= 0.8 * len(record["decisions"])
