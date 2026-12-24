from datetime import date
from decimal import Decimal

import pytest

from semlayer.values import NotReadable, name_norm, norm, parse

INDIA = {"currency": "INR", "date_order": "DMY"}


@pytest.mark.parametrize("raw", ["01-11-2026 to 30-11-2026", "1 Nov 2026 to 30 Nov 2026", "01/11/2026 - 30/11/2026"])
def test_a_period_is_the_same_however_it_is_written(raw):
    assert parse("period", raw, INDIA) == {"start": date(2026, 11, 1), "end": date(2026, 11, 30)}


@pytest.mark.parametrize("raw", ["Rs. 1,197.00", "INR 1,197.00", "1197.00", "₹1,197"])
def test_an_amount_is_exact_and_has_a_currency(raw):
    assert parse("money", raw, INDIA) == {"": Decimal("1197"), "currency": "INR"}


def test_another_currency_is_seen():
    assert parse("money", "$ 10.00", INDIA)["currency"] == "USD"
    with pytest.raises(NotReadable):
        parse("money", "10.00 Zl", INDIA)


@pytest.mark.parametrize("raw", ["XXXXXX1907", "9100 881 907", "NF-1907"])
def test_only_the_last_four_digits_are_kept(raw):
    assert parse("masked_ref", raw, INDIA) == {"": "1907"}


def test_a_number_keeps_its_unit():
    assert parse("decimal", "231 kWh", INDIA) == {"": Decimal("231"), "unit": "kWh"}


def test_nothing_is_not_zero():
    assert parse("money", "", INDIA) == {} and parse("money", None, INDIA) == {}


def test_names_and_codes_are_compared_without_dressing():
    assert name_norm("Mrs. Leela RAO") == name_norm("Leela Rao") == "leela rao"
    assert norm("KV-2610-9118") == norm("kv 2610/9118")
