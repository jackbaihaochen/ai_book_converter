"""Turning page-shaped text back into book-shaped text.

A book laid out on paper carries artifacts that make no sense in a reflowable
ebook: a running header on every page, page numbers, and words split across
line breaks with a hyphen. Left alone these produce an EPUB that breaks lines
where the paper did and repeats the chapter title every few hundred words.

Everything here is a pure function over lines so it can be tested directly.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

from .lines import Line, Page

#: Fraction of pages a line must appear on to count as a running header.
HEADER_THRESHOLD = 0.30
#: Fraction of page height treated as the header/footer zone.
HEADER_ZONE = 0.12
#: Ignore books too short for the repetition statistic to mean anything.
MIN_PAGES_FOR_HEADER_DETECTION = 6
#: Running headers are short labels. A long line that happens to repeat is
#: body text — a refrain, a formula, a recurring quotation — and stripping it
#: would delete content.
MAX_HEADER_WORDS = 10
#: A running header sits at essentially the same height on every page. Allowed
#: spread, as a fraction of page height.
MAX_HEADER_POSITION_SPREAD = 0.03

_ROMAN = r"(?:[ivxlcdm]+)"
_PAGE_NUMBER_RE = re.compile(
    rf"^[\s\[\(\-—–|]*(?:page\s*)?(?:\d{{1,4}}|{_ROMAN})[\s\]\)\-—–|.]*$",
    re.IGNORECASE,
)
_DIGITS_RE = re.compile(r"\d+")
_NON_WORD_RE = re.compile(r"[^\w\s]+", re.UNICODE)

#: Ligatures and typographic characters that confuse e-readers and searching.
_REPLACEMENTS = {
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "st",
    "ﬆ": "st",
    "­": "",  # soft hyphen
    "​": "",  # zero-width space
    "﻿": "",
    " ": " ",
    " ": " ",
    "\xa0": " ",
}

#: Hyphen-like characters that can end a wrapped line.
_HYPHENS = "-‐‑‒–­"


def normalize_text(text: str) -> str:
    """Expand ligatures, drop invisible characters, collapse whitespace."""
    for source, target in _REPLACEMENTS.items():
        text = text.replace(source, target)
    text = "".join(
        ch for ch in text if ch in "\n\t" or not unicodedata.category(ch).startswith("C")
    )
    return " ".join(text.split())


def is_page_number(text: str) -> bool:
    """True for a line that is nothing but a page number."""
    stripped = text.strip()
    if not stripped or len(stripped) > 12:
        return False
    return bool(_PAGE_NUMBER_RE.match(stripped))


def header_signature(text: str) -> str:
    """Normalize a line so the same header matches across pages.

    Page numbers embedded in the header ("12  THE GREAT GATSBY") vary per page,
    so digits are stripped before comparing.
    """
    lowered = text.lower()
    lowered = _DIGITS_RE.sub("", lowered)
    lowered = _NON_WORD_RE.sub(" ", lowered)
    return " ".join(lowered.split())


def find_running_headers(pages: list[Page]) -> set[str]:
    """Signatures of lines that recur in the header/footer zone across pages.

    Only the top and bottom of each page are considered — a phrase that happens
    to repeat mid-body is part of the text, not furniture.
    """
    real_pages = [p for p in pages if p.lines]
    if len(real_pages) < MIN_PAGES_FOR_HEADER_DETECTION:
        return set()

    counts: Counter[str] = Counter()
    #: Relative vertical position of each occurrence, for the consistency test.
    positions: dict[str, list[float]] = {}

    for page in real_pages:
        zone = page.height * HEADER_ZONE if page.height else 0
        candidates: list[Line] = []
        ordered = sorted(page.lines, key=lambda line: line.y0)

        if zone:
            candidates += [line for line in ordered if line.y1 <= zone]
            candidates += [line for line in ordered if line.y0 >= page.height - zone]
        else:  # no geometry (plain text input): fall back to first/last line
            candidates = [ordered[0], ordered[-1]] if len(ordered) > 1 else []

        seen_on_page: dict[str, float] = {}
        for line in candidates:
            signature = header_signature(line.text)
            if not signature or len(signature.split()) > MAX_HEADER_WORDS:
                continue
            relative = line.y0 / page.height if page.height else 0.0
            seen_on_page.setdefault(signature, relative)

        for signature, relative in seen_on_page.items():
            counts[signature] += 1
            positions.setdefault(signature, []).append(relative)

    threshold = len(real_pages) * HEADER_THRESHOLD
    headers: set[str] = set()

    for signature, count in counts.items():
        if count < threshold or len(signature) <= 2:
            continue
        seen = positions.get(signature, [])
        # Body text that happens to repeat lands wherever the pagination puts
        # it; furniture is anchored. Only geometry-bearing inputs can be tested.
        if len(seen) > 1 and any(seen):
            if max(seen) - min(seen) > MAX_HEADER_POSITION_SPREAD:
                continue
        headers.add(signature)

    return headers


def strip_running_headers(pages: list[Page], headers: set[str] | None = None) -> int:
    """Remove running headers, footers and bare page numbers. Returns the count."""
    headers = find_running_headers(pages) if headers is None else headers
    removed = 0

    for page in pages:
        zone = page.height * HEADER_ZONE if page.height else 0
        kept: list[Line] = []
        for line in page.lines:
            in_zone = (
                not zone
                or line.y1 <= zone
                or line.y0 >= page.height - zone
            )
            if in_zone and is_page_number(line.text):
                removed += 1
                continue
            if in_zone and header_signature(line.text) in headers:
                removed += 1
                continue
            kept.append(line)
        page.lines = kept

    return removed


def build_vocabulary(pages: list[Page]) -> Counter[str]:
    """Word frequencies across the whole book, used to judge hyphen joins."""
    vocabulary: Counter[str] = Counter()
    for page in pages:
        for line in page.lines:
            for word in line.text.lower().split():
                word = word.strip(".,;:!?\"'()[]{}«»“”‘’")
                if word:
                    vocabulary[word] += 1
    return vocabulary


def join_hyphenated(left: str, right: str, vocabulary: Counter[str]) -> tuple[str, bool]:
    """Join a line ending in a hyphen with the next line.

    Returns ``(joined, hyphen_removed)``. Most line-final hyphens are pure
    typesetting and the hyphen should vanish, but genuine compounds land on a
    line break too. The whole-book word frequencies settle it: if the
    hyphenated form shows up elsewhere in this book, the hyphen is real.
    """
    stripped = left.rstrip()
    if not stripped or stripped[-1] not in _HYPHENS:
        return left + " " + right, False

    head = stripped[:-1]
    tail = right.lstrip()
    if not head or not tail:
        return left + " " + right, False

    # An uppercase continuation is a proper noun ("Anglo-Saxon"), not a word
    # broken by the typesetter — keep the hyphen and close the gap.
    if tail[0].isupper() and not head[-1:].isupper():
        return stripped + tail, False

    head_word = head.split()[-1].lower().strip(".,;:!?\"'()[]{}")
    tail_word = tail.split()[0].lower().strip(".,;:!?\"'()[]{}")
    if not head_word or not tail_word:
        return head + tail, True

    hyphenated = f"{head_word}-{tail_word}"
    joined = f"{head_word}{tail_word}"

    if vocabulary.get(hyphenated, 0) > 0 and vocabulary.get(joined, 0) == 0:
        return stripped + tail, False  # a real compound: keep the hyphen

    return head + tail, True


def dehyphenate_lines(lines: list[str], vocabulary: Counter[str]) -> tuple[list[str], int]:
    """Merge hyphen-split words across a list of physical lines."""
    if not lines:
        return [], 0

    output: list[str] = []
    joins = 0
    buffer = lines[0]

    for nxt in lines[1:]:
        stripped = buffer.rstrip()
        if stripped and stripped[-1] in _HYPHENS:
            buffer, removed = join_hyphenated(buffer, nxt, vocabulary)
            if removed:
                joins += 1
        else:
            output.append(buffer)
            buffer = nxt

    output.append(buffer)
    return output, joins


def drop_repeated_blank_pages(pages: list[Page]) -> list[Page]:
    return [page for page in pages if page.lines]
