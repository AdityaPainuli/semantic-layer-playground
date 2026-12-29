"""The model writes the query, and code tells it what is wrong with it.

It knows the ontology and the question, and nothing else. It may look at a result first, and then it hears how many rows there
are and what kind of values stand in them. It never sees a row. When it hands a query in, code checks it. What code finds goes
back, and the model decides what to do about it: some of it is wrong in any case, and some is only unusual."""

import json
import os
import re
from dataclasses import dataclass, field
from datetime import timedelta

from semlayer import config
from semlayer.audit.steps import note, step
from semlayer.context.twice import turned
from semlayer.models.router import TEXT, shape
from semlayer.models.router import ask as ask_model
from semlayer.query import checks
from semlayer.query.guard import NotAllowed, allow, origin, scopes
from semlayer.query.rows import Failed, facts

LOOKS, TRIES = 3, 4  # how often it may look, and how many queries it may hand in
CHANGES = re.compile(r"\s*(delete|update|insert|merge|truncate|drop|alter|create)\b", re.IGNORECASE)

PROMPT = """You answer questions about {whose} with a PostgreSQL query. This is all there is, as tables:

{tables}

Today is {today}. Use that day, not the clock of the database. {calendar}

Question: {question}

Write one PostgreSQL query whose result is the answer.
- Show the number and the name of each thing that has a row, and every value the person asks for. A percentage is a number from 0 to 100. Do not round, code does.
- How long something took is the later day minus the earlier one, without adding a day.
- If it asks for one number, give one row with that number, and no list of what it is made of. Give several rows only if it asks for a list, or for a number for each of something.
- One row for each thing it asks about. Do not repeat a thing only to show details that nobody asked for.
- Compare names with = and write them as the question does. Code finds out how they are really written, and it says so if there is none like that.
- Use only numbers from the question or from the tables. Never estimate one.
- Join things only by their ids, along the arrows.
- If there can be several rows of one thing, add each list up on its own before you join it with another one.
- If no column holds what the question needs, say what is missing instead and write no query. Another column that is only near it is no answer. If it asks for two things and only one of them has a column, that is missing too.
- You see the columns and not what is in them. So never say that a name or a record is missing. Write the query and it will show.
{look}
Reply with one of these:
{ways}"""
LOOK = """- You can look at the result of a query before you decide. You hear how many rows it has and what kind of values, not the rows. Most questions do not need that.
"""
WAYS = {
    "answer": '- "answer": the query (sql), one sentence that says what it answers and how you understood the question (why), the columns '
    "that tell its rows apart (row_is, empty if there is one row), and for every value the question asks for the words it uses for it "
    "and your column (shows)",
    "look": '- "look": a query to look at first (sql)',
    "cannot": '- "cannot": what the data does not have, in one sentence',
}


@dataclass
class Written:
    """What came of one reading: a query with its result, or the reason why there is none."""

    question: str = ""
    why: str = ""
    asked: object = None  # guard.Asked
    names: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    row_is: list = field(default_factory=list)
    shows: list = field(default_factory=list)
    cannot: str = ""
    open: list = field(default_factory=list)  # what was still wrong when the tries were used up
    said: list = field(default_factory=list)  # what code sent back, for the page and the trace
    notes: list = field(default_factory=list)
    tested: dict = field(default_factory=dict)  # what a query without any result tested for, in words of the question


def write(question, shelf, whose, today, turn=0):
    """One reading of the question. "turn" gives every reading the ontology in another order."""
    tables = shelf.sheet.text(lambda some: turned(some, turn))
    looks = int(os.getenv("LOOKS", LOOKS))
    prompt = PROMPT.format(
        whose=whose or "a company",
        tables=tables,
        today=today,
        calendar=calendar(today),
        question=question,
        look=LOOK if looks else "",
        ways="\n".join(text for way, text in WAYS.items() if way != "look" or looks),
    )
    out, tries, looked, told = Written(question), 0, 0, set()
    while True:
        reply = ask(prompt, looked < looks)
        if "cannot" in reply or not reply.get("answer", {"sql": "-"})["sql"].strip():
            out.cannot = reply.get("cannot") or reply["answer"]["why"]
            missing = checks.said_to_be_missing(question, out.cannot, shelf) if tries < TRIES else []
            if not missing:
                return out
            tries, out.cannot = tries + 1, ""
            out.said.append({"sql": "", "heard": "\n".join(missing), "looked": False})
            prompt += "\n\nYou wrote no query. Code says:\n" + "\n".join(missing)
            continue
        if "look" in reply:
            looked += 1
            heard = look(reply["look"], shelf, today)
            out.said.append({"sql": reply["look"], "heard": heard, "looked": True})
            prompt += f"\n\nYou looked at:\n{reply['look']}\nIts result:\n{heard}"
            continue
        tries += 1
        out.why, out.row_is, out.shows = (reply["answer"][k] for k in ("why", "row_is", "shows"))
        bare = lambda name: name.rpartition(".")[2].strip('" ')  # noqa: E731
        out.row_is, out.shows = [bare(c) for c in out.row_is], [s | {"column": bare(s["column"])} for s in out.shows]
        text = reply["answer"]["sql"]
        if CHANGES.match(text):  # it understood the question, and that is why there is no answer
            out.cannot = "I only read. I change, add or delete nothing"
            return out
        if reads_nothing(text):  # select null: it had no query, and said why
            out.cannot = out.why
            return out
        with step("check the query", sql=text):
            wrong, unusual = check(question, text, shelf, out, today)
            unusual = [u for u in unusual if u[:40] not in told]
            told |= {u[:40] for u in unusual}
            note(wrong=wrong, unusual=unusual)
        out.open = wrong
        if not wrong and not unusual or tries == TRIES:
            return out
        heard = "\n".join(f"- {w}" for w in [*wrong, *unusual])
        out.said.append({"sql": text, "heard": heard, "looked": False})
        prompt += f"\n\nYou wrote:\n{text}\nCode checked it and says:\n{heard}\nGive the full answer again."


def calendar(today):
    """Which year is "this year"? A small model gets that wrong now and then, although it knows the day."""
    first = today.replace(day=1)
    before = (first - timedelta(days=1)).replace(day=1)
    return (
        f"So this year is {today.year} and last year is {today.year - 1}. This month began on {first}, and last month is "
        f"{before} to {first - timedelta(days=1)}."
    )


def reads_nothing(text):
    return not re.search(r"\bfrom\b", text, re.IGNORECASE)


def ask(prompt, may_look):
    row = {"why": TEXT, "sql": TEXT, "row_is": {"type": "array", "items": TEXT}}
    row["shows"] = {"type": "array", "items": shape({"words": TEXT, "column": TEXT})}
    ways = [shape({"answer": shape(row)}), *([shape({"look": TEXT})] if may_look else []), shape({"cannot": TEXT})]
    return ask_model("query", prompt, {"anyOf": ways}, "personal", think=os.getenv("QUERY_THINK") == "on")


def look(text, shelf, today):
    try:
        asked = allow(text, shelf.sheet, today)
        shelf.fill(asked.uses)
        if wrong := checks.names(asked, shelf, []):
            return "\n".join(wrong)
        names, rows = shelf.run(asked)
    except (NotAllowed, Failed) as error:
        return str(error)
    return facts(names, rows, closed(asked, shelf.sheet))


def closed(asked, sheet):
    """The columns of a result whose values the ontology lists itself. Only these may be named."""
    out, root = {}, scopes(asked.tree)[-1]
    for s in getattr(root.expression, "selects", []):
        at = origin(s.unalias(), root) if s.unalias().key == "column" else None
        if at:
            out[s.alias_or_name] = sheet.things[at[0]].columns[at[1]].values
    return out


def check(question, text, shelf, out, today):
    """(what is wrong with a query, what is unusual). If nothing is wrong, its result is in "out". What is only unusual is
    said once: the model had its chance, and it may be right."""
    out.notes = []
    try:
        asked = allow(text, shelf.sheet, today)
        shelf.fill(asked.uses)
        wrong = checks.names(asked, shelf, out.notes) + checks.ties(asked, shelf.sheet) + checks.ids_alone(asked, shelf.sheet)
        wrong += checks.turned_round(asked, shelf.sheet)
        if wrong:
            return wrong, []
        names, rows = shelf.run(asked)
        wrong = checks.made_up(question, asked, shelf) + checks.added_twice(asked, shelf) + checks.dropped(out.tested, asked)
    except (NotAllowed, Failed) as error:
        return [str(error)], []
    out.asked, out.names, out.rows = asked, names, rows
    unusual = [*checks.one_row_each(names, rows, out.row_is), *checks.shows_it_all(question, names, out.shows)]
    unusual += checks.called_off(asked, shelf) + checks.called_off_with(asked, shelf)
    unusual += checks.not_begun(asked, shelf) + checks.still_to_come(asked, shelf)
    unusual += checks.looser(asked, shelf.sheet)
    if empty := checks.why_empty(asked, shelf):
        unusual += empty
        out.tested |= checks.said_in(asked, question)
    return wrong, unusual


def company():
    """One line about whose data this is, if the workspace has it."""
    path = config.HOME / "data" / "meaning.json"
    return json.loads(path.read_text()).get("company", "") if path.exists() else ""
