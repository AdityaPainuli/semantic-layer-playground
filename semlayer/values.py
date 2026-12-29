"""Value types. Turns what a source holds into one form, so values from two sources can be compared."""

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal

# type: (what it is, data class, its name on the page). A data class says who may see it, and which model.
TYPES = {
    "string": ("a name or a short text", "internal", "text"),
    "int": ("a whole number", "internal", "whole number"),
    "decimal": ("a measured number, it may have a unit", "internal", "measured number"),
    "bool": ("yes or no", "internal", "yes or no"),
    "date": ("one day", "internal", "date"),
    "enum": ("one of a few fixed values", "internal", "one of a few values"),
    "money": ("an amount, with its currency", "financial", "money amount"),
    "period": ("a first and a last day", "internal", "period"),
    "masked_ref": (
        "an account, card or customer number, only the last four digits are kept",
        "identifier",
        "number, last 4 digits only",
    ),
    "person_name": ("the name of a human", "personal", "name of a person"),
}
# Some types have parts. Each part can live in a column of its own.
PARTS = {"money": {"currency": "string"}, "decimal": {"unit": "string"}, "period": {"start": "date", "end": "date"}}

CURRENCY_SIGNS = {"INR": ("rs", "rs.", "inr", "₹"), "USD": ("usd", "us$", "$"), "EUR": ("eur", "€"), "GBP": ("gbp", "£")}
TITLES = {"mr", "mrs", "ms", "miss", "dr", "shri", "smt"}
EUROPEAN = r"-?(?:\d{1,3}(?:\.\d{3})+,\d+|\d{1,3}(?:\.\d{3}){2,}|\d+,\d{1,2})"  # 1.234,50 and 12,50
NUMBER = rf"(?:{EUROPEAN}|-?\d[\d,]*(?:\.\d+)?)"
# What stands between two words. A sign at the end of a word belongs to it: A+ is not A, and C# is not C.
BETWEEN = re.compile(r"(?:(?<![^\W_])(?<![+#-])[+#-]+|[^\w+#-]|_|[+#-]+(?=[^\W_]))+")
BETWEEN_SQL = "(?:(?<![[:alnum:]+#-])[+#-]+|[^[:alnum:]+#-]|[+#-]+(?=[[:alnum:]]))+"


class NotReadable(ValueError):
    pass


def snake(text):
    return re.sub(r"\W+", "_", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text.strip())).strip("_").lower()


def pascal(text):
    return "".join(w[:1].upper() + w[1:] for w in re.split(r"[\W_]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)) if w)


def norm(text):
    """Letters and digits only, lower case. "KV-2610" and "kv 2610" are the same."""
    text = str(text).lower()
    if not text.isascii():  # a database does not take the 2 of mm² for a letter
        text = "".join(" " if unicodedata.category(c) == "No" else c for c in text)
    return BETWEEN.sub(" ", text).strip()


def norm_sql(column):
    """The same rule as norm(), for a database column."""
    return f"trim(regexp_replace(lower({column}::text), '{BETWEEN_SQL}', ' ', 'g'))"


def name_sql(column):
    """The same rule as name_norm(), for a database column."""
    return f"trim(regexp_replace({norm_sql(column)}, '\\m({'|'.join(sorted(TITLES))})\\M *', '', 'g'))"


def last4_sql(column):
    return f"right(regexp_replace({column}::text, '[^0-9]', '', 'g'), 4)"


def masked(text):
    """Every digit but the last four hidden: "NF-204417" is "NF-xx4417"."""
    hide = sum(c.isdigit() for c in text) - 4
    out = ""
    for c in text:
        out += "x" if c.isdigit() and hide > 0 else c
        hide -= c.isdigit()
    return out


def name_norm(text):
    return " ".join(w for w in norm(text).split() if w not in TITLES)


def parse_date(raw, order="DMY"):
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    text = " ".join(str(raw).split())
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    for style in ("%d %b %Y", "%d %B %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(text, style).date()
        except ValueError:
            pass
    found = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", text)
    if not found:
        raise NotReadable(f"'{text}' is not a date")
    a, b, year = map(int, found.groups())
    return date(year, *((b, a) if order == "DMY" else (a, b)))


def to_number(text):
    """1,234.50 as well as 1.234,50. A comma with one or two digits after it marks no thousands."""
    if re.fullmatch(EUROPEAN, text):
        text = text.replace(".", "").replace(",", ".")
    return Decimal(text.replace(",", ""))


def parse_money(raw, locale):
    text = str(raw).strip()
    found = re.fullmatch(rf"(?P<before>[^\d-]*)(?P<number>{NUMBER})(?P<after>\D*)", text)
    if not found:
        raise NotReadable(f"'{text}' is not an amount")
    sign = (found["before"].strip() or found["after"].strip()).lower()
    currency = next((c for c, signs in CURRENCY_SIGNS.items() if sign in signs), None) if sign else locale.get("currency")
    if not currency:
        raise NotReadable(f"'{text}' has a sign this mapping does not know")
    return to_number(found["number"]), currency


def parse(kind, raw, locale):
    """One raw value as {part: value}. The part "" is the value itself. Empty means there was nothing to read."""
    if raw is None or str(raw).strip() == "":
        return {}
    text = " ".join(str(raw).split())
    if kind == "money":
        amount, currency = parse_money(raw, locale)
        return {"": amount, "currency": currency}
    if kind == "decimal":
        found = re.fullmatch(rf"({NUMBER})\s*(\D*)", text)
        if not found:
            raise NotReadable(f"'{text}' is not a number")
        return {"": to_number(found[1])} | ({"unit": found[2].strip()} if found[2].strip() else {})
    if kind == "int":
        return {"": int(text.replace(",", ""))}
    if kind == "date":
        return {"": parse_date(raw, locale.get("date_order", "DMY"))}
    if kind == "period":
        ends = re.split(r"\s+(?:to|-|–|until)\s+", text)
        if len(ends) != 2:
            raise NotReadable(f"'{text}' is not a first and a last day")
        start, end = (parse_date(e, locale.get("date_order", "DMY")) for e in ends)
        return {"start": start, "end": end}
    if kind == "masked_ref":
        digits = re.sub(r"\D", "", text)
        if len(digits) < 4:
            raise NotReadable(f"'{text}' has fewer than four digits")
        return {"": digits[-4:]}
    if kind == "bool":
        return {"": norm(text) in ("true", "t", "yes", "y", "1")}
    return {"": text}


def from_text(kind, text):
    """A stored value back from our own Postgres, where every value is text in one fixed form."""
    if kind in ("money", "decimal"):
        return Decimal(text)
    if kind == "date":
        return date.fromisoformat(text)
    return int(text) if kind == "int" else text == "True" if kind == "bool" else text


def fits(kind, samples, locale):
    """How many samples can be read as this type."""
    good = 0
    for raw in samples:
        try:
            good += bool(parse(kind, raw, locale))
        except (NotReadable, ValueError):
            pass
    return good


def show(value, currency=None):
    """A value for a person to read."""
    if isinstance(value, Decimal):
        sign = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}.get(currency, f"{currency} " if currency else "")
        return f"{sign}{value:,.2f}" if currency else f"{value.normalize():,f}"
    if isinstance(value, date):
        return f"{value.day} {value:%b %Y}"
    return str(value)
