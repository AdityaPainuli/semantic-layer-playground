"""One connection helper for our own Postgres."""

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from semlayer import config


def system():
    return psycopg.connect(config.SYSTEM_DB, row_factory=dict_row, connect_timeout=5)


def databases():
    """Create the two databases of this workspace. Those of the first one come with the container."""
    for url in (config.SYSTEM_DB, config.CLIENT_DB_OWNER):
        name = conninfo_to_dict(url)["dbname"]
        with psycopg.connect(url, dbname="postgres", autocommit=True) as db:
            if not db.execute("select 1 from pg_database where datname = %s", [name]).fetchone():
                db.execute(sql.SQL("create database {}").format(sql.Identifier(name)))


def tables():
    """Create our tables. The ones that are there stay as they are, and get the columns that came later."""
    databases()
    with system() as db:
        db.execute((config.ROOT / "db" / "system.sql").read_text())


def setup():
    """Create our tables, and load the made-up client database."""
    tables()
    load("client.sql")


def load(file):
    """Run one of the workspace's own files on the made-up client database."""
    with psycopg.connect(config.CLIENT_DB_OWNER) as db:
        db.execute((config.HOME / "data" / file).read_text())


def reset():
    """Forget everything this workspace stored: packs, onboarding answers, values read from documents."""
    databases()
    with system() as db:
        db.execute("drop schema if exists views cascade; drop schema public cascade; create schema public")
    setup()
