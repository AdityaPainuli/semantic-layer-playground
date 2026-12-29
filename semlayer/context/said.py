"""What a question writes out: its names, its numbers, and the words of the ontology in it. Nothing here asks a model."""

import re
from datetime import date
from decimal import Decimal

from semlayer.context import calendar, formula
from semlayer.context.ask import Unclear
from semlayer.context.table import looked_at, used_by
from semlayer.context.wording import plural
from semlayer.values import norm

# What a year or a week is made of. Percentages take 100, and "more than once" is 2 or more. Any other number has to be in
# the question.
OF_TIME = {Decimal(n) for n in (7, 12, 52, 365)}
CONSTANTS = OF_TIME | {Decimal(n) for n in (0, 1, 2, 100)}
SPELLED = dict(zip("two three four five six seven eight nine ten eleven twelve".split(), range(2, 13), strict=True))
SPELLED |= {"twice": 2, "double": 2, "half": Decimal("0.5"), "dozen": 12, "fifteen": 15, "twenty": 20, "thirty": 30}
SPELLED |= {"forty": 40, "fifty": 50, "sixty": 60, "ninety": 90, "hundred": 100, "thousand": 1000, "million": 1000000}
UP_TO_NOW = {"so far", "until now", "up to now", "till now", "to date", "until today", "up to today", "ever", "ever yet"}
JOINS = {"and", "but", "also", "then", "later", "again"}  # what stands between two things that a question asks for
TIMES = """yesterday tomorrow week weekend month quarter year january february march april may june july august september
october november december monday tuesday wednesday thursday friday saturday sunday"""


def stem(word):
    """ "stations" and "station" are the same."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ses", "xes", "zes", "ches", "shes")):
        return word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def stems(text):
    return [stem(w) for w in norm(text).split()]


def is_number(word):
    """7 for "7" and for "seven", None for any other word."""
    return Decimal(word) if word.isdigit() else Decimal(SPELLED[word]) if word in SPELLED else None


class Said:
    def __init__(self, question, domain, actor):
        self.domain, self.words, self.stems = domain, norm(question).split(), stems(question)
        self.written, self.doubted = f" {norm(question)} {norm(actor['name'])} ", set()
        capitals = re.findall(r"(?<=[^.?!:] )[A-Z][\w'-]+", question) if question != question.upper() else []
        self.names = {norm(w) for w in capitals} - {*TIMES.split()}
        digits = re.findall(r"\d[\d,]*(?:\.\d+)?", question)
        self.numbers = {Decimal(d.replace(",", "")) for d in digits}
        spelled = [Decimal(SPELLED[w]) for w in self.words if w in SPELLED]
        self.numbers |= {*spelled}
        self.numbers |= {100 * n for n in spelled if n < 1}  # half is 50 of a hundred
        self.percent = bool(re.search(r"\d\s*(?:%|per ?cent)", question))
        self.commas = {len(norm(question[: m.start()]).split()) for m in re.finditer(r",\s", question)}
        big = [n for n in spelled if n >= 100]
        self.numbers |= {a * b for a in self.numbers for b in big}
        self.numbers |= (
            {n / 100 for n in self.numbers} | {1 - n / 100 for n in self.numbers} | {1 + n / 100 for n in self.numbers}
        )

    # ---------- is it in the question? ----------

    def number(self, n):
        if n not in self.numbers and n not in CONSTANTS:
            raise Unclear(f"the question does not say {n}")

    def quotes(self, text):
        """Does all of this stand in the question? A condition that no word of it asks for is one the model made up. If it
        says so twice, most of it is enough: "took in" is close to "take in"."""
        words = stems(text.replace("...", " "))
        if words and all(w in self.stems for w in words) or text in self.doubted and self.mostly(text):
            return True
        self.doubted.add(text)
        return False

    def names_in(self, text):
        """The words in a quote that are written like a name, with a capital letter in the middle of a sentence."""
        return [w for w in re.findall(r"[\w'-]+", text) if norm(w) in self.names and w[:1].isupper()]

    def number_in(self, text):
        """The phone number or the number of a thing that a quote has in it: three digits or more, and not a year."""
        found = re.search(r"\d[\d -]*\d{2}", text)
        return found[0] if found and not re.fullmatch(r"(19|20)\d\d", found[0]) else ""

    def other_days(self, text, first, last, today):
        """The days that these words of the question really name, if they are others. The words next to them can change them,
        as in "since June"."""
        if norm(text) in UP_TO_NOW and not {stem(w) for w in self.words} & {*stems(TIMES)}:
            return "everything", today
        return calendar.other_days(self.around(text), first, last, today)

    def goes_on(self, text, first, last, today):
        """The last day of what these words name, if it is still to come. "So far this year" ends today."""
        so_far = any(f" {words} " in self.written for words in UP_TO_NOW - {"ever", "ever yet"})
        return None if so_far else calendar.goes_on(self.around(text), first, last, today)

    def around(self, text):
        """These words of the question, with the one before and the one after them."""
        words = norm(text.replace("...", " ")).split()
        at = next((n for n in range(len(self.words)) if self.words[n : n + len(words)] == words), None)
        return " ".join(words if at is None else self.words[max(at - 1, 0) : at + len(words) + 1])

    def mostly(self, text):
        """The same for a part of the question that is named freely. What stands in brackets is an explanation."""
        words = stems(re.sub(r"\(.*?\)", " ", text))
        return 2 * sum(w in self.stems for w in words) >= len(words)

    def holds(self, text):
        """Does the question write these words out, next to each other and in this order?"""
        words = stems(text)
        return bool(words) and any(self.stems[n : n + len(words)] == words for n in range(len(self.stems)))

    def place(self, text):
        """Where in the question these words begin. None if they do not stand next to each other in it."""
        words = stems(text.replace("...", " "))
        return next((n for n in range(len(self.stems)) if words and self.stems[n : n + len(words)] == words), None)

    def joined(self, first, second):
        """Is there an "and", or a comma, between two places of the question?"""
        return bool(JOINS & {*self.words[first:second]}) or any(first < n <= second for n in self.commas)

    # ---------- what the question asks for ----------

    def speaks_of(self, cls):
        """Does it name this kind of thing? A "who" is enough for a person."""
        person = "person_name" in self.domain.words(cls, 0).values()
        return stems(plural(cls, 1))[-1] in self.stems or person and bool({"who", "whom", "whose"} & {*self.words})

    def counted(self):
        """The classes that the question asks the number of: "how many new customers" asks for customers."""
        names, out = {cls: stems(plural(cls, 1)) for cls in self.domain.classes}, []
        for at in range(len(self.stems)):
            if self.stems[at : at + 2] not in (["how", "many"], ["number", "of"]):
                continue
            found = [(m, cls) for cls, name in names.items() for m in (at + 2, at + 3) if self.stems[m : m + len(name)] == name]
            if found:
                first = min(m for m, _ in found)
                out.append(max((cls for m, cls in found if m == first), key=lambda cls: len(names[cls])))
        return list(dict.fromkeys(out))

    def mentions(self):
        """{what the question writes: the classes, words and values of the ontology that may be meant by it}."""
        out = {}
        for cls, spec in self.domain.classes.items():
            out.setdefault(plural(cls, 1), set()).add(cls)
            for word in [*self.domain.words(cls, 0), *self.domain.refs(cls)]:
                out.setdefault(norm(word), set()).add(f"{cls}.{word}")
            for word, about in spec["fields"].items():
                for value in about.get("values", []):
                    out.setdefault(norm(value), set()).add((f"{cls}.{word}", norm(value)))
            for term in self.domain.terms_of(cls):
                out.setdefault(norm(term), set()).add(f"{cls}.{term}")
        return {text: meant for text, meant in out.items() if self.holds(text)}

    # ---------- what nothing takes care of ----------

    def missing_in(self, table):
        """The words of the ontology that the question writes out and the table has nothing of."""
        mentions, about = self.mentions(), lambda m: (m if isinstance(m, str) else m[0]).partition(".")[0]

        def inside(text, c):
            """A quote takes care of the words in it, but not if the condition is about something else: the "monthly fee" of a
            member is not the day of a payment."""
            looks_at = {end for cls, test in c.tests or [] for end in looked_at(self.domain, cls, test)}
            fits = not c.tests or looks_at & {about(m) for m in mentions[text]}
            return fits and {stem(w) for w in text.split()} <= {*stems(c.asked_by)}

        left = self.not_among(used_by(self.domain, table))
        return [text for text in left if not any(inside(text, c) for c in table.conditions.values())]

    def not_among(self, used):
        out = [text for text, meant in self.mentions().items() if not meant & used]
        return [t for t in out if not any(t != other and f" {t} " in f" {other} " for other in self.mentions())]

    def unused_in(self, table):
        """The numbers, months and years that no condition quotes and nothing in the table works with. Then something may
        have got lost, such as "the five busiest" or "since June"."""
        trees = [*(n.sum for n in table.numbers), *(f[1] for f in table.formulas)]
        tests = [*table.keep, *([table.overall[1]] if table.overall and isinstance(table.overall[1], tuple) else [])]
        trees += [side for what, _, than in tests for side in (what, than) if not isinstance(side, date)]
        works_with = {Decimal(table.first)}.union(*(formula.numbers(tree) for tree in trees if tree is not None))
        works_with |= {Decimal(part) for *_, than in tests if isinstance(than, date) for part in (than.year, than.day)}
        names = [w if isinstance(w, str) else w[0] for w in used_by(self.domain, table)]
        read = {s for c in table.conditions.values() for s in stems(c.asked_by) if c.tests or not is_number(s)}
        read |= {r.by for r in table.rows} | {s for name in names for s in stems(name.replace(".", " ").replace("_", " "))}
        out = []
        for word in dict.fromkeys(self.words):
            number = is_number(word)
            if stem(word) in read or number in works_with:
                continue
            if number is not None or stem(word) in stems(TIMES) and not works_with & OF_TIME:
                out.append(word)
        return out
