"""What a question takes for granted and no table says.

"How many orders came in" is about those that were placed, also if the goods are still to come, but not about a draft or one
that was cancelled. If it was cancelled, its lines count for nothing either, and the hours that somebody worked for it still
do. "How many members do we have" is about those whose membership runs today. "What did we take in" is not payments and
refunds added up. "What do they still owe us" is not what the orders come to, if a part of it was paid. And a line without a
discount is sold at the full price, it is not unknown.

That is the same for every question, so it belongs into the ontology and is not guessed anew each time. The model suggests it
from the descriptions, code checks on the rows what can be checked there, a person signs it. One reading is not enough: the
same prompt with everything in another order gives another reply for one value in ten. So there are three, and two of them
have to say the same.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from psycopg import sql

from semlayer.context.twice import turned
from semlayer.models.router import TEXT, ask, one_of, shape
from semlayer.onboarding.suggest import NONE

AMOUNTS = ("money", "decimal", "int")
LAST, GONE = "the last day on which it still holds", "the first day on which it no longer holds"
NOT_YET, OFF = NOTHING_CAME_OF_IT = "not yet", "called off"
STATES = {
    "yes": "it is in. Also if it ended early, went badly or got lost",
    NOT_YET: "it is not in so far, but it may be later: a draft, a plan, or it is only booked, announced or accepted for later",
    OFF: "it is out for good: it was cancelled, withdrawn, refused or declared void, so it counts as if it had never been",
    "something else": "the value does not say that. It is a kind, a place, a level or the like",
}

HAPPENED = """These are things that one business keeps, with the words that have fixed values.

{classes}

Some words say how things stand, such as an order that is open, delivered or cancelled. For each thing:
- is_there_from: from what moment on there is one, in a few words. What somebody places or sends, such as an order, a bill, an offer or a request, is there once that is done. What takes time, such as a visit, a trip, a course or a rental, is there once it begins, and booking it is not enough.
- every value of every word: say somebody counts how many of these there have been so far. Is one with this value in the count? What follows later, such as goods, money or an answer, does not matter.
{choices}"""

FALLS, STANDS = "it falls with it", "it stands on its own"
PART = """These are things that one business keeps.

{classes}

Some of them hang on another one, and that one can be called off. Say it was, so it never took place. What about the thing that hangs on it?
    {falls}: it was only a part of the other one, or what was ordered or planned with it, such as a line of an order, a seat of a booking or a treatment at a visit. Without the other one there is nothing left of it
    {stands}: it is something of its own that was done, spent, paid, sent or worked, such as a payment, a bill, a complaint or the hours somebody has worked. It still counts
{pairs}"""

ZERO, GAP = "0", "nothing, it is left out"
EMPTY = """These are amounts and numbers that one business keeps. Each of them can be empty, and it is known what that means.

{words}

Somebody works out a sum with such a number, and in one record it is empty. What does he put in?
    {zero}: there is none of it, such as no discount, no fee, or nothing delivered. The sum is right with 0
    {gap}: nobody knows it, it is not set yet, there is no limit, or it does not apply. With 0 the sum would be wrong"""

ADDS, TAKES_OFF, NO_WAY = "adds to it", "is taken off", "does not say"
WHICH_WAY = """These are things that one business keeps, with their amounts and the words that have fixed values.

{classes}

Some words say which way an amount goes, such as money that came in or was paid back, goods that arrived or left, a bill or a credit note. Adding up both ways alike gives a wrong sum. For every value of every word:
    {adds}: an amount with it goes the usual way
    {takes_off}: an amount with it goes the other way, so it is taken off from the others
    {no_way}: the word does not say which way an amount goes. It is a kind, a place, a level or the like, or it says how things stand"""

NOTHING_PAID = "nothing"
PAYS = """These are things that one business keeps, with their amounts.

{classes}

Some amounts pay for something. Once the payment for an order has come in, so much less of that order is still to be paid. A credit note, a voucher or a repayment does the same. Most amounts pay for nothing: they are a price, a cost, a fee or a bill of their own.

For each of these pairs, what gets paid off with the amount?
{pairs}
"{nothing}" if nobody pays it off with that. A limit, a budget or a goal is nothing that somebody owes."""

GOES_ON, ONE_MOMENT = "it goes on", "it is done in one moment"
TIMES = """These are things that one business keeps, with the dates of each.

{classes}

Some of them go on for a while, and two of the dates say from when to when: a contract, a membership, a loan, a repair, a machine that is in use, somebody who works there. Others are done in one moment, such as an order, a bill, a payment, an offer or a request. If those have a second date, it only says when something followed, such as the delivery, the money or an answer. They do not go on until then, somebody only waits.

For each thing:
- why: one short sentence that says what goes on from one day to the other, or what somebody waits for.
- goes_on: "{goes_on}" or "{one_moment}".
- begins: the word for the beginning, or none.
- ends: the word for the day it really ends, or none. A plan or a deadline is not the end.
- that_day_is: what the day in "ends" is, going by its description: {last}, or {gone}."""


def add_to(body, connector, tables):
    """Writes all of it into the body of an ontology."""
    states, fields = most_say(did_not_happen, body), lambda cls, word: body["classes"][cls]["fields"][word]
    for (cls, word, value), how in states.items():
        fields(cls, word).setdefault("did_not_happen", {})[value] = how
    for (cls, link), says in (dict.fromkeys(hangs_on(body, states), False) | most_say(part_of, body, states)).items():
        body["classes"][cls]["refs"][link]["part_of"] = says
    for (cls, word), says in most_say(empty, body).items():
        fields(cls, word)["empty_is_zero"] = says
    for cls, word, value in most_say(taken_off, body):
        fields(cls, word).setdefault("taken_off", []).append(value)
    for cls, (begins, ends, last_day_counts) in most_say(times, body).items():
        runs = {"from": begins, "until": ends, "last_day_counts": last_day_counts}
        if not ends_too_early(connector, tables, cls, runs):
            body["classes"][cls]["runs"] = runs
    pairs = can_pay(body, lambda *pair: pays_too_much(connector, tables, *pair))
    for (cls, word, link), what in most_say(pays_off, body, pairs).items():
        fields(cls, word).setdefault("pays_off", {"link": link, "what": what})


def most_say(read, *about):
    """What at least two of three readings say. Every one gets the things in another order. {what it is about: what it says}"""
    with ThreadPoolExecutor(3) as pool:
        found = [t.result() for t in [pool.submit(copy_context().run, read, *about, turn) for turn in range(3)]]
    votes = {at: Counter(some.get(at) for some in found).most_common(1)[0] for some in found for at in some}
    return {at: says for at, (says, n) in votes.items() if n > 1 and says is not None}


def leads_to(body, cls):
    """{link: the class it leads to}."""
    ends = {(r["from"], r["name"]): r["to"] for r in body["relations"]}
    return {link: ends[cls, ref["relation"]] for link, ref in body["classes"][cls]["refs"].items()}


def did_not_happen(body, turn=0):
    """{(class, word, value): "called off" or "not yet"} for the values that say that there is no such thing, or not yet."""
    words, form = dict(turned(listed(body).items(), turn)), {}
    if not words:
        return {}
    for (cls, w), values in words.items():
        form.setdefault(cls, {"is_there_from": TEXT})[w] = shape(dict.fromkeys(values, one_of(*STATES)))
    choices = "\n".join(f"    {name}: {says}" for name, says in STATES.items())
    prompt = HAPPENED.format(classes=told(body, words, turn), choices=choices)
    reply = ask("states", prompt, shape({cls: shape(own) for cls, own in form.items()}), think=False)
    says = {at: reply[at[0]][at[1]] for at in words}  # a word that says it of every value tells nothing apart
    return {(*at, v): s[v] for at, s in says.items() if "yes" in s.values() for v in s if s[v] in NOTHING_CAME_OF_IT}


def hangs_on(body, states):
    """{(class, link): can it be a part of that}, for every link to something that can be called off. The third line of an order
    is a part of the order. If it also names a trip, that is only what it was for."""
    can_be, out = {cls for cls, *_ in states}, {}
    for cls, about in body["classes"].items():
        links = leads_to(body, cls)
        inside = {*links} & {*about["identity"]["key"]} or {*links}
        out |= {(cls, link): link in inside for link, to in links.items() if to in can_be - {cls}}
    return out


def part_of(body, states, turn=0):
    """{(class, link): does it fall with the thing at the end of the link}."""
    asked = [(at, leads_to(body, at[0])[at[1]]) for at, can_be in hangs_on(body, states).items() if can_be]
    if not asked:
        return {}
    asked, why = dict(turned(asked, turn)), {}
    for (cls, _, value), how in states.items():
        why.setdefault(cls, []).insert(0 if how == OFF else 9, value)
    near = {cls for (cls, _), to in asked.items() for cls in (cls, to)}
    shown = "\n".join(f"{cls}: {c['description']}" for cls, c in turned(body["classes"].items(), turn) if cls in near)
    pairs = "\n".join(f'- {cls}.{link}: the {to} is "{why[to][0]}"' for (cls, link), to in asked.items())
    form = {f"{cls}.{link}": shape({"why": TEXT, "then": one_of(FALLS, STANDS)}) for cls, link in asked}
    reply = ask("falls", PART.format(classes=shown, pairs=pairs, falls=FALLS, stands=STANDS), shape(form), think=False)
    return {(cls, link): reply[f"{cls}.{link}"]["then"] == FALLS for cls, link in asked}


def empty(body, turn=0):
    """{(class, amount): is an empty one the same as 0}."""
    fields = [(cls, w, f) for cls, c in body["classes"].items() for w, f in c["fields"].items()]
    words = turned([(cls, w, f) for cls, w, f in fields if f["type"] in AMOUNTS and f.get("empty")], turn)
    if not words:
        return {}
    of = lambda cls, w, f: f"- {cls}.{w}, of {body['classes'][cls]['description']}: {f['description']} Empty means: {f['empty']}."  # noqa: E731
    form = {f"{cls}.{w}": shape({"why": TEXT, "puts_in": one_of(ZERO, GAP)}) for cls, w, _ in words}
    prompt = EMPTY.format(words="\n".join(of(*word) for word in words), zero=ZERO, gap=GAP)
    reply = ask("empty", prompt, shape(form), think=False)
    return {(cls, w): reply[f"{cls}.{w}"]["puts_in"] == ZERO for cls, w, _ in words}


def can_pay(body, too_little=lambda *_: False):
    """[(class, amount, link, {what it can pay: how the model reads that})]. That is an amount of the thing at the end of the
    link, or the class of its lines if the amounts stand there. too_little says that something costs less than what was paid."""
    classes, out = body["classes"], []
    amounts = {cls: [w for w, f in c["fields"].items() if f["type"] == "money"] for cls, c in classes.items()}
    to = {cls: leads_to(body, cls) for cls in classes}
    lines = {cls: {to[cls][w] for w in c["identity"]["key"] if w in to[cls]} for cls, c in classes.items()}
    for cls, link, end in [(cls, link, end) for cls, links in to.items() for link, end in links.items()]:
        if end == cls or end in lines[cls]:
            continue  # the line of an order is a part of it, and pays nothing off
        below = {c: f"the {end}, that is all {c} of it" for c in classes if end in lines[c] and amounts[c] and c != cls}
        for w in amounts[cls]:
            own = [f"{end}.{amount}" for amount in amounts[end]]
            out.append((cls, w, link, below | {what: what for what in own if not too_little(cls, w, link, what)}))
    return [pair for pair in out if pair[-1]]


def pays_off(body, pairs, turn=0):
    """{(class, amount, link): what is paid with it}."""
    if not pairs:
        return {}
    ends = {(cls, link): leads_to(body, cls)[link] for cls, _, link, _ in pairs}
    near = {c for cls, _, link, some in pairs for c in (cls, ends[cls, link], *(what.split(".")[0] for what in some))}
    amounts = [(c, w) for c in near for w, f in body["classes"][c]["fields"].items() if f["type"] == "money"]
    shown = told(body, amounts, turn)
    for cls in [c for c in body["classes"] if c in near - {c for c, _ in amounts}]:
        shown += f"\n{cls}: {body['classes'][cls]['description']}. It has no amount of its own."
    form, asked = {}, []
    for cls, w, link, some in turned(pairs, turn):
        says = body["classes"][cls]["refs"][link].get("description", "").rstrip(".")
        form[f"{cls}.{w} and {link}"] = shape({"why": TEXT, "pays_off": one_of(*some.values(), NOTHING_PAID)})
        asked.append(f"- {cls}.{w} and {link}: every {cls} belongs to one {ends[cls, link]}{f' ({says})' if says else ''}")
    prompt = PAYS.format(classes=shown, pairs="\n".join(asked), nothing=NOTHING_PAID)
    reply = ask("pays", prompt, shape(form), think=False)
    found = [(pair, reply[f"{pair[0]}.{pair[1]} and {pair[2]}"]["pays_off"]) for pair in pairs]
    return {(cls, w, link): what for (cls, w, link, some), says in found for what in some if some[what] == says}


def taken_off(body, turn=0):
    """{(class, word, value): True} for the values with which an amount goes the other way, such as a refund."""
    amounts = [(cls, w) for cls, c in body["classes"].items() for w, f in c["fields"].items() if f["type"] in AMOUNTS]
    words = {at: v for at, v in turned(listed(body).items(), turn) if at[0] in {cls for cls, _ in amounts}}
    if not words:
        return {}
    form = {}
    for (cls, w), values in words.items():
        form.setdefault(cls, {})[w] = shape(dict.fromkeys(values, one_of(ADDS, TAKES_OFF, NO_WAY)))
    shown = told(body, [*(at for at in amounts if at[0] in form), *words], turn)
    prompt = WHICH_WAY.format(classes=shown, adds=ADDS, takes_off=TAKES_OFF, no_way=NO_WAY)
    reply = ask("directions", prompt, shape({cls: shape(own) for cls, own in form.items()}), think=False)
    says = {(cls, w): reply[cls][w] for cls, w in words}  # only a word that knows both ways tells them apart
    both = {at: s for at, s in says.items() if {ADDS, TAKES_OFF} <= {*s.values()}}
    return {(*at, v): True for at, s in both.items() for v, way in s.items() if way == TAKES_OFF}


def listed(body):
    """{(class, word): its values} for every word with a closed list of them."""
    fields = ((cls, w, f.get("values", [])) for cls, c in body["classes"].items() for w, f in c["fields"].items())
    return {(cls, w): values for cls, w, values in fields if len(values) > 1}


def times(body, turn=0):
    """{class: (begins, ends, does the last day count)} for things that go on for a time."""
    dates = {cls: [w for w, f in c["fields"].items() if f["type"] == "date"] for cls, c in body["classes"].items()}
    dates = dict(turned([(cls, words) for cls, words in dates.items() if len(words) > 1], turn))
    if not dates:
        return {}
    first = {"why": TEXT, "goes_on": one_of(GOES_ON, ONE_MOMENT)}
    ends = lambda words: {"begins": one_of(*words, NONE), "ends": one_of(*words, NONE)}  # noqa: E731
    form = {cls: shape(first | ends(words) | {"that_day_is": one_of(LAST, GONE)}) for cls, words in dates.items()}
    shown = told(body, [(cls, w) for cls, words in dates.items() for w in words], turn)
    prompt = TIMES.format(classes=shown, last=LAST, gone=GONE, goes_on=GOES_ON, one_moment=ONE_MOMENT)
    reply = ask("times", prompt, shape(form), think=False)
    return {
        cls: (r["begins"], r["ends"], r["that_day_is"] == LAST)
        for cls, r in reply.items()
        if r["goes_on"] == GOES_ON and NONE not in (r["begins"], r["ends"]) and r["begins"] != r["ends"]
    }


def told(body, words, turn=0):
    out = []
    for cls, about in turned(body["classes"].items(), turn):
        if own := [w for c, w in words if c == cls]:
            out.append(f"{cls}: {about['description']}")
        for w in own:
            f = about["fields"][w]
            values = f" One of: {', '.join(f['values'])}." if f.get("values") else ""
            empty = f" Empty means: {f['empty']}." if f.get("empty") else ""
            out.append(f"  {w}: {f['description']}{values}{empty}")
    return "\n".join(out)


def pays_too_much(connector, tables, cls, word, link, what):
    """If most things are paid with more than this amount, the payments are for something else: a deposit is not the price."""
    of = {t["class"]: t for t in tables.values()}
    paid, bill = of[cls], of[what.split(".")[0]]
    on, key = next(iter(paid["links"][link]["on"].items()))
    names = {"paid": paid["from"], "bill": bill["from"], "on": on, "key": key}
    names |= {"part": paid["columns"][word][0], "whole": bill["columns"][what.split(".")[1]][0]}
    query = """select count(*) filter (where paid > whole) more, count(*) n from (select b.{whole} whole, sum(p.{part}) paid
        from {bill} b join {paid} p on p.{on} = b.{key} group by b.{key}, b.{whole}) each_one"""
    found = connector.run(sql.SQL(query).format(**{k: sql.Identifier(v) for k, v in names.items()}))[0]
    return 2 * found["more"] > found["n"]


def ends_too_early(connector, tables, cls, runs):
    """How many rows end before they begin. With a single one the two dates are not what the model took them for."""
    of = next(t for t in tables.values() if t["class"] == cls)
    begins, ends = (sql.Identifier(of["columns"][runs[k]][0]) for k in ("from", "until"))
    query = sql.SQL("select count(*) n from {} where {} < {}").format(sql.Identifier(of["from"]), ends, begins)
    return connector.run(query)[0]["n"]
