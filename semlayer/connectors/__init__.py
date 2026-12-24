"""Connectors. A new kind of source needs a new file here and nothing else."""

from semlayer import config
from semlayer.connectors.database import Database
from semlayer.connectors.documents import Documents


def connect(name):
    about = config.source(name)
    if about["connector"] == "database":
        return Database(name, config.CLIENT_DB)
    return Documents(name, config.ROOT / about["folder"])
