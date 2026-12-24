"""Connector for a folder of PDFs. Each file is read once with the signed mapping and stored on our side."""

import hashlib
import re
from collections import Counter

from semlayer.readers import pdf_text
from semlayer.values import norm

HEADING = "Heading"  # the first line of a page. It has no label of its own


class Documents:
    connector, mode, trust, engine = "documents", "on_change", 3, pdf_text.ENGINE

    def __init__(self, id, folder):
        self.id, self.folder = id, folder

    def files(self):
        return sorted(self.folder.glob("*.pdf"))

    @staticmethod
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def snapshot(self):
        return {p.name: self.sha(p) for p in self.files()}

    def profile(self):
        """Read the pages, find the printed labels with their values, and group the files by layout."""
        layouts = []
        for path in self.files():
            pieces = pdf_text.read(path)
            fields = find_fields(pieces)
            labels = {norm(f["label"]) for f in fields}
            like = next((x for x in layouts if len(labels & x["labels"]) >= 0.6 * len(labels | x["labels"])), None)
            if not like:
                like = {"title": title(pieces), "labels": labels, "files": {}}
                layouts.append(like)
            like["files"][path.name] = fields
        out = []
        for x in layouts:
            names = sorted(x["files"])
            # The last file of a layout is held back: it tests the mapping later and never shapes it.
            training = names[:-1] or names
            seen = {}
            for name in training:
                for f in x["files"][name]:
                    seen.setdefault(f["label"], {"where": f["where"], "samples": []})["samples"].append(f["value"])
            out.append(
                {"title": x["title"], "training": training, "held_back": [n for n in names if n not in training], "labels": seen}
            )
        return {"layouts": out}


def title(pieces):
    """The line under the heading, where a form says what it is."""
    lines = pdf_text.text(pieces).splitlines()
    return lines[1] if len(lines) > 1 else ""


def find_fields(pieces):
    """Printed labels and the value that belongs to each. Works on layout alone, it knows no label."""
    lines = {}
    for p in pieces:
        lines.setdefault((p.page, p.line), []).append(p)
    rows = [lines[k] for k in sorted(lines)]
    found, used = [], set()
    if rows:
        found.append({"label": HEADING, "value": rows[0][0].text, "where": "heading"})
    for n, row in enumerate(rows[1:], 1):
        below = rows[n + 1] if n + 1 < len(rows) else []
        # Labels in one row, their values in the next: no digits above, mostly digits below, same left edges.
        if (
            len(row) > 1
            and len(row) == len(below)
            and all(abs(a.box[0] - b.box[0]) < 3 for a, b in zip(row, below, strict=True))
            and not any(re.search(r"\d", p.text) for p in row)
            and sum(bool(re.search(r"\d", p.text)) for p in below) * 2 > len(below)
        ):
            found += [{"label": a.text, "value": b.text, "where": "below"} for a, b in zip(row, below, strict=True)]
            used.update(below)
            continue
        if row[0] in used:
            continue
        for p in row:
            if p.label:
                found.append({"label": p.label, "value": p.after, "where": "after"})
        if len(row) == 2 and not any(p.label for p in row):
            found.append({"label": row[0].text, "value": row[1].text, "where": "right"})
    twice = {k for k, c in Counter(f["label"] for f in found).items() if c > 1}
    return [f for f in found if f["label"] not in twice]
