"""The ontology: what the words mean. Holds no table, column or label of any source."""

from semlayer.values import PARTS, name_norm, norm


class Domain:
    def __init__(self, pack):
        body = pack["body"]
        self.pack = pack
        self.classes = body["classes"]
        self.relations = {r["name"]: r for r in body.get("relations", [])}
        self.metrics = body.get("metrics", {})
        self.terms = {(t["of"], t["term"]): t for t in body.get("vocabulary", {}).get("glossary", [])}
        self.aliases = {
            cls: {norm(other): name for name, others in names.items() for other in (name, *others)}
            for cls, names in body.get("vocabulary", {}).get("aliases", {}).items()
        }

    # ---------- words ----------

    def refs(self, cls):
        """The links of a class: {word: the class it points at}."""
        return {ref: self.relations[r["relation"]]["to"] for ref, r in self.classes[cls].get("refs", {}).items()}

    def field(self, cls, word):
        return self.classes[cls]["fields"].get(word, {})

    def type_of(self, cls, word):
        """The type of a word such as "account.holder.name", or None if the pack has no such word."""
        first, _, rest = word.partition(".")
        if first in self.refs(cls):
            return self.type_of(self.refs(cls)[first], rest) if rest else "link"
        kind = self.metrics[first]["type"] if self.metrics.get(first, {}).get("of") == cls else self.field(cls, first).get("type")
        return PARTS.get(kind, {}).get(rest) if rest else kind

    def end_of(self, cls, word):
        """The class and the field at the end of a word: account.holder.name of X is (Person, name)."""
        first, _, rest = word.partition(".")
        return self.end_of(self.refs(cls)[first], rest) if first in self.refs(cls) and rest else (cls, word)

    def spell(self, cls, word):
        """A word as the single values to read: a period is two dates, a derived word needs its source word."""
        first, _, rest = word.partition(".")
        if rest or first in self.refs(cls):
            return [word]
        field = self.field(cls, first)
        if "derived" in field:
            return [field["derived"]["args"][0]["path"]]
        kind = field.get("type")
        return [f"{first}.start", f"{first}.end"] if kind == "period" else [first, *(f"{first}.{p}" for p in PARTS.get(kind, {}))]

    def words(self, cls, depth=2):
        """Every word a question about this class can use. Derived words stay inside."""
        out = {w: f["type"] for w, f in self.classes[cls]["fields"].items() if "derived" not in f}
        out |= {name: m["type"] for name, m in self.metrics.items() if m["of"] == cls}
        for ref, to in self.refs(cls).items() if depth else ():
            out |= {f"{ref}.{w}": kind for w, kind in self.words(to, depth - 1).items() if w not in self.metrics}
        return out

    def may_be_empty(self, cls, word):
        """Is empty a normal value? A name or number that not every record has, or a word where the ontology says what empty
        means, such as "not back yet". Any other empty value is one nobody knows."""
        end, field = self.end_of(cls, word)
        about = self.field(end, field) or self.classes[end].get("refs", {}).get(field, {})
        return bool(about.get("empty")) or about.get("type") in ("string", "masked_ref") and not about.get("required")

    def empty_means(self, cls, word):
        """What an empty value says, such as "no deposit was taken", if the ontology knows that."""
        return self.field(*self.end_of(cls, word)).get("empty")

    def empty_is_zero(self, cls, word):
        """No discount is a discount of 0. A price that nobody has set yet is not a price of 0. None if nobody said."""
        return self.field(*self.end_of(cls, word)).get("empty_is_zero")

    def part_of(self, cls, link):
        """Does it fall with the thing at the end of this link, such as the line of an order that was cancelled? None if
        nobody said."""
        return self.classes[cls]["refs"][link].get("part_of")

    def runs(self, cls):
        """From when to when a thing holds, such as a contract: {"from": word, "until": word, "last_day_counts": yes or no}."""
        return self.classes[cls].get("runs")

    def did_not_happen(self, cls, word):
        """{value: "called off" or "not yet"} for the values that say that nothing came of it so far: a cancelled booking."""
        field = self.field(cls, word)
        states = field.get("did_not_happen", {})
        return {v: states[v] for v in field.get("values", []) if v in states}

    def taken_off(self, cls):
        """{word: the values with which an amount goes the other way}, such as a refund among the payments."""
        return {w: f["taken_off"] for w, f in self.classes[cls]["fields"].items() if f.get("taken_off")}

    def pays_off(self, cls):
        """{amount: (link, what gets smaller by it)}, such as the payment for an order: an amount of the order, or its lines."""
        fields = self.classes[cls]["fields"].items()
        return {w: (f["pays_off"]["link"], f["pays_off"]["what"]) for w, f in fields if f.get("pays_off")}

    def terms_of(self, cls):
        """Everyday words for records in a certain state, such as late: {term: what it means}."""
        return {term: t for (of, term), t in self.terms.items() if of == cls}

    # ---------- sameness ----------

    def canonical(self, cls, text):
        """One spelling for a name that is written in several ways."""
        return norm(self.aliases.get(cls, {}).get(norm(text), text))

    def spellings(self, cls, name):
        """Every way a source may write this name."""
        known = self.aliases.get(cls, {})
        same = {other for other, target in known.items() if norm(target) == name}
        return sorted({name, *same})

    def compared(self, cls, word, value):
        """A value in the form used to compare it: names without titles, aliases as one name, codes without dashes."""
        if value is None or not isinstance(value, str):
            return value
        fn = next(
            (
                f["derived"]["fn"]
                for f in self.classes[cls]["fields"].values()
                if f.get("derived", {}).get("args", [{}])[0].get("path") == word
            ),
            "",
        )
        if fn.startswith("name_norm"):
            return name_norm(value)
        return self.canonical(cls, value) if fn.startswith("alias_canonical") else norm(value)

    def identity(self, cls, record):
        """What makes this record the same real thing in any source. None if a part of it is missing."""
        key = self.classes[cls]["identity"]["key"]
        parts = []
        for word in key:
            field = self.field(cls, word)
            if word in self.refs(cls):
                parts.append(record.get(word))
            elif "derived" in field:
                source = field["derived"]["args"][0]["path"]
                parts.append(self.compared(cls, source, record.get(source)))
            elif field["type"] == "period":
                ends = record.get(f"{word}.start"), record.get(f"{word}.end")
                parts.append(None if None in ends else tuple(e.isoformat() for e in ends))
            else:
                value = self.compared(cls, word, record.get(word))
                parts.append(value if value is None or isinstance(value, str) else str(value))
        return (cls, *parts) if parts and None not in parts else None

    def key_words(self, cls):
        """The words that have to be read to know which record this is."""
        return [w for word in self.classes[cls]["identity"]["key"] for w in self.spell(cls, word)]

    def title(self, cls, word):
        """A word for a person to read: account.holder.name is "account holder name"."""
        return word.replace(".", " ").replace("_", " ")
