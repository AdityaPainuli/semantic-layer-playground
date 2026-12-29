"""Lets a query of the model through only if it asks for nothing but words of the ontology.

It is read as a tree and not searched as a text. Every table has to be a thing of the ontology or something the query made
itself, every column a word of it, and every function one of a short list. What runs afterwards is written from the tree, so
nothing that the parser did not understand can get to a database.
"""

import logging
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

logging.getLogger("sqlglot").setLevel(logging.ERROR)  # what it cannot read is refused here, nobody has to hear of it twice

# Nothing that reads a setting, a file, another table or the clock, and nothing that waits.
FUNCTIONS = {
    *(
        "Sum Avg Count CountIf Min Max Median Mode Stddev StddevPop StddevSamp Variance VariancePop Corr PercentileCont PercentileDisc"
    ).split(),
    *(
        "Coalesce Nullif Greatest Least Case If Cast TryCast Abs Round Floor Ceil Sign Mod Pow Sqrt Ln Exp Exists And Or Xor"
    ).split(),
    *(
        "Extract DateTrunc TimestampTrunc TimeToStr StrToDate StrToTime DateFromParts Date DateAdd DateSub DateDiff TsOrDsToDate"
    ).split(),
    *(
        "Lower Upper Trim Length Concat ConcatWs Substring Left Right SplitPart Replace StrPosition Initcap GroupConcat ArrayAgg"
    ).split(),
    *("RowNumber Rank DenseRank Ntile Lag Lead FirstValue LastValue NthValue PercentRank CumeDist LogicalAnd LogicalOr").split(),
    *("GenerateSeries ExplodingGenerateSeries GenerateDateArray Unnest Any All Array ToNumber ToChar Interval").split(),
}
NAMED = {
    "age",
    "to_char",
    "make_date",
    "make_interval",
    "date_part",
    "bool_and",
    "bool_or",
    "every",
    "initcap",
    "justify_days",
    "div",
    "trunc",
}
TYPES = {
    *(
        "TEXT VARCHAR CHAR DECIMAL INT BIGINT SMALLINT DOUBLE FLOAT BOOLEAN DATE TIMESTAMP TIMESTAMPTZ TIME INTERVAL ARRAY"
    ).split(),
}
CLOCK = (exp.CurrentDate, exp.CurrentTimestamp, exp.CurrentTime, exp.CurrentDatetime)
NOT_A_READ = (exp.Into, exp.Lock, exp.Command, exp.DML, exp.DDL, exp.Placeholder, exp.Parameter, exp.SessionParameter)


class NotAllowed(Exception):
    """The message is for the model: what it may not use, or what does not exist."""


@dataclass
class Asked:
    """A query that may run."""

    tree: exp.Expression
    uses: dict = field(default_factory=dict)  # {table: the columns it reads}

    @property
    def sql(self):
        return self.tree.sql("postgres", comments=False)

    @property
    def columns(self):
        return [c.alias_or_name for c in self.tree.selects]


def allow(sql, sheet, today):
    """The query as a tree with every name written out. Raises NotAllowed."""
    try:
        trees = [t for t in sqlglot.parse(sql, read="postgres") if t and not isinstance(t, exp.Semicolon)]
    except SqlglotError as error:
        raise NotAllowed(f"This is not a query I can read: {str(error).splitlines()[0]}") from None
    if len(trees) != 1 or not isinstance(trees[0], exp.Query):
        raise NotAllowed("Write one single SELECT, and nothing else.")
    tree = trees[0].transform(lambda node: on_that_day(node, today))
    look_through(tree, sheet)
    try:
        tree = qualify(tree, dialect="postgres", schema=sheet.schema(), validate_qualify_columns=True)
    except SqlglotError as error:
        raise NotAllowed(f"{str(error).splitlines()[0]} Use only the tables and columns you were given.") from None
    # A name can stand for a table of the query itself only after that one was made. Before, the database takes it for its own.
    for scope in scopes(tree):
        if other := next((x for x in scope.sources.values() if is_thing(x) and x.name not in sheet.things), None):
            raise NotAllowed(f"There is no table {other.name}. There are only: {', '.join(sheet.things)}.")
    if whole := tree.find(exp.TableColumn):
        raise NotAllowed(f"{whole.name} is a table and not a column.")
    names = [s.alias_or_name for s in tree.selects]
    if twice := {n for n in names if names.count(n) > 1}:
        raise NotAllowed(f"Give every column of the result a name of its own: {', '.join(sorted(twice))} is there twice.")
    return Asked(tree, uses(tree, sheet))


def on_that_day(node, today):
    """The clock of a database says another day than the one the question is asked on."""
    if isinstance(node, exp.Anonymous) and node.name.lower() in ("now", "clock_timestamp", "statement_timestamp"):
        return exp.cast(exp.Literal.string(str(today)), "timestamp")
    if isinstance(node, CLOCK):
        kind = "date" if isinstance(node, exp.CurrentDate) else "timestamp"
        return exp.cast(exp.Literal.string(str(today)), kind)
    return node


def look_through(tree, sheet):
    made = {w.alias for w in tree.find_all(exp.CTE)}
    for node in tree.walk():
        if isinstance(node, NOT_A_READ):
            raise NotAllowed("Only reading is possible: one SELECT without anything that changes, locks or stores.")
        if isinstance(node, exp.Table):
            if isinstance(node.this, exp.Func):
                continue  # generate_series, looked at as a function
            if node.args.get("db") or node.args.get("catalog") or node.name not in made and node.name not in sheet.things:
                raise NotAllowed(f"There is no table {node.sql('postgres')}. There are only: {', '.join(sheet.things)}.")
        elif isinstance(node, exp.Anonymous):
            if node.name.lower() not in NAMED:
                raise NotAllowed(f"The function {node.name} cannot be used here.")
        elif isinstance(node, exp.Func) and type(node).__name__ not in FUNCTIONS:
            raise NotAllowed(f"The function {node.sql_name().lower()} cannot be used here.")
        elif isinstance(node, exp.DataType) and getattr(node.this, "name", None) not in TYPES:
            raise NotAllowed(f"The type {node.sql('postgres')} cannot be used here.")


def scopes(tree):
    return list(traverse_scope(tree))


def is_thing(source):
    return isinstance(source, exp.Table) and not isinstance(source.this, exp.Func)


def uses(tree, sheet):
    """Which words of which things the whole query reads, those in a subquery included."""
    out = {}
    for scope in scopes(tree):
        for source in scope.sources.values():
            if is_thing(source):
                out.setdefault(source.name, set())
        for column in scope.columns:
            if at := origin(column, scope):
                out.setdefault(at[0], set()).add(at[1])
    return out


def origin(column, scope):
    """(table, column) of the ontology that a column is, also through subqueries. None if it is worked out from others."""
    source, around = scope.sources.get(column.table), scope
    while source is None and around.parent:
        around = around.parent
        source = around.sources.get(column.table)
    if is_thing(source):
        return source.name, column.name
    if not isinstance(source, Scope):
        return None
    while source.set_operation_scopes:
        source = source.set_operation_scopes[0]
    chosen = next((s for s in getattr(source.expression, "selects", []) if s.alias_or_name == column.name), None)
    inner = chosen.unalias() if chosen else None
    return origin(inner, source) if isinstance(inner, exp.Column) else None
