"""Connector for a client's Postgres. Reads only, and only when asked. Nothing is copied to our side."""

import json

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

SAMPLE_ROWS = 1000
TEXTS = ("text", "character", "character varying")
FEW = 12  # a column with this many different values or fewer may hold codes


class Database:
    connector, mode, trust, engine = "database", "live", 4, "connector.postgres@1"

    def __init__(self, id, url):
        self.id, self.url = id, url

    def run(self, query, params=()):
        with psycopg.connect(self.url, row_factory=dict_row, connect_timeout=5) as db:
            db.read_only = True
            return db.execute(query, params).fetchall()

    def snapshot(self):
        """What the database looks like now: {table: {column: type}}. Compared later to notice a change."""
        out = {}
        for r in self.run(
            "select table_name t, column_name c, data_type d from information_schema.columns "
            "where table_schema = 'public' order by table_name, ordinal_position"
        ):
            out.setdefault(r["t"], {})[r["c"]] = r["d"]
        return out

    def never_empty(self):
        """The columns the database does not let anyone leave empty: {table.column}."""
        return {
            f"{r['t']}.{r['c']}"
            for r in self.run(
                "select table_name t, column_name c from information_schema.columns "
                "where table_schema = 'public' and is_nullable = 'NO'"
            )
        }

    def keys(self):
        """Primary keys and the links the database declares itself."""
        primary, links = {}, {}
        for r in self.run(
            "select c.contype::text k, c.conrelid::regclass::text t, a.attname c, c.confrelid::regclass::text rt, ra.attname rc "
            "from pg_constraint c cross join lateral unnest(c.conkey) with ordinality as k(col, n) "
            "join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.col "
            "left join pg_attribute ra on ra.attrelid = c.confrelid and ra.attnum = c.confkey[k.n] "
            "where c.connamespace = 'public'::regnamespace and c.contype in ('p', 'f') order by t, k.n"
        ):
            if r["k"] == "p":
                primary.setdefault(r["t"], []).append(r["c"])
            else:
                links[f"{r['t']}.{r['c']}"] = f"{r['rt']}.{r['rc']}"
        return primary, links

    def profile(self):
        """Connect, read the schema, look at up to 1,000 rows per table."""
        primary, links = self.keys()
        tables = {}
        for table, columns in self.snapshot().items():
            name = sql.Identifier(table)
            count = self.run(sql.SQL("select count(*) n from {}").format(name))[0]["n"]
            rows = self.sample(table)
            about = {}
            for column, kind in columns.items():
                values = [str(r[column]) for r in rows if r[column] is not None]
                different = list(dict.fromkeys(values))
                about[column] = {
                    "type": kind,
                    "filled": len(values),
                    "different": len(different),
                    "samples": different[:20],
                    "codes": different
                    if len(different) <= FEW and max(map(len, different), default=99) <= 2 and kind in TEXTS
                    else [],
                }
            tables[table] = {
                "rows": count,
                "looked_at": len(rows),
                "key": primary.get(table, []),
                "columns": about,
                "first_rows": json.loads(json.dumps(rows[:4], default=str)),
            }
        return {"tables": tables, "links": links}

    def sample(self, table):
        return self.run(sql.SQL("select * from {} limit {}").format(sql.Identifier(table), SAMPLE_ROWS))

    def different(self, table, expressions):
        """(rows, different combinations, rows with an empty part), counted on every row."""
        parts = ", ".join(expressions)
        empty = " or ".join(f"{e} is null" for e in expressions)
        r = self.run(
            sql.SQL(f"select count(*) n, count(distinct ({parts})) d, count(*) filter (where {empty}) e from {{}}").format(
                sql.Identifier(table)
            )
        )[0]
        return r["n"], r["d"], r["e"]

    def link_candidates(self, column, tables):
        """Every column this one could point at: {address: values found there}. Tested on all rows."""
        table, name = column.split(".")
        found = {}
        for other, about in tables.items():
            for key, seen in about["columns"].items():
                if (other, key) == (table, name) or seen["different"] != about["looked_at"] or not seen["filled"]:
                    continue
                if (seen["type"] in ("text", "character varying")) != (
                    tables[table]["columns"][name]["type"] in ("text", "character varying")
                ):
                    continue
                r = self.run(
                    sql.SQL(
                        "select count({c}) filled, count(*) filter (where {c}::text in (select {k}::text from {o})) found, "
                        "(select count({k}) = count(distinct {k}) from {o}) is_key from {t}"
                    ).format(c=sql.Identifier(name), k=sql.Identifier(key), o=sql.Identifier(other), t=sql.Identifier(table))
                )[0]
                if r["found"] and r["is_key"]:
                    found[f"{other}.{key}"] = f"{r['found']} of {r['filled']}"
        return found
