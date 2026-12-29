"""From a question to a request in ontology words. The only place a model is used once onboarding is done.

The model fills in a form with closed lists: which class, which words, and only tests that fit a word. It never sees
a table, a column or a stored value, and it writes no SQL. Code checks the request before anything is read.

Then the model gets a second look: does the request hold the whole question, and mean the same? A form has no place
for "with the blue card" or "on average", and "the bill of October" is not a payment made in October. A first reply can get that
quietly wrong and answer another question than the one that was asked. It gets one more try. After that nobody guesses.
"""

import json
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from semlayer.audit.steps import note, step
from semlayer.context import rules
from semlayer.context.twice import turned
from semlayer.context.wording import names_of, spoken
from semlayer.models.router import TEXT, ask, one_of, shape
from semlayer.onboarding.suggest import class_text
from semlayer.values import norm, parse_date, snake

NONE, NOTHING = "none", "nothing"
NAMES = ("string", "person_name", "masked_ref")
NUMBERS = ("money", "decimal", "int")
DAY = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
NUMBER = {"type": "string", "pattern": r"^\d+(\.\d+)?$"}

PROMPT = """Turn a question into a request, using only the words of this ontology.

{classes}

Today is {today}. The person asking is {who}.

Question: {question}

- why: first every detail the question gives, such as who, which company, what kind and when, each with the word that fits it. Then what the person wants to know.
- about: the class whose records are counted, listed or added up. Pick "nothing" if the ontology has no words for what is asked, and say in "missing" what it lacks.
- filters: one for every detail the question gives, and none that it does not give. All of them must hold. A kind named next to a number is a detail too: "litres of diesel sold" needs a filter for diesel.
    is: a name the way the question writes it, one of the listed values, a number, or yes or no.
    within: a date, or a whole period, between a first and a last day.
    before, after: a date before or after a day.
    above, below: a number without its sign.
- give: list, total or count.
- measure: for a total, the word to add up. Otherwise none.
- show: for a list, the words to show, the ones asked for first. Otherwise empty.
- order_by, order, first: only when the question asks for the next, latest, largest or smallest. first is how many to give, 0 means all. The next one is still to come, so it also needs a filter: its date is after {yesterday}."""

NO_WORD, SECOND, OTHER_SUM, COVERED = "no word fits it", "a second question", "another calculation", "covered after all"
SAME, MISREAD = "yes", "no, of something else"
WANTED, EXTRA = "asked for", "an extra"
UNTOUCHED = "nothing in the request is about it"
# Words that only say that a number is the end of a longer one.
ENDING = "the that which whose with ends ending in last four 4 digits are".split()
LOOK = """{prompt}

You answered:
{reply}

This is what the person will get: {gets}
Look at the question once more.
- left_out: every part of the question that this does not answer, in a few words of the question, with the reason:
    {no_word}: a detail the ontology has no word or no listed value for, so the request ignores it or takes something else for it.
    {second}: something else that is asked as well, and that is not in what the person gets.
    {other_sum}: the question wants an average, a difference, a percentage, a reason, a forecast, or one result per company or month. A list, a sum, a number of records, a yes or no, and the largest, smallest, next or latest are no other calculation.
    {covered}: what the person gets does answer it, or it changes nothing, such as "we" or "at home" when everyone is meant.
  Empty if the whole question is answered.{more}"""
MEANT = """
- meant: for each filter, does the question say this of the same thing? "{misread}" if it says it of another thing: the month an order was placed in is not the day it was shipped."""
ASKED = """
- shown: for each word that is shown, "{asked}" if the question wants to know this one, "{extra}" if it is only good to see next to it."""

TWICE = """Someone asks: {question}

They will get this: {gets}{filters}

For each part of the question below: is it in what they get? A list and what it adds up to are both in it when it says so."""


class Unclear(Exception):
    """The request does not hold together. The message says why."""


def form(domain, cls):
    """What can be asked about one class. A word of another class, or a test that does not fit a word, is not on it."""
    words = {f"{cls}.{w}": kind for w, kind in domain.words(cls).items()}

    def of(*kinds):
        return [w for w, kind in words.items() if kind in kinds]

    fixed = {w: domain.field(*domain.end_of(cls, w.split(".", 1)[1])).get("values") for w in of("enum")}
    fixed |= {w: ["yes", "no"] for w in [*of("bool"), *(f"{cls}.{term}" for term in domain.terms_of(cls))]}
    filters = [
        shape({"word": one_of(w), "test": one_of("is"), "value": one_of(*values)}) for w, values in fixed.items() if values
    ]
    for kinds, tests, value in [
        (NAMES, ["is"], {"value": TEXT}),
        (("date", "period"), ["within"], {"first_day": DAY, "last_day": DAY}),
        (("date",), ["before", "after"], {"value": DAY}),
        (NUMBERS, ["is", "above", "below"], {"value": NUMBER}),
    ]:
        if of(*kinds):
            filters.append(shape({"word": one_of(*of(*kinds)), "test": one_of(*tests), **value}))
    return shape(
        {
            "about": one_of(cls),
            "filters": {"type": "array", "items": {"anyOf": filters}, "maxItems": 6},
            "give": one_of("list", "total", "count"),
            "measure": one_of(*of(*NUMBERS), NONE),
            "show": {"type": "array", "items": one_of(*words), "maxItems": 5},
            "order_by": one_of(*of("date", "period", *NUMBERS), NONE),
            "order": one_of("smallest first", "largest first", NONE),
            "first": {"type": "integer", "minimum": 0, "maximum": 50},
        }
    )


@step("pick words")
def request(question, domain, today, actor, turn=0):
    """Asks the model and checks the reply. If something is wrong with it, the model gets one more try. Every turn is a
    reading of its own, with the classes in another order, see twice.py."""
    nothing = shape({"about": one_of(NOTHING), "missing": TEXT})
    forms = [form(domain, cls) for cls in turned(domain.classes, turn)]
    schema = shape({"why": TEXT, "request": {"anyOf": [*forms, nothing]}})
    member = f'{actor["name"]}. "I", "me" and "my" mean {actor["name"]}'
    who = "an admin, who asks for everyone" if actor["role"] == "admin" else member
    days = {"today": f"{today:%A} {today}", "yesterday": today - timedelta(days=1)}
    classes = "\n\n".join(turned(class_text(domain).split("\n\n"), turn))
    prompt = PROMPT.format(classes=classes, who=who, question=question, **days)
    written = f" {norm(question)} {norm(actor['name'])} "
    for last_chance in (False, True):
        reply = ask("question", prompt, schema, "personal", think=False)
        out, problem = understood(question, prompt, reply, domain, written)
        if not problem or last_chance:
            note(request=plain(out))
            return out  # with a problem left it says so, and nobody guesses
        note(tried_again_because=problem)
        hints = " ".join([elsewhere(domain), *ends(question, domain)])
        prompt += f"\n\nYou answered:\n{reply}\nThat does not work: {problem}. {hints} Give the full answer again."


def understood(question, prompt, reply, domain, written):
    """(the checked request, what is wrong with it). Another try may put it right."""
    try:
        out = check(reply, domain, written)
    except Unclear as error:
        lost = "I could not put this question in words that the data has"
        return {"why": reply["why"], "about": None, "cannot": lost}, str(error)
    if "cannot" in out:
        return out, ""
    if lost := untouched(question, domain, out):
        return out | {"left_out": [(word, UNTOUCHED) for word in lost]}, f"nothing in it is about '{', '.join(lost)}'"
    out |= second_look(question, prompt, reply, out, domain)
    says = {NO_WORD: "it leaves out '{}'", MISREAD: "the question does not say '{}', or says it of something else"}
    return out, ", and ".join(says[why].format(part) for part, why in out["left_out"] if why in says)


def untouched(question, domain, r):
    """What the question says about a thing that the request has nothing from. "Who paid" is not the holder of the account.

    No link leads from a bill to its payments. Only a rule of the ontology does, and the model tends to miss that. So a
    list gets the payments next to each bill. In any other case nobody knows what is meant."""
    known, lost = reached(domain, r), []
    sums = {added_up(domain, name): name for name, m in domain.metrics.items() if m["of"] == r["about"]}
    said = set(norm(question).split()) - {word for cls in known for word in acts(domain, cls)}
    for cls in domain.classes:
        if cls in known:
            continue
        about = said & acts(domain, cls)
        if cls in sums:  # "pay" and "payments" are about a Payment too
            about |= {word for word in said if len(word) > 2 and norm(cls).startswith(word.removesuffix("s"))}
        if about and cls in sums and r["give"] == "list":
            r["show"].append(sums[cls])
        else:
            lost += sorted(about)
    return lost


def acts(domain, cls):
    """What is done to a thing. The names of its dates say it: an Order with a placed_on is something that is placed."""
    dates = [norm(word).split() for word, kind in domain.words(cls, 0).items() if kind == "date"]
    return {word for words in dates for word in words} - {"on", "at", "date", "day"}


def reached(domain, r):
    """The classes a request has something from."""
    cls, terms = r["about"], domain.terms_of(r["about"])
    used = [w for w in (*r["show"], r["measure"], r["order_by"], *(f[0] for f in r["filters"])) if w]
    words = [w for w in used if w not in terms] + [test["path"] for w in used if w in terms for test in terms[w]["tests"]]
    return {cls, *(domain.end_of(cls, w)[0] for w in words), *(added_up(domain, w) for w in words if w in domain.metrics)}


def added_up(domain, metric):
    """The class whose records a metric adds up."""
    return domain.relations[rules.relation_of(domain.metrics[metric]["value"])]["from"]


def ends(question, domain):
    """For another try. No word seems to fit "ending 1234", so the model gives up or takes it for a year."""
    kept = [f"{cls}.{w}" for cls in domain.classes for w, kind in domain.words(cls).items() if kind == "masked_ref"]
    for number in re.findall(r"\d{4,}\b", question):
        if kept and not number.startswith("20"):
            only = f"Only the last four digits of {' or '.join(kept)} are kept, so if the question means one that ends in"
            yield f"{only} {number[-4:]}, the test is: is {number[-4:]}. The number of anything else, such as a card, has no word."


def elsewhere(domain):
    """Where a detail may have a word after all. No link ties two classes that only a rule brings together, so say it here."""
    out = ["If the class has no word for a detail, ask about a class that has one."]
    for name, metric in domain.metrics.items():
        relation = domain.relations[rules.relation_of(metric["value"])]
        start, end = relation["from"], relation["to"]
        out.append(
            f"What is asked about the {start} of one {end} is answered by a list about {end} with {end}.{name} in show: "
            f"next to each {end} it gives every {start} that belongs to it, with its {', '.join(names_of(domain, start))}."
        )
    return " ".join([*out, f'If no class has a word for it, pick "{NOTHING}".'])


@step("second look")
def second_look(question, prompt, reply, r, domain):
    """Does the request hold the whole question, and mean the same? {"left_out": [(part, reason)], "asked": words}."""
    more, will_get = "", gets(domain, r)
    part = shape({"part": TEXT, "reason": one_of(NO_WORD, SECOND, OTHER_SUM, COVERED)})
    form = {"left_out": {"type": "array", "items": part, "maxItems": 5}}
    said = {f"{n}. {in_ontology(domain, r['about'], f)}": f for n, f in enumerate(r["filters"], 1)}
    if said:
        form |= {"meant": shape({s: one_of(SAME, MISREAD) for s in said})}
        more += MEANT.format(misread=MISREAD)
    if len(r["show"]) > 1:
        form |= {"shown": shape({w: one_of(WANTED, EXTRA) for w in r["show"]})}
        more += ASKED.format(asked=WANTED, extra=EXTRA)
    names = {"no_word": NO_WORD, "second": SECOND, "other_sum": OTHER_SUM, "covered": COVERED}
    look = LOOK.format(prompt=prompt, reply=json.dumps(reply, ensure_ascii=False), gets=will_get, more=more, **names)
    found = ask("look", look, shape(form), "personal", think=False)

    sure = [f for s, f in said.items() if found["meant"][s] == SAME]
    left_out = [(p["part"].strip(), p["reason"]) for p in found["left_out"] if p["reason"] != COVERED]
    left_out = [(part, why) for part, why in left_out if not any(holds(domain, r["about"], f, part) for f in sure)]
    left_out = really_second(question, will_get, said, left_out)
    for s, f in said.items():
        if found["meant"][s] == MISREAD:
            left_out.append(("".join(spoken(domain, r | {"filters": [f]})).removeprefix(" for "), MISREAD))
    asked = [w for w, kind in found["shown"].items() if kind == WANTED] if "shown" in found else r["show"]
    note(left_out=left_out)
    return {"left_out": left_out, "asked": asked}


def holds(domain, cls, f, part):
    """Is this part of the question all in one filter? Of an account number only the last digits are kept, so
    "account ending 1234" is no more than 1234. The model does not always see that."""
    word, _, value = f
    if domain.type_of(cls, word) != "masked_ref":
        return norm(part) == norm(value)
    end, field = domain.end_of(cls, word)
    extra = {*ENDING, *norm(f"{snake(end)} {field}").split()}
    left = [w for w in norm(part).split() if w not in extra]
    return len(left) == 1 and left[0].endswith(value)


def really_second(question, will_get, said, left_out):
    """Drops a second question that the answer covers: "which payments, and what do they add up to" is one list and its sum."""
    parts = list(dict.fromkeys(part for part, why in left_out if why == SECOND))
    if not parts:
        return left_out
    filters = "".join(f"\n  only where {s.split('. ', 1)[1]}" for s in said)
    prompt = TWICE.format(question=question, gets=will_get, filters=filters)
    given = ask("twice", prompt, shape({part: one_of("yes", "no") for part in parts}), "personal", think=False)
    return [(part, why) for part, why in left_out if why != SECOND or given[part] == "no"]


def in_ontology(domain, cls, f):
    """One filter, for the model: Order.placed_on within 2026-01-01 to 2026-01-31."""
    word, test, value = f
    if domain.type_of(cls, word) == "masked_ref":
        test = "ends in"  # that is what it does, and "is" makes the model look for the whole number
    return f"{cls}.{word} {test} {' to '.join(map(str, value)) if isinstance(value, list) else value}"


def gets(domain, r):
    """What the answer to a request will show, in words. Written by code, so the second look does not have to guess."""
    cls, some = r["about"], f"the {r['about']} records that pass every filter"
    numbers = f"a list of {some}, each with its {', '.join(r['show']) or r['measure'] or 'name'}"
    out = f"{numbers}, and {'how many there are' if r['give'] == 'count' else 'the sum of each number'}."
    if r["order_by"] and r["first"]:
        out = f"of {some}, the {r['first']} with the {r['order'].split()[0]} {r['order_by']}, with its {', '.join(r['show']) or r['measure']}."
    for name in {r["measure"], *r["show"]} & set(domain.metrics):
        start = added_up(domain, name)
        out += f" Next to each {cls} every {start} that belongs to it, with its {', '.join(names_of(domain, start))}. So that shows who, when and how much."
    return out


def check(reply, domain, written):
    """Code decides whether the request makes sense. It does not trust that the model kept to the form."""
    r = reply["request"]
    cls = r["about"]
    if cls == NOTHING:
        says = r["missing"].strip()
        lacks = f"The model found no words for this in the ontology{f'. It says: {says}' if says else ''}"
        return {"why": reply["why"], "about": None, "cannot": lacks}
    if cls not in domain.classes:
        raise Unclear(f"there is no class {cls}")
    out = {"why": reply["why"], "about": cls, "give": r["give"], "filters": []}
    ordered = r["order_by"] != NONE and r["order"] != NONE
    used = [*r["show"], *(f["word"] for f in r["filters"]), *(w for w in (r["measure"], r["order_by"]) if w != NONE)]
    wrong = [w for w in used if not w.startswith(f"{cls}.") or not known(domain, cls, bare(w))]
    if wrong:
        raise Unclear(f"{', '.join(wrong)} is not a word of {cls}")
    if r["give"] == "total" and r["measure"] == NONE:
        raise Unclear("a total needs a measure")
    out["filters"] = [(bare(f["word"]), *value(domain, cls, f, written)) for f in r["filters"]]
    return out | {
        "measure": bare(r["measure"]) if r["give"] == "total" else None,
        "show": list(dict.fromkeys(bare(w) for w in r["show"])) if r["give"] == "list" else [],
        "order_by": bare(r["order_by"]) if ordered else None,
        "order": r["order"] if ordered else None,
        "first": r["first"] if ordered else 0,
    }


def bare(word):
    """Class.link.word without its class."""
    return word.split(".", 1)[1]


def known(domain, cls, word):
    return word in domain.terms_of(cls) or word in domain.words(cls)


def value(domain, cls, f, written):
    """The test and its value in the right type. A name or a number has to be in the question, the model may not make one up."""
    word, test = bare(f["word"]), f["test"]
    kind = "term" if word in domain.terms_of(cls) else domain.type_of(cls, word)
    fits = {
        "is": (*NAMES, *NUMBERS, "enum", "bool", "term"),
        "within": ("date", "period"),
        "before": ("date",),
        "after": ("date",),
        "above": NUMBERS,
        "below": NUMBERS,
    }
    if kind not in fits.get(test, ()):
        raise Unclear(f"{word} is a {kind}, '{test}' does not fit it")
    try:
        if test == "within":
            first, last = parse_date(f["first_day"]), parse_date(f["last_day"])
            if first > last:
                raise Unclear(f"{word}: the first day is after the last")
            return test, [first, last]
        if test in ("before", "after"):
            return test, parse_date(f["value"])
        if kind in NUMBERS:
            return test, Decimal(f["value"])
    except (ValueError, InvalidOperation) as error:
        raise Unclear(f"{word}: {error}") from None
    said = f["value"].strip()
    allowed = ["yes", "no"] if kind in ("term", "bool") else domain.field(*domain.end_of(cls, word)).get("values")
    if not said or (allowed and norm(said) not in map(norm, allowed)):
        raise Unclear(f"{word} cannot be '{said}'" + (f", it is one of {', '.join(allowed)}" if allowed else ""))
    typed = f" {norm(said)} " in written
    if kind == "masked_ref" and len(digits := re.sub(r"\D", "", said)) >= 4:
        said = digits[-4:]  # no more is kept, so "ending in 1234" is 1234
        typed = typed or f"{said} " in written
    if kind in NAMES and not typed:
        raise Unclear(f"the question does not write '{said}', so it is no {word}")
    return test, said


def plain(request):
    """The request as JSON can hold it."""

    def one(v):
        if isinstance(v, list | tuple):
            return [one(x) for x in v]
        return v if v is None or isinstance(v, str | int | bool) else str(v)

    return {k: one(v) for k, v in request.items()}
