"""After signing: new files are read with the signed mapping, and whatever nobody has explained yet is only reported."""

import shutil

import pytest

from semlayer import config
from semlayer.context.answer import answer
from semlayer.knowledge.store import system
from semlayer.onboarding import flow
from semlayer.packs import store
from tests.test_documents import data

ASK = "How many Skylark Mobile bills do we have?"


@pytest.fixture
def folder(signed, tmp_path, monkeypatch):
    """The PDF folder as a copy that a test can change. Afterwards everything is read from the real one again."""
    source = config.source("paper-bills")
    real = source["folder"]
    shutil.copytree(config.ROOT / real, tmp_path / "bills")
    monkeypatch.setitem(source, "folder", str(tmp_path / "bills"))
    assert look()["paper-bills"] == []
    yield tmp_path / "bills"
    source["folder"] = real
    look()


def look():
    with system() as db:
        return flow.changes(db, store.installed(db))


def count():
    out = answer(ASK)
    return int(out["total"]), out


def test_nothing_changed(signed):
    assert look() == {"client-db": [], "paper-bills": []}


def test_the_same_pdf_twice_is_read_once(folder):
    shutil.copy(folder / "skylark-1907-2026-12.pdf", folder / "scan of december.pdf")
    assert look()["paper-bills"] == ["skylark-1907-2026-12.pdf: the same file as scan of december.pdf, not read again"]
    assert count()[0] == 7


def test_a_second_print_of_a_bill_counts_once(folder):
    """A reminder is another file with the same bill in it."""
    bill = next(b for b in data.BILLS if data.file_name(b) == "skylark-2277-2026-11.pdf")
    page = data.LAYOUTS[2](bill, data.ACCOUNTS["SV"])
    page.text_at(18, 250, "This is a reminder")
    page.output(str(folder / "reminder.pdf"))
    assert look()["paper-bills"] == ["reminder.pdf: read"]
    total, out = count()
    assert total == 7
    assert any("stored more than once in the same source, counted once" in n for n in out["notes"])


def test_a_new_bill_in_a_known_layout_needs_no_onboarding(folder):
    bill = ("SV", "2026-12-07", "2027-01-06", "2027-01-26", "410.00", None, "doc")
    data.LAYOUTS[2](bill, data.ACCOUNTS["SV"]).output(str(folder / "january.pdf"))
    assert look()["paper-bills"] == ["january.pdf: read"]
    assert count()[0] == 8


def test_a_bill_that_is_gone_is_not_counted(folder):
    (folder / "skylark-2277-2026-10.pdf").unlink()
    assert look()["paper-bills"] == ["skylark-2277-2026-10.pdf: gone, its values are not used any more"]
    assert count()[0] == 6


def test_a_page_nobody_has_seen_before_is_held_and_the_answer_says_so(folder):
    page = data.Page()
    for n, line in enumerate(["Sahya Water", "Meter card", "Reading: 118", "Next visit: 04-01-2027"]):
        page.text_at(18, 24 + 9 * n, line)
    page.output(str(folder / "meter card.pdf"))
    assert look()["paper-bills"] == ["meter card.pdf: held: unknown layout, no mapping fits this page"]
    total, out = count()
    assert total == 7 and out["status"] == "partial"
    assert any("meter card.pdf is held and not counted" in g for g in out["gaps"])


def test_a_new_column_is_reported_and_not_used(signed, owner):
    owner("alter table inv_mst add late_fee numeric", "alter table inv_mst drop late_fee")
    assert look()["client-db"] == ["inv_mst.late_fee: new, not used until someone says what it means"]
    assert "late_fee" not in str(answer(ASK)["sql"])


def test_a_lost_column_is_reported(signed, owner):
    owner("alter table txn rename mode to paid_how", "alter table txn rename paid_how to mode")
    assert look()["client-db"] == [
        "txn.mode: gone, its word is paused until someone approves a new place for it",
        "txn.paid_how: new, not used until someone says what it means",
    ]
