"""Reads the text layer of a PDF as pieces of text with their place on the page. No model."""

import re
from dataclasses import dataclass

import pdfplumber

ENGINE = "reader.pdf_text@1"


@dataclass(frozen=True)
class Piece:
    page: int
    line: int
    text: str
    box: tuple  # left, top, right, bottom

    @property
    def label(self):
        """The text before a colon, if the piece is "label: value"."""
        found = re.match(r"([^:]{2,40}):\s*\S", self.text)
        return found and found[1].strip()

    @property
    def after(self):
        return self.text.partition(":")[2].strip()


def read(path):
    """The pieces of every page, top to bottom. Words with a wide gap between them are separate pieces."""
    pieces = []
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            lines = []
            for word in sorted(page.extract_words(extra_attrs=["size"]), key=lambda w: (round(w["bottom"]), w["x0"])):
                if lines and abs(lines[-1][-1]["bottom"] - word["bottom"]) < 3:
                    lines[-1].append(word)
                else:
                    lines.append([word])
            for n, line in enumerate(lines):
                group = []
                for word in sorted(line, key=lambda w: w["x0"]):
                    if group and word["x0"] - group[-1]["x1"] > group[-1]["size"]:
                        pieces.append(join(number, n, group))
                        group = []
                    group.append(word)
                pieces.append(join(number, n, group))
    return pieces


def join(page, line, words):
    box = (
        min(w["x0"] for w in words),
        min(w["top"] for w in words),
        max(w["x1"] for w in words),
        max(w["bottom"] for w in words),
    )
    return Piece(page, line, " ".join(w["text"] for w in words), tuple(round(v, 1) for v in box))


def text(pieces):
    """The page as plain lines, in reading order."""
    lines = {}
    for p in pieces:
        lines.setdefault((p.page, p.line), []).append(p.text)
    return "\n".join("   ".join(parts) for _, parts in sorted(lines.items()))


def right_of(pieces, piece):
    same = [p for p in pieces if (p.page, p.line) == (piece.page, piece.line) and p.box[0] > piece.box[2]]
    return min(same, key=lambda p: p.box[0], default=None)


def below(pieces, piece):
    height = piece.box[3] - piece.box[1]
    under = [
        p
        for p in pieces
        if p.page == piece.page and abs(p.box[0] - piece.box[0]) < 3 and 0 < p.box[1] - piece.box[1] < 4 * height
    ]
    return min(under, key=lambda p: p.box[1], default=None)
