"""The engine works for any two sources. Everything it knows about bills is in the packs."""

import re

from semlayer import config

# These two hold the answer key of the made-up data. They are the test, not the engine.
TEST_SIDE = {"simulated.py", "evaluate.py"}


def test_the_engine_and_its_prompts_know_no_table_label_company_or_person():
    sql = (config.ROOT / "data" / "client.sql").read_text()
    tables = re.findall(r"create table (\w+)", sql)
    columns = {
        c
        for body in re.findall(r"create table \w+ \((.*?)\);", sql, re.S)
        for c in re.findall(r"(?:^|, |\n)\s*(\w+_\w+|vname) ", body)
    }
    names = ["Kaveri", "Skylark", "Nimbus", "Sahya", "Tulsi", "Rao", "Anita", "Vikram", "Leela"]
    topic = ["invoice", "electricity", "kwh", "overdue", "unpaid", "household"]
    labels = ["Net amount payable", "Relationship number", "Pay before", "BP number"]
    known = {*tables, *columns, *names, *topic, *labels} - {"members"}  # also our own word for who may ask
    assert len(columns) > 10
    for path in (config.ROOT / "semlayer").rglob("*"):
        if path.suffix in (".py", ".html") and path.name not in TEST_SIDE:
            text = path.read_text()
            found = [k for k in known if re.search(rf"\b{re.escape(k)}\b", text, re.I)]
            assert not found, f"{path.name} mentions {found}"
