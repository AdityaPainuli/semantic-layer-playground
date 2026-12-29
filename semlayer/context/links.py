"""How the things of an ontology hang together. A question names two things, code finds the way from one to the other.

A link leads from one record to one other: a Loan has one Member. The other way round one Member has many Loans. A way is
a list of such steps, and the shortest one counts. Two ways can be equally short: a trip has the station where it began and
the one where it ended. And two things can have nothing in common but a third one: a complaint and a trip of the same
member. Then code does not guess. The question decides, see ask_table.Ways.
"""

from dataclasses import dataclass

SEVERAL = 5  # with more ways than that to choose from, only the shortest ones are offered


@dataclass(frozen=True)
class Step:
    start: str  # the class it leaves
    link: str  # the word of the link
    end: str  # the class it leads to
    many: bool  # against the direction of the link: from one member to all their loans

    @property
    def word(self):
        """The link as the ontology writes it: Loan.member, whatever the direction."""
        return f"{self.end if self.many else self.start}.{self.link}"

    def back(self):
        """The same link in the other direction."""
        return Step(self.end, self.link, self.start, not self.many)


def steps(domain, cls):
    """Every link that touches a class, in both directions."""
    out = [Step(cls, link, to, False) for link, to in domain.refs(cls).items()]
    return out + [
        Step(cls, link, other, True) for other in domain.classes for link, to in domain.refs(other).items() if to == cls
    ]


def ways(domain, start, end):
    """All the shortest ways from one class to another one. Those that only share a third thing are for when there are no
    others: a bike and a rental may share a station, but what ties them is the line of the rental that names the bike."""
    if start == end:
        return [()]
    return shortest(domain, start, end, False) or shortest(domain, start, end, True)


def choices(domain, start, end):
    """The ways that a question can mean. A link from the one to the other is what the question means: the branch of a loan
    is where it was made, and not where the employee works who made it. Without one, the shortest way is only a guess: the
    country of an order can be that of the customer, or that of the city of the shop."""
    short = ways(domain, start, end)
    if start == end or not any(map(to_one, short)) or len(short[0]) == 1:
        return short
    longer = [w for w in direct(domain, start, end, len(short[0]) + 2) if w not in short]
    return [*short, *sorted(longer, key=len)][:SEVERAL]


def direct(domain, start, end, most, seen=()):
    """Every way that leads to one thing in so many steps at most, and never comes by the same class twice."""
    out = []
    for link, to in domain.refs(start).items() if most else ():
        step = Step(start, link, to, False)
        if to == end:
            out.append((step,))
        elif to not in (*seen, start):
            out += [(step, *way) for way in direct(domain, to, end, most - 1, (*seen, start))]
    return out


def shortest(domain, start, end, may_turn):
    found, paths, reached = [], [()], {}
    while paths and not found:
        longer = []
        for path in paths:
            seen = {start, *(s.end for s in path)}
            for step in steps(domain, path[-1].end if path else start):
                if not may_turn and loose((*path[-1:], step)):
                    continue
                if step.end == end:
                    found.append((*path, step))
                elif step.end not in seen and reached.setdefault((step.end, step.many), len(path)) == len(path):
                    longer.append((*path, step))
        paths = longer
    return found


def to_itself(domain, cls):
    """The links from a class to itself, such as an employee and their manager, in both directions."""
    return [(step,) for step in steps(domain, cls) if step.end == cls]


def siblings(domain, cls):
    """The ways to another record of the same class that shares something, such as two loans of one member."""
    up = [s for s in steps(domain, cls) if not s.many and s.end != cls]
    return to_itself(domain, cls) + [(s, Step(s.end, s.link, cls, True)) for s in up]


def loose(way):
    """The class where a way turns: up to something shared, then down to others that share it. None if it never does."""
    return next((a.end for a, b in zip(way, way[1:], strict=False) if not a.many and b.many), None)


def to_one(way):
    """Does it lead from one record to one other at most?"""
    return not any(step.many for step in way)


def told(way):
    """A way in words of the ontology: "Loan.member", or "Loan.member and Loan.book"."""
    return " and ".join(dict.fromkeys(step.word for step in way))
