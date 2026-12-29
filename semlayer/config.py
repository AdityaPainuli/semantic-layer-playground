"""Settings. Names of sources and packs come from workspace.toml, addresses and keys from the environment."""

import os
import tomllib
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# A workspace is a folder with a workspace.toml, data/ and results/, and it has two databases of its own.
# The first one is this folder. WORKSPACE_FOLDER names another one inside it. With DB_PREFIX the databases have other names, so
# two copies of this repo on one machine do not use the same ones.
FOLDER = os.getenv("WORKSPACE_FOLDER", "").rstrip("/")
HOME = ROOT / FOLDER
SERVER, PREFIX = "127.0.0.1:55440", os.getenv("DB_PREFIX", "") + (f"{FOLDER.replace('/', '_')}_" if FOLDER else "")

SYSTEM_DB = os.getenv("SYSTEM_DB_URL", f"postgresql://postgres:postgres@{SERVER}/{PREFIX}system")
CLIENT_DB = os.getenv("CLIENT_DB_URL", f"postgresql://client_reader:reader@{SERVER}/{PREFIX}client")
CLIENT_DB_OWNER = os.getenv(
    "CLIENT_DB_OWNER_URL", f"postgresql://postgres:postgres@{SERVER}/{PREFIX}client"
)  # loads the sample data
RECORDINGS = ROOT / "recordings"
KEYS = ROOT / ".keys"

WORKSPACE = tomllib.loads((HOME / "workspace.toml").read_text())


def source(name):
    return next(s for s in WORKSPACE["source"] if s["id"] == name)


def today():
    return date.fromisoformat(WORKSPACE["today"]) if WORKSPACE.get("today") else date.today()
