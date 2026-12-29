"""A made-up admin who knows what every column and label really means, from data/truth.json.

They read each suggestion the way a careful person would: accept it if it is right, whatever word the model chose,
and put it right if it is not. What they had to change is the score of the model.
"""

import json

from semlayer import config
from semlayer.onboarding.build import columns_behind, picks, word_for
from semlayer.onboarding.flow import follow_ups
from semlayer.values import norm, pascal, snake

NAME = "simulated admin"


class Admin:
    def __init__(self, installed):
        self.truth, self.installed = json.loads((config.HOME / "data" / "truth.json").read_text()), installed

    def review(self, record):
        """Answers every open question. Goes in order, because later answers lean on earlier ones."""
        for _ in range(2):  # answers can open up another question: where a new link points
            for d in record["decisions"]:
                if d["id"] not in record["answers"]:
                    record["answers"][d["id"]] = getattr(self, d["id"].split(":")[0])(record, d)
                    record["by"][d["id"]] = NAME
            follow_ups(record)
        return record

    # ---------- a database ----------

    def table(self, record, d):
        kind, s = self.truth["tables"].get(d["about"]), d["suggested"]
        if not kind:
            return None
        return s or {"class": pascal(kind), "one_row_is": f"one {kind}"}

    def column(self, record, d):
        meaning, s = self.truth["columns"].get(d["about"], "skip"), d["suggested"]
        if picks(record, "table")[d["about"].split(".")[0]] is None or meaning in ("row", "skip"):
            return s if s["role"] in ("row_id", "skip") else {"role": "skip"}
        if meaning == "link":
            return s if s["role"] == "link" else {"role": "link", "word": snake(self.meaning(d["about"]))}
        _, _, rest = meaning.partition(".")
        word, _, part = rest.partition(".")
        base = meaning.rpartition(".")[0] if part else meaning
        kinds = {"start": ["period"], "end": ["period"], "currency": ["money"]}.get(part) or self.truth["types"][meaning]
        # The parts of one thing need the same word: both ends of a period, an amount and its currency.
        family = [c for c, m in self.truth["columns"].items() if m == base or m.startswith(base + ".")]
        drafted = picks(record, "column", final=False)
        if "date" in self.truth["types"].get(base, []) and part and all(drafted[c].get("type") == "date" for c in family):
            return s  # two dates with a word each say as much as one period
        first = record["answers"].get(f"column:{family[0]}", s) if family[0] != d["about"] else s
        right = s["role"] == "fact" and s["type"] in kinds and (s.get("part") or "") == part and s["word"] == first.get("word")
        if right and s.get("codes"):
            codes = self.codes(d["about"], s["codes"])
            return s if codes == s["codes"] else s | {"codes": codes, "values": sorted(set(codes.values()))}
        if right:
            return s
        known = {c: said[0] for c, said in self.truth["codes"].get(d["about"], {}).items()}
        # A word that was meant for two columns, as the two ends of a period are, fits neither of them alone.
        own = s["role"] == "fact" and bool(s.get("part")) == bool(part)
        return {
            "role": "fact",
            "word": first["word"] if first is not s else s["word"] if own else snake(word),
            "type": kinds[0],
            "part": part or None,
            "meaning": s.get("meaning") or d.get("meaning", ""),
        } | ({"codes": known, "values": sorted(known.values())} if known else {})

    def codes(self, column, codes):
        known = self.truth["codes"].get(column, {})
        return {
            c: said if not known or any(norm(k) in norm(said) for k in known[c]) else known[c][0] for c, said in codes.items()
        }

    def link(self, record, d):
        return self.truth["links"].get(d["about"], None if self.truth["columns"].get(d["about"]) != "link" else d["suggested"])

    def key(self, record, d):
        """The key is right if it means the same as one of the known good ones."""
        if "table" not in d:
            return self.printed_key(record, d)
        good = self.truth["unique"][self.truth["tables"][d["table"]]]
        if sorted(self.meanings(record, d["about"], d["suggested"])) in [sorted(k) for k in good]:
            return d["suggested"]
        if not good:
            return []
        words, final = {}, picks(record, "column")
        for c, v in picks(record, "column", final=False).items():
            if c.startswith(d["table"] + ".") and (word := v.get("word") or final[c].get("word")):
                words[self.meaning(c)] = word
        return [words[m] for m in good[0]]

    def printed_key(self, record, d):
        """A second source needs a key that is on the pages too."""
        known = self.words()
        good = [sorted(k) for k in self.truth["unique"][self.truth["document"]]]
        fits = lambda key: sorted(known.get((d["about"], w), w) for w in key) in good  # noqa: E731
        return d["suggested"] if fits(d["suggested"]) else next(k for k in d["options"] if fits(k))

    def meanings(self, record, cls, key):
        return [self.meaning(columns_behind(record, f"{cls}.{w}")) for w in key]

    def meaning(self, column):
        meaning = self.truth["columns"][column]
        if meaning == "link":
            return self.truth["tables"][self.truth["links"][column].split(".")[0]]
        for part in (".start", ".end", ".currency"):
            meaning = meaning.removesuffix(part)
        return meaning

    def rule(self, record, d):
        if "pays" not in self.truth:
            return None
        s, t = d["suggested"], self.truth["pays"]
        pair = lambda p: {"left": word_for(record, p[0]), "right": word_for(record, p[1])}  # noqa: E731
        same = lambda p, q: bool(p) and [columns_behind(record, p["left"]), columns_behind(record, p["right"])] == q  # noqa: E731
        tables = {v["class"]: k for k, v in picks(record, "table", final=False).items() if v}
        if not s or (tables[s["left"]], tables[s["right"]]) != (t["left"], t["right"]):
            s = {
                "name": "SETTLES",
                "what_is_left": "amount_still_due",
                "meaning": "What is left to pay.",
                "days": 0,
                "open_word": "unpaid",
                "late_word": "overdue",
            }
        classes = {v: k for k, v in tables.items()}
        out = s | {
            "left": classes[t["left"]],
            "right": classes[t["right"]],
            "others_can": t["others_can"],
            "in_parts": t["in_parts"],
        }
        for one in ("reference", "amount"):
            out[one] = s[one] if same(s.get(one), t[one]) else pair(t[one])
        for many in ("always", "usually"):
            fine = len(s.get(many, [])) == len(t[many]) and all(any(same(p, q) for p in s[many]) for q in t[many])
            out[many] = s[many] if fine else [pair(q) for q in t[many]]
        dates = {"left": s.get("left_date"), "right": s.get("right_date")}
        dates = dates if all(dates.values()) and same(dates, t["dates"]) else pair(t["dates"])
        out |= {"left_date": dates["left"], "right_date": dates["right"]}
        out["days"] = s["days"] if t["days"][0] <= s["days"] <= t["days"][1] else t["days"][1]
        return out

    def access(self, record, d):
        return "own" if self.truth["access"].startswith("own") else "all"

    def compared(self, record):
        """Word by word against the ontology that came with the data, if one did: (their word, did the model suggest what
        is behind it, is it there after the review)."""
        said = {d["id"]: (d["suggested"], record["answers"][d["id"]]) for d in record["decisions"]}

        def there(at, by_itself):
            _, now = said.get(f"column:{at}", (None, {"role": "skip"}))
            _, target = said.get(f"link:{at}", (None, None))
            as_it_was = all(s == a for s, a in (said[id] for id in (f"column:{at}", f"link:{at}") if id in said))
            return (now["role"] == "fact" or now["role"] == "link" and bool(target)) and (as_it_was or not by_itself)

        return [
            (word, *(bool(columns) and all(there(c, by_itself) for c in columns) for by_itself in (True, False)))
            for word, columns in self.truth.get("theirs", {}).items()
        ]

    # ---------- documents ----------

    def words(self):
        """What each signed word means, by the column it came from: {path from a class: meaning}."""
        out = {}
        for (kind, _), pack in self.installed.items():
            for alias, table in pack["body"].get("tables", {}).items() if kind == "document_model" else ():
                cls = pack["body"]["records"][alias]["class"]
                for word, (column,) in table["columns"].items():
                    out[(cls, word.partition(".")[0])] = self.meaning(f"{table['from']}.{column}")
                for ref, link in pack["body"]["records"][alias].get("links", {}).items():
                    out[(cls, ref)] = self.truth["tables"][pack["body"]["tables"][link["to"]]["from"]]
        return out

    def document(self, record, d):
        """The class whose table holds the same kind of thing."""
        for (kind, _), pack in self.installed.items():
            for alias, table in pack["body"].get("tables", {}).items() if kind == "document_model" else ():
                if self.truth["tables"][table["from"]] == self.truth["document"]:
                    return pack["body"]["records"][alias]["class"]

    def label(self, record, d):
        from semlayer.packs.domain import Domain

        meaning, s = self.truth["labels"].get(d["label"]), d["suggested"]
        if not meaning:
            return {"word": None}
        wanted = [meaning] if isinstance(meaning, str) else meaning
        domain = Domain(self.installed[("domain", record["about"]["domain"])])
        root, known = record["answers"]["document"], self.words()
        if s["word"] and not s.get("new") and known.get(domain.end_of(root, s["word"])) in wanted:
            return s
        right = next((w for w in domain.words(root) if known.get(domain.end_of(root, w)) in wanted), None)
        if right:
            return {"word": right}
        kinds = self.truth["types"][wanted[0]]
        if s.get("new"):
            return s if s["type"] in kinds else s | {"type": kinds[0]}
        return {
            "word": snake(wanted[0].split(".")[1]),
            "new": True,
            "type": kinds[0],
            "meaning": self.truth["new_words"][d["label"]],
        }

    def same(self, record, d):
        for names in self.truth["same_name"]:
            if norm(d["about"]) in map(norm, names):
                return next((k for k in d["options"] if norm(k) in map(norm, names)), None)
        return None

    def merge(self, record, d):
        return "count once"

    def owner(self, file, values, record, domain, m):
        """The answer key of a held-back page: what the owner of the bill says is on it."""
        known, page = self.words(), self.truth["documents"][file]
        new = {
            (record["answers"]["document"], v["word"]): self.truth["labels"][d["label"]]
            for d in record["decisions"]
            if d["id"].startswith("label:") and (v := record["answers"][d["id"]]).get("new")
        }
        out = {}
        for path, value in values.items():
            alias, _, word = path.partition(".")
            cls = m["records"][alias]["class"]
            first, _, part = word.partition(".")
            meaning = known.get((cls, first)) or new.get((cls, first))
            right = page.get(
                ".".join(
                    filter(None, [meaning if isinstance(meaning, str) else None, part if part in ("start", "end") else None])
                )
            )
            if part in ("currency", "unit") or right is None:
                out[path] = value  # the owner's key has no note about it
            else:
                same = norm(value) == norm(right) or domain.compared(cls, first, value) == domain.compared(cls, first, right)
                out[path] = value if same or str(value) == str(right) else right
        return out


def scored(record):
    """How the model's suggestions did: right as they were, fixed by a code test, corrected or turned down by the admin."""
    out = {"right": [], "corrected": [], "extra": []}
    for d in record["decisions"]:
        answer, s = record["answers"][d["id"]], d["suggested"]
        if answer == s:
            out["right"].append(d["id"])
        elif answer in (None, [], {"word": None}, {"role": "skip"}):
            out["extra"].append((d["id"], s, answer))
        else:
            out["corrected"].append((d["id"], s, answer))
    return out
