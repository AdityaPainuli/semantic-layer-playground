"""The ontology written down as tables, for a model that writes its own query.

A thing is a table, a word is a column, a link is an id to join on, and a term such as late is a column that is true or
false. What a rule of the ontology finds, such as the bill a payment belongs to, is a link like any other one. No name of the
client's tables is in here, and nothing here is a real table yet: rows.py fills those that a query uses."""

import re
from dataclasses import dataclass, field

from semlayer.context.gather import rules
from semlayer.packs.mapping import gives
from semlayer.values import PARTS, snake

SQL = {"money": "numeric", "decimal": "numeric", "int": "bigint", "date": "date", "bool": "boolean"}
ID, LINK, WORD, UNIT, TERM = "id", "link", "word", "unit", "term"
TAKEN = {
    *(
        "all analyse analyze and any array as asc between both case cast check collate column constraint create cross current_date"
    ).split(),
    *("default desc distinct do else end except false fetch for foreign from full grant group having in initially inner").split(),
    *("intersect into is join lateral leading left like limit not null offset on only or order outer primary references").split(),
    *(
        "returning right select session_user some symmetric table then to trailing true union unique user using values when"
    ).split(),
    *("where window with").split(),
}


@dataclass(frozen=True)
class Column:
    name: str
    kind: str
    sql: str
    word: str = ""  # as the ontology has it: a word, "period.start", a link, a term or a rule
    about: str = ""
    to: str = ""  # the thing a link leads to
    values: tuple = ()  # the only ones there are


@dataclass
class Thing:
    name: str
    cls: str
    about: str
    columns: dict = field(default_factory=dict)

    def add(self, name, *about, **more):
        """A name that is taken gets another one: a word called id is not the id to join on."""
        name = snake(name)
        while name in self.columns or name in TAKEN:
            name = f"given_{name}"
        self.columns[name] = Column(name, *about, **more)


class Sheet:
    """Everything a question can be asked with, for one person: what they may not read is not in it."""

    def __init__(self, domain, sources, may_read=lambda cls: True, currency=""):
        self.domain, self.currency = domain, currency
        self.sources = sources
        self.table = {cls: snake(cls) + ("_" if snake(cls) in TAKEN else "") for cls in domain.classes if may_read(cls)}
        self.things = {name: self.thing(name, cls) for cls, name in self.table.items()}

    def thing(self, name, cls):
        domain, spec = self.domain, self.domain.classes[cls]
        out = Thing(name, cls, spec.get("description", ""))
        out.add("id", ID, "bigint", about=f"stands for this {name.strip('_').replace('_', ' ')} here, only to join with")
        for word, kind in domain.words(cls, 0).items():
            self.word(out, cls, word, kind)
        for term, about in domain.terms_of(cls).items():
            out.add(term, TERM, "boolean", term, about["definition"])
        for link, to in domain.refs(cls).items():
            if to in self.table:
                about = spec["refs"][link]
                out.add(f"{link}_id", LINK, "bigint", link, sentences(about.get("description"), empty(about)), to=to)
        for rule in domain.relations.values():
            if rule["from"] == cls and "match_steps" in rule and rule["to"] in self.table:
                says = f"the {self.table[rule['to']]} it belongs to. Worked out by an approved rule. Empty means: none was found"
                out.add(f"{rule['name']}_id", LINK, "bigint", rule["name"], says, to=rule["to"])
        return out

    def word(self, out, cls, word, kind):
        about = self.domain.metrics.get(word) or self.domain.field(cls, word)
        says = [about.get("description"), empty(about)]
        if about.get("values"):
            says.insert(1, f"One of: {', '.join(repr(v) for v in about['values'])}")
        if about.get("taken_off"):
            says.append(f"The amounts with {' or '.join(map(repr, about['taken_off']))} go the other way")
        if kind == "masked_ref":
            says.append("Only the last four digits are here")
        if kind == "period":
            for end, name in (("start", "the first day"), ("end", "the last day")):
                out.add(f"{word}_{end}", WORD, "date", f"{word}.{end}", sentences(name, *says))
            return
        part = next(iter(PARTS.get(kind, {})), None)
        unit = part and self.has_unit(cls, word, part)
        if part == "currency" and not unit:
            says.append(f"In {self.currency}" if self.currency else None)
        out.add(word, WORD, SQL.get(kind, "text"), word, sentences(*says), values=tuple(about.get("values", ())))
        if unit:
            out.add(f"{word}_unit", UNIT, "text", word, f"the {part} of {word}")

    def has_unit(self, cls, word, part):
        """Does any source write the unit or the currency down? A page always can, a database only in a column of its own."""
        base = next(iter(rules.words_of(self.domain.metrics[word]["value"])), word) if word in self.domain.metrics else word
        return any(gives(s.m, cls, f"{base}.{part}") for s in self.sources)

    def schema(self):
        """{table: {column: type}}, for the parser."""
        return {t.name: {c.name: c.sql for c in t.columns.values()} for t in self.things.values()}

    def text(self, order=lambda some: some):
        """All of it in words, for the model. Another order for every reading."""
        return "\n\n".join(self.one_text(t, order) for t in order(list(self.things.values())))

    def one_text(self, thing, order):
        lines = [f"{thing.name}: {thing.about}"]
        for c in order(list(thing.columns.values())):
            kind = f"{c.sql} -> {self.table[c.to]}.id" if c.to else c.sql
            lines.append(f"  {c.name} ({kind}): {c.about}")
        if runs := self.domain.runs(thing.cls):
            counts = "still counts" if runs.get("last_day_counts") else "no longer counts"
            lines.append(f"  It holds from {runs['from']} to {runs['until']}, and that last day {counts}.")
        return "\n".join(lines)


def empty(about):
    return f"Empty means: {about['empty']}" if about.get("empty") else None


def sentences(*parts):
    return " ".join(p if p.endswith(".") else f"{p}." for p in (re.sub(r"\s+", " ", p).strip() for p in parts if p))
