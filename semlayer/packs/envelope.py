"""The envelope every pack shares, and its fingerprint."""

import hashlib
import json

SCHEMA = "semlayer.pack/v1"


def pack(kind, id, version, publisher, title, description, requires, body):
    return {
        "schema": SCHEMA,
        "kind": kind,
        "id": id,
        "version": version,
        "publisher": publisher,
        "title": title,
        "description": description,
        "requires": requires,
        "body": body,
    }


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def bump(version, part="minor"):
    major, minor, patch = map(int, version.split("."))
    return f"{major}.{minor + 1}.0" if part == "minor" else f"{major}.{minor}.{patch + 1}"


def satisfied(need, installed):
    """Does an installed version meet "domain:name@^1"? installed: {(kind, id): version}."""
    name, _, wanted = need.partition("@^")
    have = installed.get(tuple(name.split(":")))
    return bool(have) and have.split(".")[0] == wanted.split(".")[0]
