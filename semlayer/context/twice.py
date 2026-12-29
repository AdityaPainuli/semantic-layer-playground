"""Reads a question more than once, and answers only if two of the readings say the same.

A question can be read wrongly without anything looking wrong. Every word exists, every number can be worked out, and the
table answers another question than the one that was asked. No check of the table finds that. But the same misreading rarely
happens twice, if the second reading knows nothing of the first one and gets the words in another order. So two readings are
made at the same time. If they come to the same result, that is the answer. If not, a third one decides. If all three differ,
nobody can say which one is right, and the person hears that instead of a number.

What is compared is the result and not the table: the same thing can be asked for in many ways."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from semlayer.compare import same_result

ANSWERED = ("answered", "units")


def turned(some, turn):
    """The same entries in another order for every reading: as they are, the last one first, or from the middle on."""
    some = list(some)
    half = len(some) // 2
    return [some, some[::-1], some[half:] + some[:half]][turn]


def agreed(attempt, close=lambda a, b: None):
    """attempt(turn) reads the question and works it out. Returns (what two readings say, or None, and all the readings).
    close(a, b) is what two readings have in common that differ only in something that nobody asked for.

    READINGS=1 believes the first one, and READINGS=2 makes no third one. That is for comparing the ways."""
    most = int(os.getenv("READINGS", "3"))
    if most == 1:
        only = attempt(0)
        return only, [only]
    tries = at_once(attempt)
    both = the_same(*tries, close)
    if not both and most > 2:
        tries.append(attempt(2))
        both = the_same(tries[0], tries[2], close) or the_same(tries[1], tries[2], close)
    return both, tries


def at_once(attempt):
    """The first two readings. Each has its own copy of the context, so that its steps are kept with the question."""
    with ThreadPoolExecutor(2) as pool:
        return [t.result() for t in [pool.submit(copy_context().run, attempt, turn) for turn in (0, 1)]]


def the_same(a, b, close=lambda a, b: None):
    """Two readings without an answer agree as well: there is none."""
    sure = [out["status"] in ANSWERED for out in (a, b)]
    return same_result(a, b) or close(a, b) if all(sure) else None if any(sure) else a
