"""What a question leaves open. The ontology ties two things together in two ways, a cancelled booking is a booking like any
other, a share can be one of the row or one of everything. Nothing in the table looks wrong then, and the model does not
notice by itself.

So code notices it, and the model gets one small question with a closed list of replies: which of the two does the person
mean? That it can tell far better than it can write a whole table, above all if it has to say why first. What code can know
for certain it does not ask.
"""

from datetime import date, timedelta
from decimal import Decimal

from semlayer.audit.steps import note, step
from semlayer.context import formula, links
from semlayer.context.ask import Unclear
from semlayer.context.table import (
    NOT_YET,
    OR_EMPTY,
    PERCENT,
    TODAY,
    Node,
    add_test,
    called_off,
    counted_in,
    exclude,
    formula_text,
    holds_anyway,
    in_words,
    is_date,
    many_ties,
    names_of,
    on_its_way,
    only_path,
    open_ended,
    picked_by,
    running,
    settled_by,
    tests_of,
    thing,
    tie_number,
    what_number,
    what_row,
    words_in,
)
from semlayer.context.twice import turned
from semlayer.context.wording import plural, title
from semlayer.models.router import TEXT, one_of, shape
from semlayer.models.router import ask as ask_model

WHY = "why: one short sentence about what the question wants to know here."

CALLED_OFF = """This is worked out for it:
{parts}

{word} says how things stand with a {thing}. {about}{states}

Which of them does the question mean?"""
OFF = "called off"
OF_SOME = {OFF: "Of some nothing came, they are {}.", NOT_YET: "Others are still to come, they are {}."}
TOOK_PLACE, WILL_COME, ALL_MADE = "those that took place", "those that will take place", "all that were ever made"
KINDS = {
    TOOK_PLACE: "what was done, earned, used or sold, who did something or never did, how long it took. Nothing that was called "
    "off, and nothing that is only planned",
    WILL_COME: "what is on the plan from today on. Also the planned ones, but nothing that was called off",
    ALL_MADE: "how many came in or were asked for, whatever became of them, or how many of them were called off",
}

CALLED_OFF_TOO = """This is worked out for it, and it has to be 0:
{parts}

{word} says how things stand with a {thing}. {about}{states}

Say there is only one such {thing}, and it was {off}.{another} Does it count for this question?"""
ANOTHER = " And say there is only one, and it is {}."
EXAMPLES = {
    TOOK_PLACE: ("neither of the two counts", "the question is about what really took place, or never did"),
    WILL_COME: ("only the one that is {yet} counts", "the question is about what is coming up, or whether anything is"),
    ALL_MADE: (
        "both count",
        "the question is about everything that was ever made or asked for, whatever became of it, or about how many were called "
        "off",
    ),
}

NONE_AT_ALL = ("is", 0), ("at most", 0), ("below", 1)  # what a number has to be if there must not be any
ONE_EXAMPLE = {TOOK_PLACE: "it does not count", ALL_MADE: "it counts"}  # if nothing can be still to come

BOTH_WAYS = """This is worked out for it:
{parts}

"{name}" adds up {things} of both ways, {adds} and {gone}, as if they were the same. What belongs in "{name}"?"""

ONE_WAY = """The answer picks {things} by their {word}. They go both ways, {adds} and {gone}, and nothing tells them apart so far. Which of them does the question mean?"""
EITHER_WAY = "both, whichever way it went"

PART_PAID = """This is worked out for it:
{parts}

There can be {others} for a {thing}, each with an amount of its own. {about} What does the question want to know?"""
STILL_OPEN, CAME_TO = "what is still open", "what it came to"

WAY = """The answer has {about} in it. For that, code has to know which {many} goes with which {one}. The data ties them together in more than one way. Which one does the question mean{for_it}?"""
WHY_WAY = "why: one short sentence about what the question says about {name}, and only about that."
OTHER_WAY = "none of these"
AGAIN = """Does the question ask for a second {record} of the same {row}, after the first one?"""
LOOSE = """The answer has {about} in it. For that, code has to know which {many} goes with which {one}, and the data does not say that. All it knows is the {shared} of each. So every {many} of a {shared} would count for every {one} of the same {shared}. Is that what the question means?"""

YES, NO = "yes", "no"
STILL_TO_COME = (
    """Today is {today}. Say there is a {cls} with {day} as its {word}. Is it one of those that the question asks for?"""
)
WHY_DAY = "why: one short sentence about what the question wants to know, and what that day means for it."

NO_END = """Today is {today}. For this, code looks for a {cls} where nothing is written for {word}. Others have a day there that is still to come, so they are not over yet either. Which ones does the question mean?"""
NOT_OVER, NOTHING_THERE = "all that are not over yet", "only those where nothing is written"

EDGE = """For "{quote}", code compares {a} with {b}.
{a}: {about_a}
{b}: {about_b}
Say there is a {thing} where both are {same}. Is it one of those that the question asks for?"""
WHY_EDGE = "why: one short sentence about what the question and these descriptions say about that case."
WITH = {"above": "at least", "below": "at most", "after": "on or after", "before": "on or before"}  # the same one is in
WITHOUT = {how: more for more, how in WITH.items()}

CURRENT = """Today is {today}. This is worked out for it:
{parts}
A {thing} has a beginning and an end, and nothing here says when. Some {things} are over by now. Which ones does the question mean?"""
THOSE_OF_TODAY, OVER_AS_WELL = "those there are now", "all there have ever been"
OF_THE_PAST = "the question is about the past: what was bought, sold, paid or done, or who ever or never had one"
OF_NOW = "the question is about the present: what there is, who has one, how things stand"

THING = """Two {things} can have the same {word}. What is one row of the answer?"""

ONE_ROW = """Code would answer with a list of {things}, with the {other} and the {word} in each. The same {other} can be in it more than once. What does the person want one row for?"""

COVERED = """This is what they will get:
{gets}

Is "{part}" taken care of in there?"""
IN_THERE, IS_MISSING, NOT_NEEDED = "it is in there", "it is missing", "it is not needed"

THE_SAME = """Code looks for a {start} with a {middle} where {mine}. The question also wants a {end} where {others}, and every {end} belongs to a {middle}. Which {end} does the question mean?"""

CAN_BE_TWO = """Code looks for each {start} with a {end} where {first}, and with a {end} where {second}. Is that one and the same {end}, or can it be two different ones?"""
IT_CAN = "it can be two"

ALL_OF_THEM = """The answer names every {start} that has a {middle} where {tests}. Next to each it lists what the question calls the {listed}. Which of them does the question want in that list?"""
EACH_OF_THEM = "all of them"

SEES = """The answer is a list of {things} with {has}. Next to that it can say more. What of this does the question ask to see as well?"""
WHY_SEES = "why: one short sentence about what the question asks to see."
NONE_OF_IT = "none of it"

TWICE = """For the words "{quote}", code looks for two things at once. Which of them do these words ask for?"""
FIRST, SECOND, BOTH = "the first", "the second", "both"

ONE_FOR_EACH = """Code looks for each {start} with a {end} that is one of these:
{tests}
No single {end} can be two of them. What does the question ask for?"""
ANY_OF_THEM, ONE_OF_EACH = "any of them", "one of each"

COUNTED = """{about}
"{name}" is {number}.
Is that worked out from every {cls}, or only from those where {tests}? Go by the question."""
ALL, FEWER = "every one", "only those"

LEVEL = """"{name}" is the {give} of what?"""

ONCE = """"{name}" is {number}.
The same {thing} can be in more than one {record}. Say one {thing} is in three of them. How much does it add to "{name}"?"""
WHY_ONCE = "why: one short sentence about what is counted in the question: things, or how often something happened."
EVERY_TIME, ONLY_ONCE = "it adds 3", "it adds 1"

WHOLE = """The answer has one row for {row}, and a percentage in each: {part}, as a share of a whole. What is that whole?"""
OF_THE_ROW, OF_ALL = "what belongs to the same row", "everything, whatever the row"
OF_ONE, OF_THE_TOTAL = "all of that {}", "all there is"
WHY_WHOLE = "why: one short sentence that quotes what the question says it is a share of."


class Doubts:
    """Settles what is open in one question. The same doubt is only asked about once."""

    def __init__(self, question, domain, today, said, turn=0):
        self.question, self.domain, self.today, self.said, self.settled = question, domain, today, said, {}
        self.turn = turn  # every reading of the question gets the replies in another order
        self.ties = {}  # what was chosen for the table at hand

    def small(self, job, prompt, options, why=WHY):
        """One small question. Options is {reply: what it means}."""
        key = (prompt, *options)
        if key not in self.settled:
            options = dict(turned(options.items(), self.turn))
            told = "\n".join(f"- {reply}{f': {says}' if says else ''}" for reply, says in options.items())
            with step("settle a doubt"):
                asked, form = (
                    f"Someone asks: {self.question}\n\n{prompt}\n{told}\n\n{why}",
                    {"why": TEXT, "means": one_of(*options)},
                )
                reply = ask_model(job, asked, shape(form), "personal", think=False)
                note(about=prompt, **reply)
            self.settled[key] = reply["means"]
        return self.settled[key]

    # ---------- while the table is read ----------

    def pick(self, start, end, options, about, quiet=False, name=""):
        """Which way ties two things together: one of several (spot in the tree, way from there, all of it from the top). Only
        asks if there is something to choose, or if a way is loose. Name is the number that it is for: bikes that went out, or
        bikes that came back."""
        by_name = {}
        for option in options:
            by_name.setdefault(links.told(seen(option)), option)
        if len(by_name) == 1 and not links.loose(options[0][2]):
            return options[0]
        key = (about, *sorted(by_name))
        if key not in self.settled and len(by_name) == 1:
            self.settled[key] = next(iter(by_name))
        if key not in self.settled:
            if quiet:
                raise Unclear("the question would have to say")
            many, one = (start, end) if links.to_one(options[0][1]) else (end, start)
            told = {name: self.says(seen(option)) for name, option in by_name.items()}
            told[OTHER_WAY] = "the question means another tie, one that the data does not have"
            prompt = WAY.format(about=about, many=many, one=one, for_it=f' for "{name}"' if name else "")
            self.settled[key] = self.small("way", prompt, told, WHY_WAY.format(name=f'"{name}"') if name else WHY)
        name = self.settled[key]
        if name == OTHER_WAY:
            raise Unclear(self.no_tie(start, end))
        shared = links.loose(by_name[name][2])
        if shared and (quiet or not self.same_will_do(start, end, shared, about)):
            raise Unclear(self.no_tie(start, end))
        self.ties[about.removesuffix(", for ") if start == end else f"{start} and {end}, for {about}"] = self.tie(
            seen(by_name[name])
        )
        return by_name[name]

    def same_will_do(self, start, end, shared, about):
        """ "How many tickets does the customer of each contract have" is fine: both have a customer. "What was paid for each
        contract" is not, if the payments are for orders."""
        many, one, shared = (plural(cls, 1) for cls in (start, end, shared))
        options = {YES: f"the question is about what the same {shared} has or did"}
        options |= {NO: f"the question is about the {many} that belongs to that very {one}, or is for it"}
        prompt = LOOSE.format(about=about.removesuffix(", for "), many=many, one=one, shared=shared)
        return self.small("way", prompt, options) == YES

    def no_tie(self, start, end):
        return (
            f"the data does not say which {start} belongs to which {end}. What is only counted or added up has no entry in rows"
        )

    def tie(self, way):
        return f"{links.told(way)} ({self.says(way).rstrip('.')})"

    def says(self, way):
        shared = links.loose(way)
        if shared:
            return f"the two have no tie of their own, they only have the same {shared}"
        about = [self.domain.classes[s.word.split(".")[0]]["refs"][s.link].get("description", "") for s in way]
        between = "; ".join(f"{s.end}: {self.domain.classes[s.end]['description']}" for s in way[:-1])
        return " ".join(filter(None, about)) or between or f"through {', then '.join(dict.fromkeys(s.word for s in way))}"

    def by_now(self, cls, word, latest=None):
        """ "Who has left since May" is about those who are gone. Somebody who leaves next month has a day of leaving too."""
        day = min(self.today + timedelta(days=45), latest or date.max)
        says = {"cls": plural(cls, 1), "word": f"{cls}.{word}", "day": day}
        return self.small("until", STILL_TO_COME.format(today=self.today, **says), {NO: "", YES: ""}, WHY_DAY) == NO

    def not_over(self, cls, word):
        """ "Who still works here" are those without a last day, and those whose last day is still to come."""
        prompt = NO_END.format(today=self.today, cls=plural(cls, 1), word=f"{cls}.{word}")
        return self.small("until", prompt, {NOT_OVER: "", NOTHING_THERE: ""}) == NOT_OVER

    def on_the_edge(self, a, how, b, quote):
        """ "Below the minimum" and "down to the minimum" differ for the one that has just as many. The model takes the one for
        the other, so it is asked about just that one. Returns the test that fits."""
        thing, words = plural(a.partition(".")[0], 1), [w.split(".", 1) for w in (a, b)]
        about_a, about_b = (self.domain.field(*self.domain.end_of(*w)).get("description", "") for w in words)
        same = "the same day" if self.domain.type_of(*words[0]) == "date" else "exactly the same"
        prompt = EDGE.format(quote=quote, a=a, b=b, about_a=about_a, about_b=about_b, thing=thing, same=same)
        found = self.small("edge", prompt, {NO: "", YES: ""}, WHY_EDGE)
        return WITH.get(how, how) if found == YES else WITHOUT.get(how, how)

    def the_thing(self, cls, word):
        """ "For every bike model" can come back as one row per name, and two makers may use the same name."""
        thing, things = plural(cls, 1), plural(cls, 2)
        options = {f"one {thing}": f"two {things} with the same {word} are two rows"}
        options |= {f"one {word}": f"all {things} with the same {word} share a row"}
        return self.small("counted", THING.format(things=things, word=word), options) == f"one {thing}"

    def added_up(self, cls, other, word):
        """ "Who put how many hours into the repairs" can come back as a list of repairs, with the same name in many rows."""
        thing, things, other = plural(cls, 1), plural(cls, 2), plural(other, 1)
        options = {f"each {thing}": f"a {other} with three {things} has three rows"}
        options |= {f"each {other}": f"the {word} of all {things} of a {other} is added up"}
        prompt = ONE_ROW.format(things=things, other=other, word=word)
        return self.small("counted", prompt, options) == f"each {other}"

    def not_meant(self, quote, tests):
        """Which of two conditions the words of the question do not ask for: 0, 1 or none of them."""
        reply = self.small("counted", TWICE.format(quote=quote), {FIRST: tests[0], SECOND: tests[1], BOTH: ""})
        return {FIRST: [1], SECOND: [0], BOTH: []}[reply]

    def one_for_each(self, start, end, tests):
        """ "Whoever rented a cargo bike and a kids bike" has one of each. "In June or in July" takes only one."""
        start, end = plural(start, 1), plural(end, 1)
        prompt = ONE_FOR_EACH.format(start=start, end=end, tests="\n".join(f"  {t}" for t in tests))
        options = {ANY_OF_THEM: f"one such {end} is enough", ONE_OF_EACH: f"it takes a {end} for every one of them"}
        return self.small("counted", prompt, options) == ONE_OF_EACH

    def of_the_same(self, start, middle, mine, end, others):
        """Is it the bill of that very visit, or any bill of the patient?"""
        start, middle, end = (plural(cls, 1) for cls in (start, middle, end))
        prompt = THE_SAME.format(start=start, middle=middle, end=end, mine=" and ".join(mine), others=" and ".join(others))
        same = f"one of that same {middle}"
        options = {same: f"the {middle} and the {end} belong together"}
        options |= {f"any one of the {start}": f"it can belong to another {middle}, such as an earlier one"}
        return self.small("counted", prompt, options) == same

    def can_be_two(self, start, end, first, second):
        """Is one loan meant that is both, or can it be two?"""
        start, end = plural(start, 1), plural(end, 1)
        options = {f"one and the same {end}": "both have to hold for it"}
        options |= {IT_CAN: f"a {start} with one {end} for each of the two is in the answer as well"}
        return self.small("counted", CAN_BE_TWO.format(start=start, end=end, first=first, second=second), options) == IT_CAN

    def all_of_them(self, start, listed, middle, tests):
        """ "Who has a loan that is late, and which books did they ever borrow": every book, not only the late one."""
        start, middle, listed = plural(start, 1), plural(middle, 1), " and ".join(plural(cls, 1) for cls in listed)
        tests, itself = " and ".join(tests), listed == middle
        prompt = ALL_OF_THEM.format(start=start, middle=middle, listed=listed, tests=tests)
        goes_with = "" if itself else f"the {listed} that goes with that very {middle}"
        options = {f"only those {'' if itself else f'of a {middle} '}where {tests}": goes_with}
        options |= {EACH_OF_THEM: f"also {'' if itself else f'a {listed} from '}any other {middle} of the same {start}"}
        return self.small("counted", prompt, options) == EACH_OF_THEM

    def asks_to_see(self, things, has, more):
        """Does the question want one of these columns? More is {name: what it is}."""
        prompt = SEES.format(things=things, has=", ".join(has))
        options = more | {NONE_OF_IT: f"it only asks which {things}, or for what the answer has already"}
        return self.small("extras", prompt, options, WHY_SEES) != NONE_OF_IT

    def covered(self, part, gets):
        """The second look misses something. It is wrong about that as often as it is right, so every part gets a question of
        its own."""
        options = {IN_THERE: "the answer says it, or was made with it"}
        options |= {IS_MISSING: "the person needs it, and the answer does not have it"}
        options |= {NOT_NEEDED: "it only says why they ask, or changes nothing"}
        return self.small("counted", COVERED.format(gets=gets, part=part), options) != IS_MISSING

    # ---------- once there is a table ----------

    def settle(self, table):
        """Raises Unclear if the table cannot be what is meant."""
        self.one_row(table)
        self.both_ways(table)
        self.paid_in_part(table)
        self.whole(table)
        self.limited(table)
        self.divided(table)
        self.level(table)
        self.right_things(table)
        for n in table.numbers:
            if n.name in table.trees:
                on_its_way(table.trees[n.name], n.of)
        self.happened(table)
        self.current(table)
        self.again(table)

    def again(self, table):
        """ "Of those who first came in May, how many came back?" Everyone with a first visit has at least one, so that cannot be
        what is asked for. A second one is at least 2."""
        numbers, share = {n.name: n for n in table.numbers}, (table.overall or [""])[0] == "share"
        for test in [*table.keep, *([table.overall[1]] if share else [])]:
            if not test or not holds_anyway(self.domain, table, test):
                continue
            record, row = plural(numbers[test[0]].of.cls, 1), thing(table.rows[0])
            options = {NO: f"one {record} is enough to be in the answer"}
            options |= {
                YES: f"a {row} with only one {record} ever is not what is meant: they have to come back, do it again, or do it "
                f"more than once"
            }
            second = test[0], "at least", Decimal(2)
            if self.small("counted", AGAIN.format(record=record, row=row), options) == YES:
                table.keep = [second if k == test else k for k in table.keep]
                table.overall = ("share", second) if share and table.overall[1] == test else table.overall
            elif share and table.overall[1] == test:
                raise Unclear(f"{test[0]} is at least 1 for every {row} that is left, so the share is always 100%")

    def one_row(self, table):
        """ "Which insurers still owe us money" can come back with a row for each health plan, because the insurer is only a
        word of the plan. Only asked if the question does not speak of plans."""
        for row in table.rows if any(not n.everything for n in table.numbers) else []:
            if row.words or self.said.speaks_of(row.cls):
                continue
            key = names_of(self.domain, row.cls)
            # A plan is told from others by its insurer and its name. So two of them can have the same insurer.
            apart = {*key, *self.domain.key_words(row.cls)} if len(key) == 1 else {"name"}
            for word in [w for w in row.show if w not in apart and self.domain.type_of(row.cls, w) in ("string", "enum")]:
                if "." not in word and not self.the_thing(row.cls, word):
                    raise Unclear(
                        f"two {plural(row.cls, 2)} can have the same {word}, and the question wants one row for each {word}. Then "
                        f"each is {row.cls}.{word}"
                    )

    def both_ways(self, table):
        """Money that came in and money that was paid back stand in the same column. "Payments" can be either of the two, or one
        with the other taken off."""
        domain, formulas = self.domain, [f"- {name}: {formula_text(tree, how)}" for name, tree, how in table.formulas]
        for n in table.numbers:
            own = [w for w in words_in(n.sum) if "." not in w] if n.give != "count" else []
            for word, gone in domain.taken_off(n.of.cls).items() if own else ():
                if any((cls, w) == (n.of.cls, word) for cls, w, *_ in tests_of(domain, n.of)):
                    continue
                rest = [v for v in domain.field(n.of.cls, word)["values"] if v not in gone]
                adds, off = " or ".join(rest), " or ".join(gone)
                parts = "\n".join([*(f"- {x.name}: {what_number(domain, table, x)}" for x in table.numbers), *formulas])
                prompt = BOTH_WAYS.format(parts=parts, name=n.name, things=plural(n.of.cls, 2), adds=adds, gone=off)
                options = {f"only {adds}": "", f"only {off}": ""}
                options |= {f"{adds}, with {off} taken off": "one sum out of the two"} if n.give == "total" else {}
                means = self.small("counted", prompt, options)
                if means.startswith("only "):
                    add_test(domain, n.of, (n.of.cls, (word, "is", rest if means == f"only {adds}" else gone)), self)
                else:
                    n.minus = word, gone
        for row, amount in picked_by(domain, table):  # "the largest payment" is none that was paid back
            for word, gone in domain.taken_off(row.cls).items():
                if any((cls, w) == (row.cls, word) for cls, w, *_ in tests_of(domain, row.of)):
                    continue
                rest = [v for v in domain.field(row.cls, word)["values"] if v not in gone]
                adds, off = " or ".join(rest), " or ".join(gone)
                prompt = ONE_WAY.format(things=plural(row.cls, 2), word=title(amount), adds=adds, gone=off)
                means = self.small("counted", prompt, {f"only {adds}": "", f"only {off}": "", EITHER_WAY: ""})
                if means != EITHER_WAY:
                    add_test(domain, row.of, (row.cls, (word, "is", rest if means == f"only {adds}" else gone)), self)

    def paid_in_part(self, table):
        """ "What do they still owe us" is not what the open orders come to. A part of it may have been paid already."""
        for n in table.numbers:
            if n.give != "count":
                n.less = self.still_open(table, n, f"- {n.name}: {what_number(self.domain, table, n)}")

    def still_open(self, table, n, parts):
        """What has to be taken off from a number, if the question asks for what is left of it."""
        domain, there = self.domain, {other.of.cls for other in table.numbers}
        if not any(domain.type_of(n.of.cls, w) == "money" for w in words_in(n.sum)):
            return None
        for other, link, word, of, at in settled_by(domain, table, n):
            if other in there:
                continue  # then the table has both, and the formula says what is taken off
            others = plural(other, 2)
            about = f"{other}.{word}: {domain.field(other, word).get('description', '')}"
            options = {STILL_OPEN: f"what remains once the {others} are taken off", CAME_TO: "no matter what of it was paid"}
            prompt = PART_PAID.format(parts=parts, others=others, thing=plural(of, 1), about=about)
            if self.small("paid", prompt, options) == STILL_OPEN:
                if at is None:
                    raise Unclear(
                        f"the {others} are for a whole {plural(of, 1)}, so nobody can tell what is still open of only some of its "
                        f"{plural(n.of.cls, 2)}"
                    )
                return other, link, word, of, at
        return None

    def whole(self, table):
        """ "What share of the bookings gets cancelled, per channel" is one of the bookings of that channel. "What share of the
        bookings comes from each channel" is one of all of them. With a row for each channel and month there are three."""
        numbers = {n.name: n for n in table.numbers}
        for _, tree, how in table.formulas:
            if not table.rows or how != PERCENT or not is_ratio(tree, numbers):
                continue
            part, whole = numbers[tree[1]], numbers[tree[2]]
            if part.everything or (part.of.cls, part.give, part.sum) != (whole.of.cls, whole.give, whole.sum):
                continue
            alike = tests_of(self.domain, part.of) == tests_of(self.domain, whole.of)
            if not alike and not whole.everything:
                continue
            everything, within = True, None  # for a single kind of row that is all there is. It is 100% in every row otherwise
            if not alike or len(table.rows) > 1:
                everything, within = self.share_of(table, part, alike)
            if (everything, within) != (whole.everything, whole.within):
                whole.everything, whole.within = everything, within
                table.trees.pop(whole.name, None)
                tie_number(self.domain, table, whole, self)

    def share_of(self, table, part, alike):
        """(is the whole everything, the entries of rows that it is for, None for all of them)."""
        what, names = what_number(self.domain, table, part), [thing(r) for r in table.rows]
        if len(names) == 1:
            prompt = WHOLE.format(row=what_row(self.domain, table.rows[0]), part=what)
            options = {OF_THE_ROW: "every row has a whole of its own", OF_ALL: "the rows are the parts of one whole"}
            return self.small("counted", prompt, options) == OF_ALL, None
        prompt, options, meant = WHOLE.format(row=" and ".join(f"each {n}" for n in names), part=what), {}, {}
        for k, name in enumerate(names):
            others = " and ".join(n for n in names if n != name)
            options[OF_ONE.format(name)] = f"one whole for each {name}, split up by {others}"
            meant[OF_ONE.format(name)] = False, (k,)
        options[OF_THE_TOTAL] = "one whole for the entire answer: the total"
        if not alike:
            options[OF_THE_ROW] = "every row has a whole of its own"
            meant[OF_THE_ROW] = False, None
        return meant.get(self.small("counted", prompt, options, WHY_WHOLE), (True, None))

    def limited(self, table):
        """The rows were chosen by a test on the very records that a number is about, and the number has no such test.
        "Members with an open loan, and their loans" can mean all of their loans or the open ones."""
        domain, found = self.domain, {}  # the same for every number about the same things
        for row in table.rows:
            looks_for = [(way, tests_of(domain, node)) for way, node in row.of.hanging]
            for way, tests in [*looks_for, (None, row.wants)]:
                # "Who has a loan now and was late with another one, and how late": that is about the other one.
                others = [t for w, some in looks_for if w == way and some is not tests for t in some if t not in tests]
                every = []
                for n in table.numbers:
                    near = next((c for c, *_ in tests if n.of.cls == c or only_path(domain, n.of.cls, c)), None)
                    mine = tests_of(domain, n.of)
                    lacks = [t for t in tests if t not in mine]
                    if n.everything or not near or not lacks or at_odds(tests, mine) or any(t in others for t in mine):
                        continue
                    about = f"The answer has one row for {what_row(domain, row)}."
                    if (key := (n.of.cls, str(lacks))) not in found:
                        found[key] = self.only_those(table, n, about, lacks)
                    every += [] if found[key] else [n]
                    for cls, *test in lacks if found[key] else ():
                        add_test(domain, n.of, (cls, tuple(test)), self)
                if row.words and every:
                    self.which_values(table, row, every[0])

    def which_values(self, table, row, n):
        """ "Which genres have an open loan, and how many loans did they have in all": the open ones have to be counted too,
        because they say which genres there are."""
        domain, says = self.domain, " and ".join(in_words(self.domain, *t) for t in row.wants)
        those = [x for x in table.numbers if not x.everything and x.give == "count"]
        those = next((x for x in those if all(t in tests_of(domain, x.of) for t in row.wants)), None)
        if not those:
            raise Unclear(
                f"{n.name} is worked out from every {plural(n.of.cls, 1)}, and {says} only says which rows there are. Count those "
                f"where {says} as a number of its own, and keep the rows where that is above 0"
            )
        if not any(those.name in words_in(what) for what, *_ in table.keep):
            table.keep.append((those.name, "above", Decimal(0)))

    def divided(self, table):
        """ "What does a loan of this year bring in" is the fees by the loans. If only the loans are limited to this year, the
        result is far too high."""
        domain, numbers = self.domain, {n.name: n for n in table.numbers}
        for above, below in ((numbers[t[1]], numbers[t[2]]) for _, t, _ in table.formulas if is_ratio(t, numbers)):
            has = tests_of(domain, above.of)
            for cls, *test in tests_of(domain, below.of):
                if (cls, *test) in has or cls != above.of.cls and not only_path(domain, above.of.cls, cls):
                    continue
                if at_odds([(cls, *test)], has):
                    continue
                about = f'"{above.name}" is divided by "{below.name}": {what_number(domain, table, below)}.'
                if self.only_those(table, above, about, [(cls, *test)]):
                    add_test(domain, above.of, (cls, tuple(test)), self)

    def only_those(self, table, n, about, tests):
        """Is a number meant to be limited by these tests as well?"""
        says = {"about": about, "name": n.name, "cls": n.of.cls, "number": what_number(self.domain, table, n)}
        prompt = COUNTED.format(**says, tests=" and ".join(in_words(self.domain, *t) for t in tests))
        return self.small("counted", prompt, {ALL: "", FEWER: ""}) == FEWER

    def level(self, table):
        """ "What does an order come to on average" is not about the lines of an order. Each order is added up first. The model
        takes the average of the lines, because that is where the amount stands."""
        domain = self.domain
        for n in table.numbers:
            if n.sum is None or n.give not in ("average", "smallest", "largest") or is_date(domain, n.of.cls, n.sum):
                continue
            in_a_row = [r.cls for r in table.rows if not r.words]
            lines, line, options, meant = n.of.cls, plural(n.of.cls, 1), {}, {}
            what = formula.text(formula.renamed(n.sum, lambda w, cls=lines: w if w == TODAY else f"{cls}.{w}"))
            for cls in domain.classes:
                name, path = plural(cls, 1), only_path(domain, lines, cls) if cls != lines else None
                if not path or any(r == cls or only_path(domain, r, cls) for r in in_a_row):
                    continue
                if ends := first_and_last(n.sum, path):  # days until something that can happen more than once
                    for which, how in zip(("first", "last"), ends, strict=True):
                        options[f"{name}, up to the {which} {line}"] = f"for each {name} only its {which} {line} counts"
                        meant[f"{name}, up to the {which} {line}"] = cls, path, how
                elif self.said.holds(name):
                    options[name] = f"{what} is added up for each {name} first, and this is the {n.give} of the sums"
                    meant[name] = cls, path, "total"
            if options:
                options = {f"every {line}": f"{what} of every single {line}"} | options
                n.per = meant.get(self.small("counted", LEVEL.format(name=n.name, give=n.give), options))

    def right_things(self, table):
        """ "How many products did we sell" counts products. The orders are too few, one order can have many products. And the
        lines of the orders count a product once for every order that has it, which can be what is meant."""
        domain, numbers = self.domain, {n.name: n for n in table.numbers}
        ratios = [(numbers[t[1]], numbers[t[2]]) for _, t, _ in table.formulas if is_ratio(t, numbers)]
        # Bikes for each rental, as an average: what every rental has is added up, so a bike in three rentals adds 3.
        for_each = [id(a) for a, b in ratios if b.give == "count" and not b.sum and only_path(domain, a.of.cls, b.of.cls)]
        for cls in self.said.counted():
            near = counted_in(domain, table, cls)
            if near is None and table.numbers:
                fine = [c for c in domain.classes if c == cls or only_path(domain, c, cls)]
                raise Unclear(
                    f"the question asks how many {plural(cls, 2)}, and nothing in the table counts them. "
                    f"Count records that are or have one {cls} each: {', '.join(fine)}"
                )
            thing = plural(cls, 1)
            for n in [n for n in near if id(n) not in for_each] if isinstance(near, list) else []:
                prompt = ONCE.format(name=n.name, number=what_number(domain, table, n), thing=thing, record=plural(n.of.cls, 1))
                options = {EVERY_TIME: "the question counts every time that it happened"}
                options |= {ONLY_ONCE: f"the question counts each {thing} once, however often it happened"}
                if self.small("counted", prompt, options, WHY_ONCE) == ONLY_ONCE:
                    n.sum = only_path(domain, n.of.cls, cls)

    def happened(self, table):
        """A cancelled booking has a day of pick-up like any other. Whether it counts is for the question to say. That goes for
        what is counted, for what a condition looks for, and for what ties a customer to a shop."""
        domain, numbers = self.domain, {n.name: n for n in table.numbers}
        things, looked_at, ties = [r for r in table.rows if not r.words], {}, {}  # {id of a node: (node, number, in words)}
        for of, name, says in [
            *((n.of, n.name, f"{n.name}: {what_number(domain, table, n)}") for n in table.numbers),
            *((r.of, "", what_row(domain, r)) for r in things),
        ]:
            for node in of.all():
                looked_at.setdefault(id(node), (node, name, says))
        for name, tree in table.trees.items():
            for b in many_ties(tree):
                if not b.only:
                    says = f"{name}: {what_number(domain, table, numbers[name])}" if name else what_row(domain, things[0])
                    ties[id(node := Node(b.cls))] = b
                    looked_at[id(node)] = node, name, says
        # The share of those that were cancelled is one of all of them.
        whole = {t[2]: numbers[t[1]].of for _, t, _ in table.formulas if is_ratio(t, numbers)}
        none = {what for what, *test in table.keep if tuple(test) in NONE_AT_ALL and what in numbers}
        nodes = [node for node, *_ in looked_at.values()]
        for (cls, word), (values, places) in called_off(domain, nodes, {r.cls for r in things}).items():
            named = [v for v in values if self.said.holds(v.split(",")[0])]  # "booked or out": then both are asked for
            values = [v for v in values if v not in named]
            places = [(*looked_at[id(node)], path) for node, path in places]
            places = [p for p in places if not asks_for(domain, whole.get(p[1]), cls, word)]
            if not values or not places:
                continue
            about = {name for _, name, *_ in places if name is not None}
            named = named if about and about <= none else None
            drop = self.not_counted(cls, word, values, list(dict.fromkeys(says for *_, says, _ in places)), named)
            for node, *_, path in places if drop else ():
                leave_out(node, path, drop)
                if id(node) in ties:
                    ties[id(node)].only.append([node])

    def not_counted(self, cls, word, values, parts, named=None):
        """Which of the states that say "called off" or "not yet" do not count for this question? The reply is about the question,
        and code knows which states that means. Asked about every state, the model gives a good reason and ticks the wrong one.

        If there must not be any, named is what the question itself says: "nothing booked" is about those that are booked."""
        states, none = self.domain.did_not_happen(cls, word), named is not None
        found = {how: [f'"{v}"' for v in [*values, *(named or [])] if states[v] == how] for how in OF_SOME}
        says = "".join(" " + OF_SOME[how].format(" or ".join(some)) for how, some in found.items() if some)
        about = self.domain.field(cls, word).get("description", "")
        parts = "\n".join(f"- {p}" for p in parts)
        prompt = {"parts": parts, "word": f"{cls}.{word}", "thing": plural(cls, 1), "about": about, "states": says}
        if none and found[OFF]:  # "no lesson" sounds like "not one of any kind", so it takes examples
            off, yet = (" or ".join(some) for some in found.values())
            replies = {
                kind: (reply.format(yet=yet) if yet else ONE_EXAMPLE.get(kind), why) for kind, (reply, why) in EXAMPLES.items()
            }
            asked = CALLED_OFF_TOO.format(off=off, another=ANOTHER.format(yet) if yet else "", **prompt)
            said = self.small("state", asked, {reply: why for reply, why in replies.values() if reply})
            means = next(kind for kind, (reply, _) in replies.items() if reply == said)
        else:
            means = self.small("state", CALLED_OFF.format(**prompt), KINDS)
        return [v for v in values if means == TOOK_PLACE or means == WILL_COME and states[v] == OFF]

    def current(self, table):
        """ "How many members do we have" is about those of today. A membership that ended years ago is still in the data."""
        domain = self.domain
        parts = [(n.of, f"{n.name}: {what_number(domain, table, n)}", words_in(n.sum)) for n in table.numbers]
        # A branch that closed years ago has the least of everything. Otherwise its number says that it was there.
        least = any(test in ("below", "at most") or (test, than) == ("is", 0) for _, test, than in table.keep)
        least = least or table.first and table.order == "smallest first"
        parts += [(r.of, what_row(domain, r), []) for r in table.rows if not r.words and (least or not table.numbers)]
        found = {}
        for node, what, looks_at in parts:
            for spot in open_ended(domain, node, [*looks_at, table.order_by or ""]):
                found.setdefault(spot.cls, []).append((spot, what))
        for cls, spots in found.items():
            if self.only_current(cls, [what for _, what in spots]):
                for spot, _ in spots:
                    spot.tests.append(running(domain, cls, self.today))

    def only_current(self, cls, parts):
        says = {"thing": plural(cls, 1), "things": plural(cls, 2), "parts": "\n".join(f"- {p}" for p in parts)}
        options = {OVER_AS_WELL: OF_THE_PAST, THOSE_OF_TODAY: OF_NOW}
        return self.small("until", CURRENT.format(today=self.today, **says), options) == THOSE_OF_TODAY


def first_and_last(tree, path):
    """What the days up to the first and up to the last one are, if a formula goes from a day of the larger thing to one of
    each of its records, or back: ("smallest", "largest") for Payment.paid_on - Payment.order.sent_on. Otherwise None."""
    if not isinstance(tree, tuple) or tree[0] != "-" or not all(isinstance(side, str) for side in tree[1:]):
        return None
    of_it = [side.startswith(f"{path}.") for side in tree[1:]]
    own = ["." not in side and side != TODAY for side in tree[1:]]
    if of_it == [False, True] and own[0]:
        return "smallest", "largest"
    return ("largest", "smallest") if of_it == [True, False] and own[1] else None


def seen(option):
    """What a person has to know of a way: the part from where the tree is, or all of it if it only leads there loosely."""
    _, way, whole = option
    return whole if links.loose(whole) else way


def leave_out(node, word, values):
    """Is out or planned, without the planned ones: is out. What has no order at all has none that was called off."""
    for n, (at, test, those) in enumerate(node.tests):
        if (at, test) == (word, "is"):
            node.tests[n] = word, "is", [v for v in those if v not in values]
            return
    node.tests.append((word, f"is not{OR_EMPTY}" if "." in word else "is not", values))


def is_ratio(tree, numbers):
    """One number divided by another one."""
    return isinstance(tree, tuple) and tree[0] == "/" and all(isinstance(t, str) and t in numbers for t in tree[1:])


def asks_for(domain, node, cls, word):
    """Is a number about the very records that were called off?"""
    gone = {*domain.did_not_happen(cls, word)}
    found = tests_of(domain, node) if node else ()
    return any((c, w, how) == (cls, word, "is") and gone & {*value} for c, w, how, value in found)


def at_odds(tests, others):
    """Would they leave nothing? The fees of last year are not limited to the loans of this year."""
    return any(a == b and exclude(mine, theirs) for a, *mine in tests for b, *theirs in others)
