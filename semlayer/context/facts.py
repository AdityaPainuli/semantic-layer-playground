"""Reads records in ontology words, from every source that has a signed mapping.

The mapping gives the names, this file writes the SQL. It runs live on the client's database, and on our own
Postgres for values that were read from documents. The same thing found in two sources becomes one record.
"""

import time

from semlayer.packs.mapping import address, target
from semlayer.values import PARTS, last4_sql, name_sql, norm, norm_sql, parse

SYMBOL = {"before": "<", "after": ">", "below": "<", "above": ">"}


def q(name):
    return '"' + str(name).replace('"', '""') + '"'


class Source:
    """One source at question time: its signed mapping, and a way to run a read-only query on it."""

    def __init__(self, id, m, run, place, trust):
        self.id, self.m, self.run, self.place, self.trust = id, m, run, place, trust


# ---------- one query ----------


def build_sql(domain, m, alias, words, filters):
    """Every name comes from the mapping, every value is a parameter."""
    names, joins, select, tests, params = {(): alias}, [], [], [], []

    def follow(path):
        if path not in names:
            parent, record = follow(path[:-1]), alias
            for ref in path[:-1]:
                record = target(m["records"][record]["links"][ref])
            link, names[path] = m["records"][record]["links"][path[-1]], "_".join(path)
            on = " and ".join(f"{q(names[path])}.{q(theirs)} = {q(parent)}.{q(ours)}" for ours, theirs in link["on"].items())
            joins.append(f"left join {m_table(m, link['to'])} {q(names[path])} on {on}")
        return names[path]

    def column(word):
        path, record, (name,) = address(m, alias, word)
        return f"{q(follow(path))}.{q(name)}", record

    for word in words:
        place, private = column(word)[0], domain.type_of(m["records"][alias]["class"], word) == "masked_ref"
        select.append(f"{last4_sql(place) if private else place} as {q(word)}")  # the full number stays where it is
    for word, op, value in filters:
        place, record = column(word)
        codes = m["tables"][record].get("codes", {}).get(word.rpartition(".")[2])
        kind = domain.type_of(m["records"][alias]["class"], word)
        if op in SYMBOL:
            tests.append(f"{place} {SYMBOL[op]} %s")
            params.append(value)
        elif op == "from" or op == "to":
            tests.append(f"{place} {'>=' if op == 'from' else '<='} %s")
            params.append(value)
        elif op == "like":
            for part in value.split():
                tests.append(f"{norm_sql(place)} like %s")
                params.append(f"%{part}%")
        else:  # one of
            if codes:
                value = [code for code, meaning in codes.items() if norm(meaning) in value]
                tests.append(f"{place}::text = any(%s)")
            elif kind in ("date", "money", "decimal", "int", "bool"):
                tests.append(f"{place} = any(%s)")
            else:
                form = {"masked_ref": last4_sql, "person_name": name_sql}.get(kind, norm_sql)
                tests.append(f"{form(place)} = any(%s)")
            params.append(value)
    table = m["tables"][alias]
    for name, allowed in table.get("where", {}).items():
        tests.append(f"{q(alias)}.{q(name)} = any(%s)")
        params.append(allowed)
    key = " || ' ' || ".join(f"{q(alias)}.{q(k)}::text" for k in table["row_key"])
    lines = [f"select {', '.join([f'{key} as {q("#row")}', *select])}", f"from {m_table(m, alias)} {q(alias)}", *joins]
    lines += ["where " + "\n  and ".join(tests)] if tests else []
    return "\n".join([*lines, f"order by {q(alias)}.{q(table['row_key'][0])}"]), params


def m_table(m, alias):
    return ".".join(q(part) for part in m["tables"][alias]["from"].split("."))


# ---------- records ----------


class World:
    """The records one question needs, from every source, each real thing once."""

    def __init__(self, domain, sources, locale=None):
        self.domain, self.sources, self.locale = domain, sources, locale or {}
        self.known, self.log, self.lost, self.asked, self.unread = {}, [], {}, {}, {}

    # ---------- reading ----------

    def read(self, cls, words, filters):
        """Raw records of one class from every source. A filter a source cannot apply is applied later, in code."""
        out = []
        for source in self.sources:
            if source.id in self.lost:
                continue
            for alias, record in source.m["records"].items():
                if record["class"] == cls and "row_key" in source.m.get("tables", {}).get(alias, {}):
                    out += self.read_one(source, alias, cls, words, filters)
        return out

    def read_one(self, source, alias, cls, words, filters):
        domain, m = self.domain, source.m
        links = [w for w in words if w in domain.refs(cls) and m["records"][alias].get("links", {}).get(w)]
        keys = [f"{ref}.{k}" for ref in links for k in self.deep_key(domain.refs(cls)[ref])]
        own = [s for w in words if w not in domain.refs(cls) for s in domain.spell(cls, w)]
        here = list(dict.fromkeys(w for w in [*own, *keys] if address(m, alias, w)))
        usable = [f for f in self.plain(cls, filters) if address(m, alias, f[0])]
        rows = self.once(source, cls, *build_sql(domain, m, alias, here, usable))
        codes = m["tables"][alias].get("codes", {})
        out = []
        for row in rows:
            own = {w: codes.get(w, {}).get(row[w], row[w]) for w in here if w not in keys}
            record = self.typed(cls, own, m)
            for ref in links:
                record[ref] = self.linked_identity(domain.refs(cls)[ref], row, f"{ref}.", m)
            place = source.place(m, alias, row["#row"])
            out.append({"#place": place, "#trust": source.trust, "#identity": domain.identity(cls, record), **record})
        return out

    def once(self, source, cls, query, params):
        """Runs a query. One question often needs the same rows twice, they are only read the first time."""
        same = (source.id, query, repr(params))
        if same in self.asked:
            return self.asked[same]
        started = time.time()
        try:
            rows = source.run(query, params)
        except Exception as error:  # a source that is down must not look like a source with no records
            self.lost[source.id] = f"{type(error).__name__}: {error}".splitlines()[0]
            return []
        took = round(1000 * (time.time() - started))
        self.log.append({"source": source.id, "class": cls, "sql": query, "params": params, "rows": len(rows), "ms": took})
        self.asked[same] = rows
        return rows

    def deep_key(self, cls):
        """The single values that identify a record, through its links: company.name, account_number."""
        refs = self.domain.refs(cls)
        return [
            f"{w}.{k}" if w in refs else w
            for w in self.domain.key_words(cls)
            for k in (self.deep_key(refs[w]) if w in refs else [""])
        ]

    def typed(self, cls, raw, m):
        """Source values in one form. A part from a column of its own wins over the default."""
        out, locale = {}, m.get("locale", self.locale)
        for word, value in raw.items():
            first, _, part = word.partition(".")
            kind = self.domain.type_of(cls, first)
            try:
                parsed = parse(PARTS[kind][part] if part else kind, value, locale)
            except ValueError:  # left out, and said
                at = (m["source"], f"{cls}.{first}")
                self.unread[at] = self.unread.get(at, 0) + 1
                continue
            if part:
                out |= {word: parsed[""]} if parsed else {}
            else:
                out |= {f"{word}.{p}" if p else word: v for p, v in parsed.items() if f"{word}.{p}" not in out}
        return out

    def linked_identity(self, cls, row, at, m):
        """The identity of the record a link points at, from the columns that were joined in."""
        refs, record = self.domain.refs(cls), {}
        plain = {w: row[at + w] for w in self.domain.key_words(cls) if w not in refs and at + w in row}
        record |= self.typed(cls, plain, m)
        for w in self.domain.classes[cls]["identity"]["key"]:
            if w in refs:
                record[w] = self.linked_identity(refs[w], row, f"{at}{w}.", m)
        return self.domain.identity(cls, record)

    # ---------- filters ----------

    def plain(self, cls, filters):
        """Filters as tests on single values. "is one of these records" becomes a test on what identifies them."""
        out = []
        for word, op, value in filters:
            to = cls if word == "" else self.domain.refs(cls).get(word)
            if op == "one of" and to:
                out += self.key_tests(to, f"{word}." if word else "", value)
            elif op == "within":
                start, end = value
                period = self.domain.type_of(cls, word) == "period"
                out += [(f"{word}.start" if period else word, "from", start), (f"{word}.end" if period else word, "to", end)]
            else:
                out.append((word, op, value))
        return out

    def key_tests(self, cls, at, identities):
        out = []
        for n, word in enumerate(self.domain.classes[cls]["identity"]["key"], 1):
            values = {i[n] for i in identities}
            field = self.domain.field(cls, word)
            if word in self.domain.refs(cls):
                out += self.key_tests(self.domain.refs(cls)[word], f"{at}{word}.", values)
            elif "derived" in field:
                source = field["derived"]["args"][0]["path"]
                out.append((at + source, "one of", sorted({s for v in values for s in self.domain.spellings(cls, v)})))
            elif field["type"] == "period":
                out.append((f"{at}{word}.start", "one of", sorted({v[0] for v in values})))
            else:
                out.append((at + word, "one of", sorted(values)))
        return out

    def through_link(self, cls, word, op, value):
        """A filter on a linked thing, as "one of these records". Works even if this source does not hold the word."""
        first, _, rest = word.partition(".")
        to = self.domain.refs(cls).get(first)
        if to and rest:
            return first, "one of", {r["#identity"] for r in self.load(to, [], [(rest, op, value)])} - {None}
        return word, op, value

    def holds(self, cls, record, filters):
        """Does this record pass? If the sources disagree on a value, it passes when one of them does."""
        for word, op, value in filters:
            if word == "":
                found = record["#identity"] in value
            elif op == "within":
                ends = self.ends(cls, record, word)
                found = None not in ends and value[0] <= ends[0] and ends[1] <= value[1]
            else:
                said = [v for v, _ in record["#differs"].get(word, [])] or [record.get(word)]
                found = any(self.passes(cls, word, v, op, value) for v in said if v is not None)
            if not found:
                return False
        return True

    def passes(self, cls, word, mine, op, value):
        if op in SYMBOL:
            return mine < value if SYMBOL[op] == "<" else mine > value
        if op == "like":
            return all(part in norm(mine) for part in value.split())
        return (self.domain.compared(cls, word, mine) if isinstance(mine, str) else mine) in value

    def ends(self, cls, record, word):
        if self.domain.type_of(cls, word) == "period":
            return record.get(f"{word}.start"), record.get(f"{word}.end")
        return record.get(word), record.get(word)

    # ---------- the one entry ----------

    def load(self, cls, words, filters=()):
        """Records of one class that pass the filters, with these words filled in, whatever source holds them."""
        filters = [self.through_link(cls, *f) for f in filters]
        refs = self.domain.refs(cls)
        own = {w.partition(".")[0] for w in words} | {w for w in self.domain.classes[cls]["identity"]["key"]}
        own |= {f[0] for f in filters if f[0]}
        own = [s for w in own for s in ([w] if w in refs else self.domain.spell(cls, w))]
        raw = self.read(cls, own, filters)
        key = set(self.domain.key_words(cls))
        if any(f[0] and f[0] not in key for f in filters):
            # A source may say something else about the same record. Read those records again, everywhere.
            ids = {r["#identity"] for r in raw} - {None}
            raw = [r for r in raw if r["#identity"] is None] + (self.read(cls, own, [("", "one of", ids)]) if ids else [])
            raw = [r for r in raw if r["#identity"] is None or r["#identity"] in ids]
        merged = [r for r in self.combine(cls, raw) if self.holds(cls, r, filters)]
        self.remember(cls, merged)
        self.fill(cls, merged, words)
        return merged

    def fill(self, cls, records, words):
        """Load the linked records that a word such as account.holder.name goes through."""
        refs, needed = self.domain.refs(cls), {}
        for word in words:
            first, _, rest = word.partition(".")
            if first in refs and rest:
                needed.setdefault(first, []).append(rest)
        for ref, rest in needed.items():
            ids = {r.get(ref) for r in records} - {None}
            if ids:
                self.load(refs[ref], rest, [("", "one of", ids)])

    def remember(self, cls, records):
        for r in records:
            if r["#identity"]:
                mine = self.known.setdefault(cls, {}).setdefault(r["#identity"], r)
                mine.update({k: v for k, v in r.items() if k not in mine})

    def combine(self, cls, raw):
        """One record per identity. The most trusted source comes first. Different values are kept, to show both."""
        out, apart = {}, self.domain.classes[cls]["identity"].get("across_sources") == "keep"
        for n, r in enumerate(sorted(raw, key=lambda r: -r["#trust"])):
            same = (r["#identity"], r["#place"]["source"] if apart else "") if r["#identity"] else ("alone", n)
            one = out.setdefault(same, {"#identity": r["#identity"], "#from": [], "#said": {}})
            one["#from"].append(r["#place"])
            for word, value in r.items():
                if word.startswith("#") or value is None:
                    continue
                one.setdefault(word, value)
                one["#said"].setdefault(word, []).append((value, r["#place"]))
        for one in out.values():
            one["#differs"] = {
                word: said
                for word, said in one["#said"].items()
                if word not in self.domain.refs(cls) and len({self.domain.compared(cls, word, v) for v, _ in said}) > 1
            }
        return list(out.values())

    def value(self, cls, record, word):
        """The value of a word for one record. Follows links by identity, so the parts can come from different sources."""
        first, _, rest = word.partition(".")
        to = self.domain.refs(cls).get(first)
        if to is None:
            if self.domain.type_of(cls, word) == "period":
                ends = record.get(f"{word}.start"), record.get(f"{word}.end")
                return None if None in ends else ends
            return record.get(word)
        other = record.get(first)
        if other is None or not rest:
            return other
        found = self.known.get(to, {}).get(other)
        return self.value(to, found, rest) if found else None

    def compared_value(self, cls, record, word):
        """The value in the form two sources are compared in."""
        return self.domain.compared(*self.domain.end_of(cls, word), self.value(cls, record, word))
