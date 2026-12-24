"""A page that does not fit is held, with the reason, and nothing on it is used."""

import importlib.util

import pytest

from semlayer import config
from semlayer.readers.bind import as_records, read

spec = importlib.util.spec_from_file_location("make_data", config.ROOT / "data" / "make_data.py")
data = importlib.util.module_from_spec(spec)
spec.loader.exec_module(data)
BILL = next(b for b in data.BILLS if b[5] == "KV-2611-9118")


@pytest.fixture
def look(packs, domain, tmp_path):
    m = packs[("document_model", "paper-bills")]["body"]

    def run(page):
        page.output(str(tmp_path / "bill.pdf"))
        found, reasons, _ = read(tmp_path / "bill.pdf", m, domain)
        return as_records(found, m, domain) if found else {}, reasons

    return run


def bill(**changes):
    return data.kaveri(BILL, data.ACCOUNTS["KA"])


def test_a_page_with_a_known_layout_is_read(look):
    records, reasons = look(bill())
    assert not reasons and records


def test_a_scan_is_held(look):
    page = data.Page()
    page.rect(20, 20, 100, 100, "F")
    page.footer = lambda: None
    records, reasons = look(page)
    assert not records and "scan" in reasons[0]


def test_an_unknown_layout_is_held(look):
    page = data.Page()
    for n, line in enumerate(["Some Other Company", "Statement", "To pay: Rs. 10.00", "Before: 01-01-2027"]):
        page.text_at(18, 24 + 9 * n, line)
    records, reasons = look(page)
    assert not records and reasons == ["unknown layout, no mapping fits this page"]


def test_a_stamp_holds_the_page(look):
    page = bill()
    page.text_at(80, 200, "VOID", 60, True)
    assert look(page)[1] == ["stamped VOID"]


def test_two_different_values_for_one_label_hold_the_page(look):
    page = bill()
    page.text_at(18, 150, "Net amount payable: Rs. 5.00")
    assert "printed more than once, with different values" in look(page)[1][0]


def test_another_currency_holds_the_page(look, monkeypatch):
    monkeypatch.setattr(data, "rupees", lambda amount, sign="": f"$ {amount}")
    assert "is in USD, this mapping expects INR" in look(bill())[1][0]


def test_a_missing_amount_holds_the_page(look, monkeypatch):
    monkeypatch.setattr(data, "rupees", lambda amount, sign="": "")
    assert "found" in look(bill())[1][0]


def test_a_second_reader_has_to_see_the_same_text(packs, domain, tmp_path):
    from dataclasses import replace

    from semlayer.readers.bind import bind, verify
    from semlayer.readers.pdf_text import read as pieces

    path = tmp_path / "bill.pdf"
    bill().output(str(path))
    found, _ = bind(pieces(path), packs[("document_model", "paper-bills")]["body"], domain)
    assert verify(path, found) == []
    assert "a second reader does not see '1.00'" in verify(path, [replace(found[0], quote="1.00")])[0]


def test_no_full_account_number_is_stored(signed):
    from semlayer.knowledge.store import system

    with system() as db:
        kept = " ".join(str(r) for t in ("record_assertions", "passages") for r in db.execute(f"select * from {t}").fetchall())
    numbers = [a[2] for a in data.ACCOUNTS.values()]
    assert "4417" in kept and not any(n in kept.replace("-", "").replace(" ", "") for n in numbers)
