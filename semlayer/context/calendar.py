"""What "last month" and "the second quarter" are, in days. A model gets that wrong now and then, and nothing in the answer
shows it. Code does not."""

import re
from datetime import date, timedelta

from semlayer.values import norm

MONTHS = "january february march april may june july august september october november december".split()
NTH = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}
OF_YEAR = r"(?: of)?(?: (this|last|19\d\d|20\d\d)(?: year)?\b)?"
NAMED = re.compile(rf"\b(?:({'|'.join(NTH)}) (quarter|half)|q([1-4])|({'|'.join(MONTHS)})){OF_YEAR}")
NEAR = re.compile(r"\b(this|current|last|previous|next) (week|month|quarter|year)\b")
# With one of these the words are only one end of a time, or a part of it.
NOT_ALL = {"since", "from", "after", "before", "until", "till", "by", "to", "through", "between", "than", "start", "end"}
NOT_ALL |= {"beginning", "early", "late", "mid", "past", "ago", "compared", "versus", "and", "or"}
# Next to the time that was found these make it another one: "the first week of June", "3 June", "the same quarter last year".
MORE = re.compile(rf"\d|\b(?:{'|'.join(NTH)}|(?:day|week|weekend|month|quarter|half|year)s?)\b")


def months_on(n, first):
    year, month = divmod(first.year * 12 + first.month - 1 + n, 12)
    return date(year, month + 1, 1)


def around(today):
    """{"week": the first days of last week, this one, the next one and the one after it}, and so for a month and so on."""
    month, monday = today.replace(day=1), today - timedelta(days=today.weekday())
    quarter = months_on(-((today.month - 1) % 3), month)
    out = {"week": [monday + timedelta(days=7 * n) for n in range(-1, 3)]}
    out |= {"month": [months_on(n, month) for n in range(-1, 3)], "quarter": [months_on(3 * n, quarter) for n in range(-1, 3)]}
    return out | {"year": [date(today.year + n, 1, 1) for n in range(-1, 3)]}


def told(today):
    """For the model: this and last week, month, quarter and year."""
    out, day = [], timedelta(days=1)
    for name, (before, this, after, _) in around(today).items():
        out.append(f"This {name} is {this} to {after - day}, last {name} was {before} to {this - day}.")
    return " ".join([*out, "The quarters of a year begin in January, April, July and October."])


def days_of(words, today):
    """The first and the last day of what a few words of a question name, such as "the second quarter of last year", and its
    year, None if they do not say it. Nothing at all if they name no time, more than one, or only one end of it."""
    text, day = norm(words), timedelta(days=1)
    found = [*NAMED.finditer(text)] or [*NEAR.finditer(text)]
    if len(found) != 1 or NOT_ALL & {*text.split()} or MORE.search(text.replace(found[0][0], " ")):
        return None
    if found[0].re is NEAR:
        which, name = found[0].groups()
        if which in ("last", "next") and f"the {found[0][0]}" in text:
            return None  # "the last year" can also be the twelve months up to today
        n, starts = {"last": 0, "previous": 0, "next": 2}.get(which, 1), around(today)[name]
        return starts[n], starts[n + 1] - day, starts[n].year
    nth, part, q, month, year = found[0].groups()
    size = 1 if month else 6 if part == "half" else 3
    begins = MONTHS.index(month) if month else (NTH[nth] if nth else int(q)) * size - size
    if begins + size > 12:
        return None
    year = today.year if year == "this" else today.year - 1 if year == "last" else int(year) if year else None
    first = date(year or today.year, begins + 1, 1)
    return first, months_on(size, first) - day, year


def goes_on(words, first, last, today):
    """The last day of a time that these words name, such as "this year", if it is not over yet."""
    meant = days_of(words, today)
    fits = meant and meant[0] == first <= today < meant[1] and last in (today, meant[1])
    return meant[1] if fits and NEAR.search(norm(words)) else None


def other_days(words, first, last, today):
    """The days that these words really name, if they are not from the first to the last. What still goes on may end today."""
    meant = days_of(words, today)
    if not meant:
        return None
    begins, ends, year = meant
    if year is None:  # "in June" can be the one of this year or an earlier one
        begins, size = begins.replace(year=first.year), (ends.month - begins.month) + 1
        ends = months_on(size, begins) - timedelta(days=1)
    return None if first == begins and last in (ends, min(ends, max(begins, today))) else (begins, ends)
