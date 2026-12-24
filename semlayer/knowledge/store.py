"""One connection helper for our own Postgres."""

import psycopg
from psycopg.rows import dict_row

from semlayer import config


def system():
    return psycopg.connect(config.SYSTEM_DB, row_factory=dict_row, connect_timeout=5)


def setup():
    """Create our tables, and load the made-up client database."""
    with system() as db:
        db.execute((config.ROOT / "db" / "system.sql").read_text())
    with psycopg.connect(config.CLIENT_DB_OWNER) as db:
        db.execute((config.ROOT / "data" / "client.sql").read_text())


def reset():
    """Forget everything this playground stored: packs, onboarding answers, values read from documents."""
    with system() as db:
        db.execute("drop schema if exists views cascade; drop schema public cascade; create schema public")
    setup()
