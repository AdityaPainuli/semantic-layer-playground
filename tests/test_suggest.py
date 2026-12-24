"""What code puts right by itself before a person sees a suggestion."""

from datetime import date
from types import SimpleNamespace

from semlayer.onboarding import suggest

INDIA = {"currency": "INR", "date_order": "DMY"}


def column(name, word, kind="string", part=None, role="fact"):
    about = {"role": role, "word": word} | ({"type": kind, "part": part, "meaning": ""} if role == "fact" else {})
    return suggest.decision(f"column:{name}", "name", name, about, proof="read")


def ends(rows):
    columns = [column("loan.a", "loan_period", "date"), column("loan.b", "loan_period", "date")]
    suggest.join_ends(SimpleNamespace(sample=lambda table: rows), columns, INDIA)
    return [(d["suggested"]["type"], d["suggested"]["part"]) for d in columns]


def test_two_dates_with_one_word_become_a_period():
    assert ends([{"a": date(2026, 1, 1), "b": date(2026, 1, 9)}]) == [("period", "start"), ("period", "end")]
    assert ends([{"a": "09-01-2026", "b": "01-01-2026"}]) == [("period", "end"), ("period", "start")]


def test_two_dates_in_no_fixed_order_stay_two_dates():
    rows = [{"a": date(2026, 1, 1), "b": date(2026, 1, 9)}, {"a": date(2026, 2, 9), "b": date(2026, 2, 1)}]
    assert ends(rows) == [("date", None), ("date", None)]


def test_two_columns_never_share_a_word_by_accident():
    columns = [
        column("loan.fee", "cost", "money"),
        column("loan.cur", "cost", "money", "currency"),
        column("loan.fine", "cost", "money"),
        column("loan.item", "", role="link"),
        column("book.price", "cost", "money"),
    ]
    suggest.own_words(columns)
    assert [d["suggested"]["word"] for d in columns] == ["cost", "cost", "fine", "item", "cost"]
    assert [d["ok"] for d in columns] == [True, True, False, False, True]


def test_a_description_never_quotes_the_data():
    names = ["Blue Kite Books", "Fern & Co"]
    assert suggest.without_values("The name of the shop, such as Blue Kite Books or Fern & Co.", names) == "The name of the shop."
    assert suggest.without_values("The name of the shop.", names) == "The name of the shop."


def test_unique_sets_are_the_smallest_ones_and_those_with_their_owner():
    rows = [
        {"no": "1", "shop": "a", "day": "mon"},
        {"no": "2", "shop": "a", "day": "tue"},
        {"no": "3", "shop": "b", "day": "mon"},
    ]
    assert suggest.unique_keys(rows, ["no", "shop", "day"], ["shop"]) == [("no",), ("shop", "day"), ("shop", "no")]
