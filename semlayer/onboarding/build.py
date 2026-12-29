"""Builds every pack from the onboarding record. No model and no hand editing: the same record gives the same packs."""

import copy

from semlayer.connectors.documents import HEADING
from semlayer.context.rules import words_of
from semlayer.packs.domain import Domain
from semlayer.packs.envelope import bump, pack
from semlayer.packs.mapping import words_in
from semlayer.values import snake


class Problem(Exception):
    pass


def pick(record, d, final=True):
    """The person's answer if there is one, else what was suggested."""
    return record["answers"].get(d["id"], d["suggested"]) if final else d["suggested"]


def picks(record, prefix, final=True):
    return {d["about"]: pick(record, d, final) for d in record["decisions"] if d["id"].startswith(prefix + ":")}


# ---------- names: from what the model called a word to what the person settled on ----------


def translate(record, path, follow=True):
    """ "Class.link.word" as the model saw it, in the final words. Goes by the table and column behind each word.

    A key does not follow a link, it is made of the column itself. And it may use a word that only the person gave."""
    before, after = ({p: picks(record, p, final) for p in ("table", "column", "link")} for final in (False, True))
    cls, *words = path.split(".")
    table = next((t for t, v in before["table"].items() if v and v["class"] == cls), None)
    if not table or not after["table"][table]:
        raise Problem(f"{path} uses {cls}, which was left out")
    out = [after["table"][table]["class"]]
    while words:
        word = words.pop(0)
        columns = [c for c, v in before["column"].items() if c.startswith(table + ".") and v.get("word") == word]
        if not columns and not follow:
            columns = [c for c, v in after["column"].items() if c.startswith(table + ".") and v.get("word") == word]
        final = {after["column"][c].get("word") for c in columns if after["column"][c]["role"] in ("fact", "link")}
        if len(final) != 1:
            raise Problem(f"{path} uses {word}, which was left out or split")
        out.append(final.pop())
        if not follow:
            if after["column"][columns[0]]["role"] == "link" and not after["link"].get(columns[0]):
                raise Problem(f"{path} uses {columns[0]}, which points nowhere")
            return ".".join(out)
        if before["column"][columns[0]]["role"] != "link":
            return ".".join([*out, *words])
        to = before["link"].get(columns[0])
        if to != after["link"].get(columns[0]) or not to:
            raise Problem(f"{path} follows {columns[0]}, which now points somewhere else")
        table = to.split(".")[0]
    return ".".join(out)


def columns_behind(record, path):
    """The columns a drafted word stands for: "Class.link.word" is "table.column > table.column"."""
    tables, columns, links = (picks(record, p, final=False) for p in ("table", "column", "link"))
    cls, *words = path.split(".")
    table, out = next(t for t, v in tables.items() if v and v["class"] == cls), []
    for word in words:
        found = [
            c
            for c, v in columns.items()
            if c.startswith(table + ".") and v.get("word") == word and v.get("part") in (None, "start")
        ]
        if not found:
            break  # a part of the word before
        out.append(found[0])
        table = (links.get(found[0]) or ".").split(".")[0]
    return " > ".join(out)


def word_for(record, chain):
    """The other way round: the drafted word for a chain of columns, or None."""
    tables, columns = (picks(record, p, final=False) for p in ("table", "column"))
    parts = chain.split(" > ")
    words = [columns[c].get("word") for c in parts]
    return None if None in words else ".".join([tables[parts[0].split(".")[0]]["class"], *words])


# ---------- the ontology, drafted from tables ----------


def domain_from_tables(record, about):
    tables, columns, links = (picks(record, p) for p in ("table", "column", "link"))
    classes, relations = {}, []
    for table, t in tables.items():
        if not t:
            continue
        if t["class"] in classes:
            raise Problem(f"two tables are both called {t['class']}")
        fields, refs = {}, {}
        for at, c in columns.items():
            if not at.startswith(table + ".") or c["role"] not in ("fact", "link"):
                continue
            if c["role"] == "link":
                to = links.get(at)
                if to and tables.get(to.split(".")[0]):
                    name = f"{t['class']}_{c['word']}".upper()
                    refs[c["word"]] = {"relation": name}
                    relations.append(
                        {"name": name, "from": t["class"], "to": tables[to.split(".")[0]]["class"], "card": "many_to_one"}
                    )
                continue
            field = fields.setdefault(c["word"], {"type": c["type"]})
            if field["type"] != c["type"]:
                raise Problem(f"{t['class']}.{c['word']} is used for two different kinds of value")
            if c.get("part") in (None, "start", "end") and c["meaning"] not in field.get("description", ""):
                field["description"] = f"{field.get('description', '')} {c['meaning']}".strip()
            if c.get("values"):
                field["values"] = c["values"]
        classes[t["class"]] = {"description": t["one_row_is"], "identity": {"key": []}, "refs": refs, "fields": fields}
    body = {
        "classes": classes,
        "relations": relations,
        "metrics": {},
        "vocabulary": {"glossary": [], "aliases": {}},
        "document_kinds": {},
    }
    for cls, key in picks(record, "key").items():
        words = [translate(record, f"{cls}.{w}", follow=False) for w in key or []]
        if words:
            set_identity(classes, words[0].split(".")[0], [w.split(".", 1)[1] for w in words])
    rule = picks(record, "rule").get("main")
    if rule:
        add_rule(body, record, rule)
    mark_required(body)
    return pack(
        "domain",
        about["domain"],
        "1.0.0",
        about["publisher"],
        about["domain"].replace("-", " ").capitalize(),
        "What the words mean. Holds no table, column or label.",
        [],
        body,
    )


def set_identity(classes, cls, key):
    """What makes a record the same one anywhere. Names get a derived word, so spelling does not matter."""
    out = []
    for word, field in list(classes[cls]["fields"].items()):  # leave the old key behind
        if "derived" in field:
            del classes[cls]["fields"][word]
    for word in key:
        field = classes[cls]["fields"].get(word)
        fn = field and (
            {"person_name": ("name_norm@1", f"{word}_norm")}.get(field["type"])
            or (("alias_canonical@1", f"canonical_{word}") if field["type"] == "string" and len(key) == 1 else None)
        )
        if fn:
            classes[cls]["fields"][fn[1]] = {"type": "string", "derived": {"fn": fn[0], "args": [{"path": word}]}}
        out.append(fn[1] if fn else word)
    classes[cls]["identity"]["key"] = out


def mark_required(body):
    """A record is only used if it has what identifies it and what the rules calculate with."""
    for cls, spec in body["classes"].items():
        needed = {w for m in body["metrics"].values() if m["of"] == cls for w in words_of(m["value"])}
        for word in spec["identity"]["key"]:
            needed.add(spec["fields"].get(word, {}).get("derived", {"args": [{"path": word}]})["args"][0]["path"])
        for word, field in spec["fields"].items():
            field.pop("required", None)
            if word in needed:
                field["required"] = True


def add_rule(body, record, rule):
    """A link no column holds, as steps that run in order, and the word for what is left after it."""

    def pair(p):
        a, b = translate(record, p["left"]), translate(record, p["right"])
        return {"from": a.split(".", 1)[1], "to": b.split(".", 1)[1]}

    left, right = translate(record, rule["left"]), translate(record, rule["right"])
    always, usually = ([pair(p) for p in rule[k]] for k in ("always", "usually"))
    reference = [pair(rule["reference"])] if rule.get("reference") else []
    amount = [pair(rule["amount"])] if rule.get("amount") else []
    dates = (
        [pair({"left": rule["left_date"], "right": rule["right_date"]}) | {"within_days": rule["days"]}]
        if rule.get("left_date")
        else []
    )
    steps = [{"name": "the same number is written on it", "match": [*always, *reference]}] if reference else []
    steps.append({"name": "every fact agrees", "match": [*always, *usually, *amount, *dates]})
    if rule["others_can"] and usually:
        steps.append({"name": "the same amount, from someone else", "match": [*always, *amount, *dates]})
    if rule["in_parts"] and amount:
        steps.append({"name": "a part of the amount", "match": [*always, *usually, {**amount[0], "test": "lt"}, *dates]})
    body["relations"].append(
        {"name": rule["name"], "from": left, "to": right, "card": "many_to_one", "match_steps": steps, "if_several": "closest"}
    )
    if amount and rule.get("what_is_left"):
        value = {
            "op": "sub",
            "args": [{"path": amount[0]["to"]}, {"op": "sum", "via": rule["name"], "args": [{"path": amount[0]["from"]}]}],
        }
        body["metrics"][rule["what_is_left"]] = {
            "of": right,
            "type": body["classes"][right]["fields"][amount[0]["to"]]["type"],
            "description": rule["meaning"],
            "value": value,
        }
        # What open and late mean is a rule of the business. It is written down here and not left to a model.
        left_over = rule["what_is_left"]
        still_open = {"path": left_over, "test": "above", "value": "0"}
        says = f"{plain(left_over)} is above zero"
        if rule.get("open_word"):
            add_term(body, rule["open_word"], right, f"{says}, whatever the date", [still_open])
        if rule.get("late_word") and dates:
            day = dates[0]["to"]
            passed = {"path": day, "test": "before", "value": "today"}
            late = f"{says}, and {plain(day)} is before today"
            late += f". Not everything {plain(rule['open_word'])} is {plain(rule['late_word'])}" if rule.get("open_word") else ""
            add_term(body, rule["late_word"], right, late, [still_open, passed])


def add_term(body, term, cls, definition, tests):
    """An everyday word for records in a certain state, with the tests that code applies for it."""
    body["vocabulary"]["glossary"].append({"term": term, "of": cls, "definition": definition, "tests": tests})


def plain(word):
    return word.replace(".", " ").replace("_", " ")


# ---------- the mapping of a database ----------


def mapping_from_tables(record, domain_pack, about):
    tables, columns, links = (picks(record, p) for p in ("table", "column", "link"))
    alias = {t: snake(v["class"]) for t, v in tables.items() if v}
    records, tabs = {}, {}
    for table, name in alias.items():
        records[name] = {"class": tables[table]["class"], "links": {}}
        tabs[name] = {"from": table, "row_key": record["profile"]["tables"][table]["key"], "columns": {}}
        for at, c in columns.items():
            column = at.split(".")[1]
            if not at.startswith(table + "."):
                continue
            if c["role"] == "link" and links.get(at) and links[at].split(".")[0] in alias:
                to, key = links[at].split(".")
                records[name]["links"][c["word"]] = {"to": alias[to], "on": {column: key}}
            elif c["role"] == "fact":
                word = c["word"] + (f".{c['part']}" if c.get("part") else "")
                if word in tabs[name]["columns"]:
                    raise Problem(f"{at} and {table}.{tabs[name]['columns'][word][0]} have the same word, {plain(word)}")
                tabs[name]["columns"][word] = [column]
                if c.get("codes"):
                    tabs[name].setdefault("codes", {})[c["word"]] = c["codes"]
    body = {
        "source": record["source"],
        "reader": {"engine": about["engine"]},
        "read": "live",
        "locale": about["locale"],
        "records": records,
        "tables": tabs,
        "trust": about["trust"],
        "max_data_class": "personal",
    }
    body["not_mapped"] = missing_words(domain_pack, body, "no column for it in this database")
    return pack(
        "document_model",
        record["source"],
        "1.0.0",
        about["publisher"],
        f"Mapping of {record['source']}",
        "Where each word lives in this source.",
        [f"domain:{domain_pack['id']}@^1"],
        body,
    )


def missing_words(domain_pack, m, reason):
    """Every word of the ontology that this source does not have. Listed on purpose, so nothing is forgotten."""
    have = {}
    for alias, r in m["records"].items():
        have.setdefault(r["class"], set()).update(w.partition(".")[0] for w in [*words_in(m, alias), *r.get("links", {})])
    out = {}
    for cls, spec in domain_pack["body"]["classes"].items():
        if cls not in have:
            out[cls] = reason
            continue
        wanted = [*(f for f, s in spec["fields"].items() if "derived" not in s), *spec.get("refs", {})]
        out |= {f"{cls}.{w}": reason for w in wanted if w not in have[cls]}
    return out


# ---------- a second source: words are matched, and only what is new is added ----------


def domain_with_labels(record, base):
    """The signed ontology plus what the documents add: new words, other spellings of names, the kind of document."""
    out = copy.deepcopy(base)
    body, root = out["body"], pick(record, by_id(record, "document"))
    for d in labels(record):
        v = pick(record, d)
        if v.get("new"):
            body["classes"][root]["fields"].setdefault(v["word"], {"type": v["type"], "description": v["meaning"]})
    for cls, key in picks(record, "key").items():
        set_identity(body["classes"], cls, key)
    if pick(record, by_id(record, "merge")) == "keep both":
        body["classes"][root]["identity"]["across_sources"] = "keep"
    for name, known in picks(record, "same").items():
        if known:
            cls = by_id(record, f"same:{name}")["class"]
            spellings = body["vocabulary"]["aliases"].setdefault(cls, {}).setdefault(known, [])
            spellings += [] if name in spellings else [name]
    body["document_kinds"][snake(root)] = {"class": root}
    mark_required(body)
    if body != base["body"]:
        out["version"] = bump(base["version"])
    return out


def by_id(record, id):
    return next(d for d in record["decisions"] if d["id"] == id)


def labels(record):
    return [d for d in record["decisions"] if d["id"].startswith("label:")]


def mapping_from_labels(record, domain_pack, about):
    domain, root = Domain(domain_pack), pick(record, by_id(record, "document"))
    top = snake(root)
    records, fields, below = {top: {"class": root, "root": True}}, {}, []
    for d in labels(record):
        word = pick(record, d)["word"]
        if not word:
            continue
        alias, cls = top, root
        *path, last = word.split(".")
        for ref in path:
            cls = domain.refs(cls)[ref]
            records[alias].setdefault("links", {})[ref] = ref
            records.setdefault(ref, {"class": cls})
            alias = ref
        if d["label"] == HEADING:
            fields[f"{alias}.{last}"] = {"pattern": r"\A(?P<value>[^\n]+)"}
            continue
        spec = fields.setdefault(f"{alias}.{last}", {"labels": []})
        spec["labels"] += [] if d["label"] in spec["labels"] else [d["label"]]
        if domain.type_of(cls, last) == "masked_ref":
            spec["mask"] = True
        if d["where"] == "below" and d["layout"] not in below:
            below.append(d["layout"])
    layouts = record["profile"]["layouts"]
    phrases = sorted({label for f in fields.values() for label in f.get("labels", [])})
    body = {
        "document_kind": top,
        "source": record["source"],
        "reader": {"engine": about["engine"]},
        "read": "on_change",
        "detect": {"titles": [x["title"] for x in layouts], "phrases": phrases, "min_score": 4},
        "locale": about["locale"],
        "records": records,
        "fields": fields,
        "layouts": [{"title": t, "value": "below"} for t in below],
        "verify": {"value_on_page": True, "currency_guard": True, "unverified": "held"},
        "quality": {
            "sources": {
                "training": [f for x in layouts for f in x["training"]],
                "holdout": [f for x in layouts for f in x["held_back"]],
            },
            "gate": {"field_accuracy": 100},
        },
        "trust": about["trust"],
        "max_data_class": "personal",
    }
    body["not_mapped"] = missing_words(domain_pack, body, "not printed on these documents")
    return pack(
        "document_model",
        record["source"],
        "1.0.0",
        about["publisher"],
        f"Mapping of {record['source']}",
        "Where each word is printed in this source.",
        [f"domain:{domain_pack['id']}@^1"],
        body,
    )


# ---------- access rules ----------


def governance(domain_pack, access, about):
    """Who may read what. "own" limits a member to records that lead to them."""
    domain = Domain(domain_pack)
    people = {
        c
        for c, s in domain.classes.items()
        if any(domain.field(c, w).get("derived", {}).get("fn", "").startswith("name_norm") for w in s["identity"]["key"])
    }
    only = {cls: path for cls in domain.classes if (path := path_to(domain, cls, people)) is not None}
    grants = [
        {"role": "admin", "classes": sorted(domain.classes)},
        {"role": "member", "classes": sorted(domain.classes)} | ({"only": only} if access == "own" else {}),
    ]
    body = {
        "roles": {"admin": {"title": "Admin"}, "member": {"title": "Member"}},
        "actions": ["read"],
        "knowledge_grants": grants,
    }
    return pack(
        "governance",
        domain_pack["id"],
        "1.0.0",
        about["publisher"],
        "Who may read what",
        "Checked before any query is built.",
        [f"domain:{domain_pack['id']}@^1"],
        body,
    )


def path_to(domain, cls, people):
    """The shortest link from a class to a person: account.holder. Empty for the person itself, None if there is none."""
    paths = [("", cls)]
    for path, at in paths:
        if at in people:
            return path
        if path.count(".") < 3:
            paths += [(f"{path}.{ref}".strip("."), to) for ref, to in domain.refs(at).items()]
    return None


# ---------- all together ----------


def build(record, installed):
    """Every pack this record asks to sign. installed: {(kind, id): pack} that is signed already."""
    about = record["about"]
    if record["connector"] == "database":
        domain = domain_from_tables(record, about)
        packs = [
            domain,
            mapping_from_tables(record, domain, about),
            governance(domain, pick(record, by_id(record, "access")), about),
        ]
        return [p for p in (versioned(p, installed) for p in packs) if p != installed.get((p["kind"], p["id"]))]
    base = installed[("domain", about["domain"])]
    domain = domain_with_labels(record, base)
    packs = [domain] if domain["version"] != base["version"] else []
    for (kind, id), other in installed.items():
        # A new word means every other mapping has to say whether it has it.
        if kind == "document_model" and id != record["source"]:
            now = copy.deepcopy(other)
            now["body"]["not_mapped"] = missing_words(domain, now["body"], "no column for it in this database")
            if now != other:
                packs.append(now | {"version": bump(other["version"], "patch")})
    mapping = versioned(mapping_from_labels(record, domain, about), installed)
    return packs + ([mapping] if mapping != installed.get(("document_model", record["source"])) else [])


def versioned(new, installed):
    old = installed.get((new["kind"], new["id"]))
    if not old or old | {"version": ""} == new | {"version": ""}:
        return old or new
    return new | {"version": bump(old["version"])}
