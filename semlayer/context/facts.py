"""Reads records in ontology words, from every source that has a signed mapping.

The mapping gives the names, this file writes the SQL. It runs live on the client's database, and on our own
Postgres for values that were read from documents. The same thing found in two sources becomes one record.

A filter has three outcomes: it passes, it does not, or nobody can tell because the value is missing, the sources
disagree on it, or a period lies only partly in the time asked for. Those records are kept apart and never dropped in silence.
"""

import time
from datetime import date, timedelta

from semlayer.audit.steps import READ, note, step
from semlayer.packs.mapping import address, target
from semlayer.values import PARTS, last4_sql, name_sql, norm, norm_sql, parse

SYMBOL = {"before": "<", "after": ">", "below": "<", "above": ">"}


def q(name):
    return '"' + str(name).replace('"', '""') + '"'


class Ids(set):
    """The records a filter on a linked thing leads to, and in "maybe" those it may lead to."""

    def __init__(self, sure=(), maybe=()):
        super().__init__(sure)
        self.maybe = set(maybe) - self


class Source:
    """One source at question time: its signed mapping, and a way to run a read-only query on it.

    m is the mapping without the words that are paused, "whole" is all of it."""

    def __init__(self, id, m, run, place, trust, whole=None, live=False):
        self.id, self.m, self.run, self.place, self.trust, self.whole = id, m, run, place, trust, whole or m
        self.live = live  # a database: what is not in there is nowhere


# ---------- one query ----------


def build_sql(domain, m, alias, words, filters, must=()):
    """Every name comes from the mapping, every value is a parameter. A row without a value for a filter is kept: code
    decides what that means. What a person may see is in "must", and there a row without a value is left out."""
    names, joins, select, tests, params = {(): alias}, [], [], [], []

    def follow(path):
        if path not in names:
            parent, record = follow(path[:-1]), alias
            for ref in path[:-1]:
                record = target(m["records"][record]["links"][ref])
            link, name = m["records"][record]["links"][path[-1]], "_".join(path)
            names[path] = name if name not in names.values() else f"{name} {len(names)}"  # a link may be called like its table
            on = " and ".join(f"{q(names[path])}.{q(theirs)} = {q(parent)}.{q(ours)}" for ours, theirs in link["on"].items())
            joins.append(f"left join {m_table(m, link['to'])} {q(names[path])} on {on}")
        return names[path]

    def column(word):
        path, record, (name,) = address(m, alias, word)
        return f"{q(follow(path))}.{q(name)}", record

    for word in words:
        place, private = column(word)[0], domain.type_of(m["records"][alias]["class"], word) == "masked_ref"
        select.append(f"{last4_sql(place) if private else place} as {q(word)}")  # the full number stays where it is
    for word, op, value, strict in [*((*f, False) for f in filters), *((*f, True) for f in must)]:
        place, record = column(word)
        before = len(tests)
        codes = m["tables"][record].get("codes", {}).get(word.rpartition(".")[2])
        kind = domain.type_of(m["records"][alias]["class"], word)
        if isinstance(value, date) and op in ("after", "to") and value.year < 9000:
            tests.append(
                f"{place} {'>=' if op == 'after' else '<'} %s"
            )  # with a time of day, the last day goes on until midnight
            params.append(value + timedelta(days=1))
        elif op in SYMBOL:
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
                known, value = list(codes), [code for code, meaning in codes.items() if norm(meaning) in value]
                tests.append(f"{place}::text = any(%s)")
                if not strict:  # a code nobody has explained yet may mean anything
                    tests[-1] += f" or {place}::text <> all(%s)"
                    params.append(value)
                    value = known
            elif kind in ("date", "money", "decimal", "int", "bool"):
                tests.append(f"{place}{'::date' if kind == 'date' else ''} = any(%s)")
            else:
                form = {"masked_ref": last4_sql, "person_name": name_sql}.get(kind, norm_sql)
                tests.append(f"{form(place)} = any(%s)")
            params.append(value)
        if not strict and not domain.may_be_empty(m["records"][alias]["class"], word):
            tests[before:] = [f"({' and '.join(tests[before:])} or {place} is null)"]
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

    def __init__(self, domain, sources, locale=None, whole=True):
        self.domain, self.sources, self.locale = domain, sources, locale or {}
        self.known, self.log, self.lost, self.asked, self.unread = {}, [], {}, {}, {}
        self.whole = whole  # not if a source of the workspace is not connected yet: nobody knows what it holds

    # ---------- reading ----------

    def read(self, cls, words, filters, must=()):
        """Raw records of one class from every source. A filter a source cannot apply is applied later, in code."""
        out = []
        for source in self.sources:
            if source.id in self.lost:
                continue
            for alias, record in source.m["records"].items():
                if record["class"] == cls and "row_key" in source.m.get("tables", {}).get(alias, {}):
                    out += self.read_one(source, alias, cls, words, filters, must)
        return out

    def read_one(self, source, alias, cls, words, filters, must):
        domain, m = self.domain, source.m
        links = [w for w in words if w in domain.refs(cls) and m["records"][alias].get("links", {}).get(w)]
        keys = [f"{ref}.{k}" for ref in links for k in self.deep_key(domain.refs(cls)[ref])]
        own = [s for w in words if w not in domain.refs(cls) for s in domain.spell(cls, w)]
        here = list(dict.fromkeys(w for w in [*own, *keys] if address(m, alias, w)))
        usable, sharp = ([f for f in self.plain(cls, some) if address(m, alias, f[0])] for some in (filters, must))
        query = build_sql(domain, m, alias, here, usable, sharp)
        # A number or a day can stand in a column of texts. The database cannot compare it then, but code can.
        rows = self.once(source, cls, *query, build_sql(domain, m, alias, here, (), sharp) if usable else None)
        codes = m["tables"][alias].get("codes", {})
        out = []
        for row in rows:
            own = {w: self.meaning(source, cls, w, row[w], codes.get(w)) for w in here if w not in keys}
            record = self.typed(cls, own, m)
            for ref in links:
                record[ref] = self.linked_identity(domain.refs(cls)[ref], row, f"{ref}.", m)
            place = source.place(m, alias, row["#row"])
            out.append({"#place": place, "#trust": source.trust, "#identity": domain.identity(cls, record), **record})
        return out

    def meaning(self, source, cls, word, value, codes):
        """What a code stands for. One that nobody has explained is not read, it could mean anything."""
        if not codes or value is None or str(value) in codes:
            return codes[str(value)] if codes and value is not None else value
        self.not_read(source.id, cls, word)
        return None

    def not_read(self, source, cls, word):
        self.unread[source, f"{cls}.{word}"] = self.unread.get((source, f"{cls}.{word}"), 0) + 1

    def once(self, source, cls, query, params, otherwise=None):
        """Runs a query. One question often needs the same rows twice, they are only read the first time."""
        same = (source.id, query, repr(params))
        if same in self.asked:
            return self.asked[same]
        started = time.time()
        try:
            with step(f"read {source.id}", READ, about=cls, sql=query, values=params):
                rows = source.run(query, params)
                note(rows=len(rows))
        except Exception as error:  # a source that is down must not look like a source with no records
            if otherwise and (getattr(error, "sqlstate", None) or "")[:2] in ("22", "42"):
                return self.once(source, cls, *otherwise)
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
                self.not_read(m["source"], cls, first)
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
                out += self.key_tests(to, f"{word}." if word else "", value | getattr(value, "maybe", set()))
            elif op == "within":
                start, end = value
                period = self.domain.type_of(cls, word) == "period"  # one that only touches the time asked for is read too
                out += [(f"{word}.end" if period else word, "from", start), (f"{word}.start" if period else word, "to", end)]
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
            sure, maybe = self.split(to, [], [(rest, op, value)])
            return first, "one of", Ids(*({r["#identity"] for r in some} - {None} for some in (sure, [r for r, _ in maybe])))
        return word, op, value

    def judge(self, cls, record, filters, ready=None):
        """Does this record pass? True, False, or None if nobody can tell, with the words in doubt and why.

        "ready" are the same filters after through_link, for a caller that has many records."""
        ready, doubts = ready or [self.through_link(cls, *f) for f in filters], []
        for (said, *_), (word, op, value) in zip(filters, ready, strict=True):
            found, why = self.test(cls, record, word, op, value)
            if found is False:
                return False, []
            if found is None:
                doubts.append((said, why))
        return (None, doubts) if doubts else (True, [])

    def holds(self, cls, record, filters, ready=None):
        """Does this record pass for sure?"""
        return self.judge(cls, record, filters, ready)[0] is True

    def test(self, cls, record, word, op, value):
        """One filter on one record: (True, False or None, why nobody can tell)."""
        if word == "":
            return record["#identity"] in value, ""
        if op == "within" and self.domain.type_of(cls, word) == "period":
            start, end = self.ends(cls, record, word)
            if start is None or end is None:
                return None, "unknown"
            inside = value[0] <= start and end <= value[1]
            return (True, "") if inside else (False, "") if end < value[0] or start > value[1] else (None, "partly")
        said = {v for v, _ in record["#said"].get(word, [])} or {record.get(word)}  # a sum of the ontology was never "said"
        said |= {v for v, _ in record["#differs"].get(word, [])}
        found = {self.passes(cls, word, v, op, value) for v in said if v is not None}
        if not found and self.domain.may_be_empty(cls, word):
            return False, ""
        if found in ({True}, {False}):
            return found.pop(), ""
        return None, "differs" if len(found) > 1 else "unknown"

    def passes(self, cls, word, mine, op, value):
        """True, False, or None if a link leads to something nobody can judge."""
        if op == "within":
            return value[0] <= mine <= value[1]
        if mine in getattr(value, "maybe", ()):
            return None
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

    def load(self, cls, words, filters=(), must=()):
        """Records of one class that pass the filters for sure, with these words filled in, whatever source holds them."""
        return self.split(cls, words, filters, must)[0]

    def split(self, cls, words, filters=(), must=()):
        """(records that pass, records that may pass as [(record, doubts)]). "must" is what a person may see: no maybe there."""
        given, filters, must = filters, *([self.through_link(cls, *f) for f in some] for some in (filters, must))
        refs = self.domain.refs(cls)
        own = {w.partition(".")[0] for w in words} | {w for w in self.domain.classes[cls]["identity"]["key"]}
        own |= {f[0] for f in [*filters, *must] if f[0]}
        own = [s for w in own for s in ([w] if w in refs else self.domain.spell(cls, w))]
        raw = self.read(cls, own, [f for f in filters if f[0]], [f for f in [*filters, *must] if not f[0] or f in must])
        key = set(self.domain.key_words(cls))
        if any(f[0] and f[0] not in key for f in [*filters, *must]):
            # A source may say something else about the same record. Read those records again, everywhere.
            ids = {r["#identity"] for r in raw} - {None}
            raw = [r for r in raw if r["#identity"] is None] + (self.read(cls, own, [], [("", "one of", ids)]) if ids else [])
            raw = [r for r in raw if r["#identity"] is None or r["#identity"] in ids]
        seen = [r for r in self.combine(cls, raw) if self.holds(cls, r, must, must)]
        judged = [(r, *self.judge(cls, r, given, filters)) for r in seen]
        sure, maybe = [r for r, found, _ in judged if found], [(r, doubts) for r, found, doubts in judged if found is None]
        for some in (sure, [r for r, _ in maybe]):
            self.remember(cls, some)
            self.fill(cls, some, words)
        return sure, maybe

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
                self.load(refs[ref], rest, must=[("", "one of", ids)])

    def remember(self, cls, records):
        for r in records:
            if r["#identity"]:
                mine = self.known.setdefault(cls, {}).setdefault(r["#identity"], r)
                mine.update({k: v for k, v in r.items() if k not in mine})
                mine.update({k: r[k] | mine[k] for k in ("#said", "#differs")})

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

    def differs(self, cls, record, word):
        """What each source says about a word, if they disagree. Follows links by identity, like value does."""
        first, _, rest = word.partition(".")
        to = self.domain.refs(cls).get(first)
        if to is None or not rest:
            return record["#differs"].get(word, [])
        found = self.known.get(to, {}).get(record.get(first))
        return self.differs(to, found, rest) if found else []

    def compared_value(self, cls, record, word):
        """The value in the form two sources are compared in."""
        return self.domain.compared(*self.domain.end_of(cls, word), self.value(cls, record, word))
