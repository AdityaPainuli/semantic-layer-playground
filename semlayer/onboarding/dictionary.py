"""Another way in: the client has a data dictionary that says what every table and column means. Then no model has to guess
it, and code writes the packs. The dictionary is data/meaning.json of the workspace.

A dictionary also knows what no table shows: what an empty value means. "It has not come back yet" is an answer, and "nobody
wrote it down" is a gap. Without a word on it an empty value counts as a gap.

It can also say from when to when a thing holds, and what never happened. If it does not, the model suggests that from the
descriptions, see lifetime.py.
"""

import json

from semlayer import config
from semlayer.audit.steps import connecting, note
from semlayer.connectors import connect
from semlayer.governance.policy import tighter
from semlayer.knowledge.store import system
from semlayer.onboarding import lifetime
from semlayer.onboarding.build import Problem, governance, mark_required, missing_words, set_identity
from semlayer.onboarding.flow import domain_problems
from semlayer.packs import mapping, store
from semlayer.packs.domain import Domain
from semlayer.packs.envelope import fingerprint, pack
from semlayer.values import last4_sql, name_sql, norm_sql, pascal, snake

TYPES = {
    "text": "string",
    "person name": "person_name",
    "fixed values": "enum",
    "date": "date",
    "money": "money",
    "number": "decimal",
    "whole number": "int",
    "yes or no": "bool",
}


def path():
    return config.HOME / "data" / "meaning.json"


@connecting("connect with its dictionary")
def onboard(name, say=print):
    """One database, from its dictionary to signed packs."""
    meaning, connector = json.loads(path().read_text()), connect(name)
    packs = build(meaning, connector)
    domain, model, access = Domain(packs[0]), packs[1], packs[2]
    if problems := [*domain_problems(domain), *mapping.check(domain, model), *tighter(access, domain)]:
        raise Problem("; ".join(problems[:6]))
    with system() as db:
        store.sign_and_install(db, packs, fingerprint(meaning), meaning.get("signed_by", "Admin"))
    signed = [f"{p['kind']} {p['id']}@{p['version']}" for p in packs]
    note(packs=signed)
    say("Sign: " + ", ".join(signed))
    return packs


def told_apart(table, about, key, links, connector):
    """The columns that tell two rows apart, checked on every row. If two of them say the same, such as two equal lines of
    one order, they would be taken for one. Then the number of the row has to help."""
    told, form = about["told_apart_by"], {"text": norm_sql, "person name": name_sql, "date": "{}::date".format}
    form |= {"number, last 4 digits only": last4_sql}
    rows, different, empty = 1, 1, 0
    if told:
        quoted = lambda c: '"' + c.replace('"', '""') + '"'  # noqa: E731
        rows, different, empty = connector.different(table, [form.get(about["columns"][c]["kind"], str)(quoted(c)) for c in told])
    linked_to = any(to.partition(".")[0] == table for to in links.values())
    enough = different == rows if told else not linked_to
    can_help = [c for c in key if c not in told and about["columns"].get(c, {}).get("kind") == "row id"]
    return told if enough and not (empty and linked_to) else [*told, *can_help]


def build(meaning, connector):
    w, (primary, links), filled = config.WORKSPACE, connector.keys(), connector.never_empty()
    classes, relations, records, tables, always = {}, [], {}, {}, []
    for table, about in meaning["tables"].items():
        cls, alias, fields, refs = pascal(table), snake(table), {}, {}
        here = {"from": table, "row_key": primary[table], "columns": {}}
        joined, words, told = {}, {}, told_apart(table, about, primary[table], links, connector)
        for column, c in about["columns"].items():
            says = {"description": c.get("meaning", "")} | ({"empty": c["empty_means"]} if c.get("empty_means") else {})
            if c["kind"] == "link":
                to, key = links[f"{table}.{column}"].split(".")
                word = column.removesuffix("_id")
                word = words[column] = column if word in about["columns"] else word
                relation = f"{cls}_{word}".upper()
                refs[word] = {"relation": relation} | says | ({"part_of": c["part_of"]} if "part_of" in c else {})
                relations.append({"name": relation, "from": cls, "to": pascal(to), "card": "many_to_one"})
                joined[word] = {"to": snake(to), "on": {column: key}}
                always += [refs[word]] if f"{table}.{column}" in filled else []
                continue
            if c["kind"] == "row id":
                if column not in told:
                    continue
                says, c = {"description": "The number of the row. It only tells two of them apart."}, {"kind": "whole number"}
            word = words[column] = snake(column)
            fields[word] = {"type": TYPES[c["kind"]]} | says
            here["columns"][word] = [column]
            if c["kind"] == "fixed values":
                fields[word]["values"] = list(dict.fromkeys(c["values"].values()))
                here.setdefault("codes", {})[word] = c["values"]
            always += [fields[word]] if f"{table}.{column}" in filled else []
            if "empty_is_zero" in c:
                fields[word]["empty_is_zero"] = c["empty_is_zero"]
            if c.get("did_not_happen"):
                fields[word]["did_not_happen"] = {c["values"][code]: how for code, how in c["did_not_happen"].items()}
            if c.get("taken_off"):
                fields[word]["taken_off"] = [c["values"][code] for code in c["taken_off"]]
            if pays := c.get("pays_off"):
                of, _, amount = pays["what"].partition(".")
                what = f"{pascal(of)}.{snake(amount)}" if amount else pascal(of)
                fields[word]["pays_off"] = {"link": words[pays["link"]], "what": what}
        classes[cls] = {"description": about["one_row_is"], "identity": {"key": []}, "refs": refs, "fields": fields}
        if runs := about.get("runs"):
            classes[cls]["runs"] = runs | {end: words[runs[end]] for end in ("from", "until")}
        records[alias], tables[alias] = {"class": cls, "links": joined}, here
        set_identity(classes, cls, [words[column] for column in told])
    body = {"classes": classes, "relations": relations, "metrics": {}, "vocabulary": {"glossary": [], "aliases": {}}}
    mark_required(body)
    for about in always:
        about["required"] = True
    if not any("runs" in c or any("did_not_happen" in f for f in c["fields"].values()) for c in classes.values()):
        lifetime.add_to(body, connector, {alias: tables[alias] | records[alias] for alias in tables})
    publisher, title = w["publisher"], w["domain"].replace("-", " ").capitalize()
    domain = pack("domain", w["domain"], "1.0.0", publisher, title, meaning["company"], [], body | {"document_kinds": {}})
    model = {
        "source": connector.id,
        "reader": {"engine": connector.engine},
        "read": "live",
        "locale": w["locale"],
        "records": records,
        "tables": tables,
        "trust": connector.trust,
        "max_data_class": "personal",
    }
    model["not_mapped"] = missing_words(domain, model, "no column for it in this database")
    needs = [f"domain:{domain['id']}@^1"]
    about = "Where each word lives in this source."
    named = pack("document_model", connector.id, "1.0.0", publisher, f"Mapping of {connector.id}", about, needs, model)
    return [domain, named, governance(domain, meaning.get("access", "all"), {"publisher": publisher})]
