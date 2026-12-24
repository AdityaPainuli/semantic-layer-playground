"""From a question to a request in ontology words. The only place a model is used once onboarding is done.

The model fills in a form with closed lists: which class, which words, and only tests that fit a word. It never sees
a table, a column or a stored value, and it writes no SQL. Code checks the request before anything is read.
"""

from datetime import timedelta
from decimal import Decimal, InvalidOperation

from semlayer.models.router import TEXT, ask, one_of, shape
from semlayer.onboarding.suggest import class_text
from semlayer.values import norm, parse_date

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


def request(question, domain, today, actor):
    """Asks the model, checks the reply, and gives it one chance to put a mistake right."""
    nothing = shape({"about": one_of(NOTHING), "missing": TEXT})
    schema = shape({"why": TEXT, "request": {"anyOf": [*(form(domain, cls) for cls in domain.classes), nothing]}})
    member = f'{actor["name"]}. "I", "me" and "my" mean {actor["name"]}'
    who = "an admin, who asks for everyone" if actor["role"] == "admin" else member
    days = {"today": f"{today:%A} {today}", "yesterday": today - timedelta(days=1)}
    prompt = PROMPT.format(classes=class_text(domain), who=who, question=question, **days)
    written = f" {norm(question)} {norm(actor['name'])} "
    reply = ask("question", prompt, schema, "personal", think=False)
    try:
        return check(reply, domain, written)
    except Unclear as error:
        again = f"{prompt}\n\nYou answered:\n{reply}\nThat does not work: {error}. Give the full answer again."
        return check(ask("question", again, schema, "personal", think=False), domain, written)


def check(reply, domain, written):
    """Code decides whether the request makes sense. It does not trust that the model kept to the form."""
    r = reply["request"]
    cls = r["about"]
    if cls == NOTHING:
        return {"why": reply["why"], "about": None, "cannot": r["missing"].strip() or "The ontology has no words for this"}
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
        "show": [bare(w) for w in r["show"]] if r["give"] == "list" else [],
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
    if kind in NAMES and f" {norm(said)} " not in written:
        raise Unclear(
            f"the question does not write '{said}', so it is no {word}. If {cls} has no word for a detail, ask about a class that has one"
        )
    return test, said


def plain(request):
    """The request as JSON can hold it."""

    def one(v):
        if isinstance(v, list | tuple):
            return [one(x) for x in v]
        return v if v is None or isinstance(v, str | int | bool) else str(v)

    return {k: one(v) for k, v in request.items()}
