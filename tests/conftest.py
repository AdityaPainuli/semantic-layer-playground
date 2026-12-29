"""Tests replay the recorded model replies, on databases of their own. They never touch the ones the page uses."""

import os
import shutil

import psycopg
import pytest

SERVER = "127.0.0.1:55440"
OURS, CLIENT = f"test_system_{os.getpid()}", f"test_client_{os.getpid()}"  # so two test runs never meet
os.environ |= {
    "WORKSPACE_FOLDER": "",
    "SYSTEM_DB_URL": f"postgresql://postgres:postgres@{SERVER}/{OURS}",
    "CLIENT_DB_URL": f"postgresql://client_reader:reader@{SERVER}/{CLIENT}",
    "CLIENT_DB_OWNER_URL": f"postgresql://postgres:postgres@{SERVER}/{CLIENT}",
    "LLM_REPLAY": "on",
    "TABLES": "off",  # the recorded replies are of simple requests, the tables have tests of their own
    "LLM_API_KEY": "",
    "MLFLOW_TRACKING_URI": "",
    "LLM_PRICES": "",
}


@pytest.fixture(scope="session")
def signed():
    """Both sources onboarded, with the simulated admin in the person's chair: {source: (record, gates, packs)}."""
    from semlayer import config
    from semlayer.cli import onboard
    from semlayer.knowledge import store

    with psycopg.connect(f"postgresql://postgres:postgres@{SERVER}/postgres", autocommit=True) as db:
        for name in (OURS, CLIENT):
            db.execute(f"create database {name}")
        store.setup()
        yield {s["id"]: onboard(s["id"], lambda text: None) for s in config.WORKSPACE["source"]}
        for name in (OURS, CLIENT):
            db.execute(f"drop database {name} with (force)")


@pytest.fixture(scope="session")
def packs(signed):
    from semlayer.knowledge.store import system
    from semlayer.packs.store import installed

    with system() as db:
        return installed(db)


@pytest.fixture(scope="session")
def domain(packs):
    from semlayer import config
    from semlayer.packs.domain import Domain

    return Domain(packs[("domain", config.WORKSPACE["domain"])])


@pytest.fixture(scope="session")
def named(packs):
    """The word the model chose for a meaning, so tests do not depend on its taste: "bill.due" is (class, word)."""
    from semlayer.onboarding.simulated import Admin

    known = Admin(packs).words()
    return lambda meaning: next(k for k, v in known.items() if v == meaning)


def look():
    """What the page does with "Look for changes": reads what is new in every source."""
    from semlayer.knowledge.store import system
    from semlayer.onboarding import flow
    from semlayer.packs import store

    with system() as db:
        return flow.changes(db, store.installed(db))


@pytest.fixture
def folder(signed, tmp_path, monkeypatch):
    """The PDF folder as a copy that a test can change. Afterwards everything is read from the real one again."""
    from semlayer import config

    source = config.source("paper-bills")
    real = source["folder"]
    shutil.copytree(config.ROOT / real, tmp_path / "bills")
    monkeypatch.setitem(source, "folder", str(tmp_path / "bills"))
    assert look()["paper-bills"] == []
    yield tmp_path / "bills"
    source["folder"] = real
    look()


@pytest.fixture
def owner(signed):
    """The client changes something in their own database. Undone after the test."""
    from semlayer import config
    from semlayer.knowledge.store import system

    undo = []
    with psycopg.connect(config.CLIENT_DB_OWNER, autocommit=True) as db:

        def change(sql, back):
            db.execute(sql)
            undo.append(back)

        yield change
        for sql in reversed(undo):
            db.execute(sql)
    with system() as db:
        db.execute("delete from decision_receipts")
