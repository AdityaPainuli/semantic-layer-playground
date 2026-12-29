"""Fills the tables a query uses, and runs it on them.

The rows come the same way as for any other question: through the signed mapping, from every source, each real thing once,
with the approved rules applied, and only what this person may see. They stand in temporary tables of our own Postgres while
the question is being answered, and are gone when the connection closes. The query runs there as a role that can read these
tables and nothing else."""

from datetime import date
from decimal import Decimal

import psycopg
from psycopg import sql
from psycopg.rows import tuple_row

from semlayer.audit import receipts
from semlayer.audit.steps import READ, note, step
from semlayer.context import rules
from semlayer.context.gather import gather, unit_of
from semlayer.context.wording import names_of
from semlayer.knowledge.store import system
from semlayer.query.words import ID, LINK, TERM, UNIT
from semlayer.values import norm

ROLE = "semlayer_query"  # may do nothing, see db/system.sql
SECONDS, MOST = 10, 5000  # a query that takes longer or gives more rows than that is not an answer


class Failed(Exception):
    """What the database said about a query."""


class Shelf:
    """The tables of one question, for one person."""

    def __init__(self, sheet, world, rule_of, actor, today):
        self.sheet, self.world, self.rule_of, self.actor, self.today = sheet, world, rule_of, actor, today
        self.domain = world.domain
        self.numbers = {}  # {class: {what identifies a record: the id it has here}}
        self.words, self.unclear = {}, {}  # {table: columns that are filled}, {(table, column): records that fit several}
        self.records = {}  # {table: {id: record}}
        self.db = None

    def __enter__(self):
        self.db = system()
        self.db.autocommit, self.db.row_factory = True, tuple_row
        return self

    def __exit__(self, *_):
        self.db.close()

    # ---------- filling ----------

    def fill(self, uses):
        """Makes sure that these words are there: {table: columns}. A table that lacks one is read again as a whole."""
        with self.db.transaction():
            self.db.execute("reset role")
            for name, columns in uses.items():
                if name not in self.words or not columns <= self.words[name]:
                    self.put(name, columns | self.words.get(name, set()))
            self.lock()

    def lock(self):
        self.db.execute("select set_config('statement_timeout', %s, false)", [f"{SECONDS}s"])
        place = self.db.execute("select nspname from pg_namespace where oid = pg_my_temp_schema()").fetchone()
        if place:
            self.db.execute(sql.SQL("grant usage on schema {} to {}").format(*map(sql.Identifier, (place[0], ROLE))))
        self.db.execute(sql.SQL("set role {}").format(sql.Identifier(ROLE)))

    def put(self, name, columns):
        thing = self.sheet.things[name]
        used = [c for c in thing.columns.values() if c.name in columns or c.kind == ID]
        rows = self.read(thing, used)
        self.db.execute(sql.SQL("drop table if exists pg_temp.{}").format(sql.Identifier(name)))
        cells = sql.SQL(", ").join(sql.SQL("{} " + c.sql).format(sql.Identifier(c.name)) for c in used)
        self.db.execute(sql.SQL("create temp table {} ({})").format(sql.Identifier(name), cells))
        with self.db.cursor().copy(sql.SQL("copy pg_temp.{} from stdin").format(sql.Identifier(name))) as copy:
            for row in rows:
                copy.write_row(row)
        self.db.execute(sql.SQL("grant select on pg_temp.{} to {}").format(*map(sql.Identifier, (name, ROLE))))
        self.db.execute(sql.SQL("analyze pg_temp.{}").format(sql.Identifier(name)))
        self.words[name] = set(columns)

    def read(self, thing, used):
        """The rows of one table, every one with the id that the links of the others lead to."""
        cls, domain, world = thing.cls, self.domain, self.world
        terms = {c.name: domain.terms_of(cls)[c.word]["tests"] for c in used if c.kind == TERM}
        found_by = {c.name: domain.relations[c.word] for c in used if c.kind == LINK and c.word in domain.relations}
        words = {c.word.partition(".")[0] if domain.type_of(cls, c.word.partition(".")[0]) == "period" else c.word for c in used}
        words = [w for w in words if w and w not in domain.terms_of(cls) and w not in domain.relations]
        words += [t["path"] for tests in terms.values() for t in tests]
        words = list(dict.fromkeys(words))
        rule = [r] if (r := self.rule_of(cls)) else []
        scope = f"only what leads to {self.actor['name']}" if rule else "every row"
        receipts.fact_read(self.actor, "answer a question", cls, words, scope)
        with step(f"read {thing.name}", READ, about=cls, words=words):
            found = gather(world, cls, words, [], rule, [], self.rule_of)
            records = [*found.sure, *(r for r, _ in found.maybe)]
            note(records=len(records))
        numbers = [self.number(cls, r["#identity"] or ("alone", thing.name, n)) for n, r in enumerate(records)]
        self.records[thing.name] = dict(zip(numbers, records, strict=True))
        links = {name: self.placed(thing.name, name, relation, records) for name, relation in found_by.items()}
        out = []
        for number, r in self.records[thing.name].items():
            row = []
            for c in used:
                if c.kind == ID:
                    row.append(number)
                elif c.name in links:
                    row.append(links[c.name].get(id(r)))
                elif c.kind == LINK:
                    row.append(self.number(c.to, r[c.word]) if r.get(c.word) else None)
                elif c.kind == UNIT:
                    row.append(unit_of(world, cls, r, c.word))
                elif c.kind == TERM:
                    row.append(self.holds(cls, r, terms[c.name]))
                else:
                    row.append(world.value(cls, r, c.word) if "." not in c.word else r.get(c.word))
            out.append(row)
        return out

    def holds(self, cls, record, tests):
        """Is it late? True, False, or empty if nobody can tell."""
        ready = [(t["path"], t["test"], self.today if t["value"] == "today" else Decimal(t["value"])) for t in tests]
        return self.world.judge(cls, record, ready)[0]

    def number(self, cls, identity):
        """The id of a record in these tables. The same thing has the same one wherever a link leads to it."""
        known = self.numbers.setdefault(cls, {})
        return known.setdefault(identity, len(known) + 1)

    def placed(self, name, column, relation, records):
        """Which record belongs to which, by a rule of the ontology. The rule looks at everything there is, and not only at
        what this person may see: a payment of someone else can be what settled a bill."""
        start, domain = relation["from"], self.domain
        lefts, _, done, unclear = rules.place(self.world, relation, [], names_of(domain, start), names_of(domain, relation["to"]))
        self.unclear[name, column] = [x for x, *_ in unclear]
        at = lambda r: repr(sorted(repr(sorted(p.items())) for p in r["#from"]))  # noqa: E731
        ends = {at(x): done[id(x)][0]["#identity"] for x in lefts if id(x) in done}
        return {id(r): self.number(relation["to"], ends[at(r)]) for r in records if ends.get(at(r))}

    # ---------- running ----------

    def run(self, asked):
        """(names, rows) of a query that guard.py let through."""
        self.fill(asked.uses)
        with step("run the query", READ, sql=asked.sql):
            names, rows = self.fetch(asked.sql)
            note(rows=len(rows))
        return names, rows

    def fetch(self, text):
        try:
            with self.db.transaction():
                self.db.execute("set transaction read only")
                cursor = self.db.execute(text)
                rows = cursor.fetchmany(MOST + 1)
        except psycopg.Error as error:
            raise Failed(str(error).splitlines()[0]) from None
        if len(rows) > MOST:
            raise Failed(f"The result has more than {MOST} rows, that is no answer")
        return [c.name for c in cursor.description], rows

    def values(self, name, column):
        """What stands in one column of names or texts, every form once."""
        cls, word = self.sheet.things[name].cls, self.sheet.things[name].columns[column].word
        return sorted({v for r in self.records[name].values() if (v := self.world.value(cls, r, word)) is not None}, key=norm)


def facts(names, rows, closed):
    """What a model hears about a result. How many rows there are and what kind of values stand in them, and never a row.
    closed: the values of a column that the ontology itself lists."""
    different = len({tuple(map(str, r)) for r in rows})
    out = [f"{len(rows)} rows" + (f", only {different} of them different" if different < len(rows) else "")]
    for i, name in enumerate(names):
        there = [r[i] for r in rows if r[i] is not None]
        kinds, gone = {*map(str, there)}, len(rows) - len(there)
        if not there:
            says = "always empty" if rows else "nothing"
        elif isinstance(there[0], bool):
            says = " and ".join(f"{sum(v is b for v in there)} {str(b).lower()}" for b in (True, False) if b in there)
        elif isinstance(there[0], Decimal | int | float | date) and len(rows) > 1:
            says = f"{len(kinds)} different values, {min(there)} to {max(there)}"
        elif kinds <= set(closed.get(name, ())):
            says = ", ".join(sorted(map(repr, kinds)))
        else:
            what = "number" if isinstance(there[0], Decimal | int | float) else "day" if isinstance(there[0], date) else "text"
            says = f"{len(kinds)} different {what}s" if len(rows) > 1 else f"one {what}"
        out.append(f"  {name}: {says}" + (f", empty in {gone} rows" if there and gone else ""))
    return "\n".join(out)
