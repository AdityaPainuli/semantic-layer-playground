"""Settings. Names of sources and packs come from workspace.toml, addresses and keys from the environment."""

import os
import tomllib
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

SYSTEM_DB = os.getenv("SYSTEM_DB_URL", "postgresql://postgres:postgres@127.0.0.1:55440/system")
CLIENT_DB = os.getenv("CLIENT_DB_URL", "postgresql://client_reader:reader@127.0.0.1:55440/client")
CLIENT_DB_OWNER = os.getenv(
    "CLIENT_DB_OWNER_URL", "postgresql://postgres:postgres@127.0.0.1:55440/client"
)  # loads the sample data
RECORDINGS = ROOT / "recordings"
KEYS = ROOT / ".keys"

WORKSPACE = tomllib.loads((ROOT / "workspace.toml").read_text())


def source(name):
    return next(s for s in WORKSPACE["source"] if s["id"] == name)


def today():
    return date.fromisoformat(WORKSPACE["today"]) if WORKSPACE.get("today") else date.today()
