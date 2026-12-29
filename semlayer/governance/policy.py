"""Who may read what. Checked before any query is built. A workspace can only make the rules tighter."""

from semlayer.audit.steps import Stop
from semlayer.values import name_norm

PLATFORM = {"actions": {"read"}, "roles": {"admin", "member"}}


class Denied(Stop):
    pass


def tighter(pack, domain):
    """Problems if a workspace allows more than the platform does."""
    body = pack["body"]
    out = [f"{a} is not allowed" for a in body["actions"] if a not in PLATFORM["actions"]]
    out += [f"unknown role {r}" for r in body["roles"] if r not in PLATFORM["roles"]]
    for g in body["knowledge_grants"]:
        out += [f"{g['role']} may read {c}, which does not exist" for c in g["classes"] if c not in domain.classes]
        out += [
            f"the rule for {g['role']} uses {c}.{w}, which does not exist"
            for c, w in g.get("only", {}).items()
            if w and domain.type_of(c, w) != "link"
        ]
    return out


def scope(pack, domain, actor, cls):
    """The row rule for this person and this class, as a filter, or None if they see every row."""
    grant = next((g for g in pack["body"]["knowledge_grants"] if g["role"] == actor["role"] and cls in g["classes"]), None)
    if not grant:
        raise Denied(f"{actor['role']} may not read {cls}")
    path = grant.get("only", {}).get(cls)
    if path is None:
        return None
    end = cls
    for ref in path.split(".") if path else []:
        end = domain.refs(end)[ref]
    return path, "one of", {(end, name_norm(actor["name"]))}
