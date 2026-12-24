"""A mapping file: where each word lives in one source. The only place that holds table, column or label names."""

import copy

from semlayer.packs.domain import Domain


def target(link):
    """A link in the same row or document is just a name. A link through columns also says which."""
    return link if isinstance(link, str) else link["to"]


def words_in(m, alias):
    """The words this source gives for one record, with their address."""
    own = {k.partition(".")[2]: v for k, v in m.get("fields", {}).items() if k.partition(".")[0] == alias}
    return own | m.get("tables", {}).get(alias, {}).get("columns", {})


def address(m, alias, word):
    """(links to follow, record, column or label) for a word, or None if this source does not have it."""
    first, _, rest = word.partition(".")
    link = m["records"][alias].get("links", {}).get(first)
    if link and rest:
        found = address(m, target(link), rest)
        return found and ((first, *found[0]), found[1], found[2])
    here = words_in(m, alias)
    return ((), alias, here[word]) if word in here else None


def gives(m, cls, word):
    """Does this source have the word, in a column, on a page or as a link?"""
    return any(
        r["class"] == cls and (word in words_in(m, alias) or word in r.get("links", {})) for alias, r in m["records"].items()
    )


def check(domain: Domain, pack):
    """Problems that stop a mapping from being signed. A word is mapped, or listed as missing. Never forgotten."""
    m, problems, filled = pack["body"], [], {}
    missing = m.get("not_mapped", {})
    for alias, record in m["records"].items():
        cls = record["class"]
        if cls not in domain.classes:
            problems.append(f"{cls}: the ontology has no such class")
            continue
        words, links = words_in(m, alias), record.get("links", {})
        problems += [f"{cls}.{w}: the ontology has no such word" for w in words if not domain.type_of(cls, w)]
        ends = {w.partition(".")[0] for w in words if w.endswith((".start", ".end"))}
        problems += [f"{cls}.{w} needs a first and a last day" for w in ends if not {f"{w}.start", f"{w}.end"} <= set(words)]
        for ref, link in links.items():
            to = m["records"][target(link)]["class"]
            if domain.refs(cls).get(ref) != to:
                problems.append(f"{cls}.{ref}: the ontology does not link it to {to}")
        filled.setdefault(cls, set()).update(w.partition(".")[0] for w in [*words, *links])
    for cls, spec in domain.classes.items():
        if cls not in filled:
            problems += [] if cls in missing else [f"{cls}: not mapped, and not listed as missing"]
            continue
        wanted = [*(f for f, s in spec["fields"].items() if "derived" not in s), *spec.get("refs", {})]
        problems += [
            f"{cls}.{w}: not mapped, and not listed as missing"
            for w in wanted
            if w not in filled[cls] and f"{cls}.{w}" not in missing
        ]
    return problems


def pause(pack, columns):
    """The mapping without the words whose column is gone, and those words. columns: {table: names there now}."""
    pack, gone = copy.deepcopy(pack), []
    records, tables = pack["body"]["records"], pack["body"].get("tables", {})
    there = {alias: columns.get(t["from"], ()) for alias, t in tables.items()}
    for alias, table in tables.items():
        for word, (column,) in list(table["columns"].items()):
            if column not in there[alias]:
                del table["columns"][word]
                gone.append((f"{records[alias]['class']}.{word}", f"{table['from']}.{column}"))
        for ref, link in list(records[alias].get("links", {}).items()):
            lost = [f"{table['from']}.{ours}" for ours in link["on"] if ours not in there[alias]]
            lost += [
                f"{tables[link['to']]['from']}.{theirs}" for theirs in link["on"].values() if theirs not in there[link["to"]]
            ]
            if lost:
                del records[alias]["links"][ref]
                gone.append((f"{records[alias]['class']}.{ref}", lost[0]))
    return pack, gone
