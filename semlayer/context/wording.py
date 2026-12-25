"""How a record, a word and a filter are written for a person."""

from semlayer.values import norm, show


def names_of(domain, cls):
    """The words that tell a person which record this is: the key, through its links, with names as written."""
    refs, out = domain.refs(cls), []
    key = domain.classes[cls]["identity"]["key"]
    for word in key or [*(w for w, k in domain.words(cls, 0).items() if k in ("date", "money", "enum")), *refs]:
        if word in refs:
            out += [f"{word}.{w}" for w in names_of(domain, refs[word])]
        else:
            derived = domain.field(cls, word).get("derived")
            out.append(derived["args"][0]["path"] if derived else word)
    return out


def describe(world, cls, record):
    out = []
    for word in names_of(world.domain, cls):
        value, kind = world.value(cls, record, word), world.domain.type_of(cls, word)
        if value is None:
            continue
        if kind == "period":
            out.append(f"{show(value[0])} to {show(value[1])}")
        else:
            out.append(f"no. ..{value}" if kind == "masked_ref" else show(value, record.get(f"{word}.currency")))
    return ", ".join(out)


def writer(domain, cls, word):
    """How a value of this word is written: ₹10.00 for money, 10 kg for a measured number."""
    money = domain.type_of(cls, word) == "money"

    def write(value, unit):
        return show(value, unit) if money or unit is None else f"{show(value)} {unit}"

    return write


def spoken(domain, request):
    """The filters of a request, for a person: ("late ", " for Some Company, due date before 24 Dec 2026")."""
    state, out = "", []
    for word, test, value in request["filters"]:
        name = title(word)
        if word in domain.terms_of(request["about"]):
            state += f"{'' if norm(value) == 'yes' else 'not '}{name} "
        elif test == "within":
            first, last = value
            when = show(first) if first == last else f"{show(first)} to {show(last)}"
            when = f"from {show(first)} on" if last.year > 9000 else when
            out.append(f"{name} {f'up to {show(last)}' if first.year < 1900 else when}")
        elif test == "is" and domain.type_of(request["about"], word) in ("string", "person_name", "enum"):
            out.append(str(value))
        else:
            out.append(f"{name} {'' if test == 'is' else test + ' '}{show(value)}")
    return state, f" for {', '.join(out)}" if out else ""


def title(word):
    """The last part of a word, to read: account.holder.full_name is "full name"."""
    return word.rpartition(".")[2].replace("_", " ")


def some(cls, records):
    """How many there are: "1 payment", "3 payments"."""
    return f"{len(records)} {plural(cls, len(records))}"


def plural(cls, n):
    name = "".join(f" {c.lower()}" if c.isupper() else c for c in cls).strip()
    if n == 1:
        return name
    return name[:-1] + "ies" if name.endswith("y") and name[-2] not in "aeiou" else name + ("es" if name.endswith("s") else "s")


def where(place):
    return place.get("file") or f"{place['source']}, {place['table']} {place['row']}"
