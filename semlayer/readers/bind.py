"""Applies a signed mapping to one page: finds each printed label and takes the value next to it.

Nothing is guessed. A page that does not fit is held, with the reasons, and none of it is used.
"""

import re
from dataclasses import dataclass

import pypdfium2

from semlayer.readers import pdf_text
from semlayer.values import NotReadable, norm, parse

STAMPS = {"void", "cancelled", "draft"}


@dataclass(frozen=True)
class Found:
    record: str  # which record of the mapping, such as "account"
    word: str
    value: object
    page: int
    quote: str
    box: tuple
    matched_by: str


def bind(pieces, m, domain):
    """(values found, reasons to hold). Reads with the mapping's own labels only."""
    if not pieces:
        return [], ["no text on the page, this looks like a scan"]
    page = norm(pdf_text.text(pieces))
    clues = [*m["detect"]["titles"], *m["detect"]["phrases"]]
    if sum(f" {norm(c)} " in f" {page} " for c in clues) < m["detect"]["min_score"]:
        return [], ["unknown layout, no mapping fits this page"]
    reasons = [f"stamped {p.text}" for p in pieces if norm(p.text) in STAMPS]
    under = any(norm(x["title"]) in page and x.get("value") == "below" for x in m.get("layouts", []))
    out = []
    for key, spec in m["fields"].items():
        record, _, word = key.partition(".")
        kind = domain.type_of(m["records"][record]["class"], word)
        hits = find(pieces, spec, under)
        if len({norm(quote) for quote, _, _ in hits}) > 1:
            reasons.append(f"{word.replace('_', ' ')} is printed more than once, with different values")
            continue
        for quote, piece, how in hits[:1]:
            try:
                parts = parse(kind, quote, m["locale"])
            except (NotReadable, ValueError) as error:
                reasons.append(f"{word.replace('_', ' ')}: {error}")
                continue
            if parts.get("currency") not in (None, m["locale"]["currency"]):
                reasons.append(
                    f"{word.replace('_', ' ')} is in {parts['currency']}, this mapping expects {m['locale']['currency']}"
                )
            out += [Found(record, f"{word}.{p}" if p else word, v, piece.page, quote, piece.box, how) for p, v in parts.items()]
    return out, reasons + missing(out, m, domain)


def find(pieces, spec, under):
    """Every place where one of the labels is printed, with the value that belongs to it."""
    if "pattern" in spec:
        found = re.search(spec["pattern"], pdf_text.text(pieces), re.M)
        piece = found and next((p for p in pieces if p.text == found["value"].strip()), None)
        return [(piece.text, piece, "the first line of the page")] if piece else []
    wanted, out = {norm(label) for label in spec["labels"]}, []
    for p in pieces:
        if norm(p.label or p.text) not in wanted:
            continue
        if p.label:
            out.append((p.after, p, f'after the label "{p.label}"'))
            continue
        value = (under and pdf_text.below(pieces, p)) or pdf_text.right_of(pieces, p) or pdf_text.below(pieces, p)
        if value:
            out.append(
                (value.text, value, f'next to the label "{p.text}"' if value.line == p.line else f'under the label "{p.text}"')
            )
    return out


def missing(found, m, domain):
    """A record needs what identifies it and what the rules calculate with. Without that it is not used."""
    have, reasons = {(f.record, f.word.partition(".")[0]) for f in found}, []
    for record, about in m["records"].items():
        spec = domain.classes[about["class"]]["fields"]
        for word in (w for w, f in spec.items() if f.get("required")):
            if f"{record}.{word}" in m["fields"] and (record, word) not in have:
                reasons.append(f"no {word.replace('_', ' ')} found")
    return reasons


def verify(path, found):
    """A second PDF reader looks at the same spot. Both have to see the same text."""
    reasons, pdf = [], pypdfium2.PdfDocument(path)
    for f in found:
        page = pdf[f.page - 1]
        left, top, right, bottom = f.box
        height = page.get_height()
        seen = page.get_textpage().get_text_bounded(left - 1, height - bottom - 1, right + 1, height - top + 1)
        if norm(f.quote) not in norm(seen):
            reasons.append(f"a second reader does not see '{f.quote}' at the same place")
    pdf.close()
    return list(dict.fromkeys(reasons))


def read(path, m, domain):
    """One file: (values, reasons to hold, page text)."""
    pieces = pdf_text.read(path)
    found, reasons = bind(pieces, m, domain)
    return found, reasons + (verify(path, found) if found else []), pdf_text.text(pieces)


def as_records(found, m, domain):
    """The values of one document as linked records, each with its identity."""
    out = {}

    def one(alias):
        if alias not in out:
            record = {f.word: f.value for f in found if f.record == alias}
            for ref, to in m["records"][alias].get("links", {}).items():
                record[ref] = one(to)[0]
            out[alias] = (domain.identity(m["records"][alias]["class"], record), record)
        return out[alias]

    for alias in m["records"]:
        one(alias)
    return out
