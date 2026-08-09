"""Synthetic books with known content, so conversions can be scored.

The generated PDF deliberately reproduces the artifacts this tool exists to
remove: a running header on every page, page numbers, and words split across
line breaks with hyphens.
"""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf

PAGE_WIDTH, PAGE_HEIGHT = 420.0, 620.0
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 50.0, 70.0, 60.0
BODY_SIZE, HEADING_SIZE = 10.5, 17.0
LINE_HEIGHT = 15.0

RUNNING_HEADER = "A Study of Tidal Mechanics"

CHAPTERS: list[tuple[str, list[str]]] = [
    (
        "Chapter 1. The Harbour at Dawn",
        [
            "The harbour filled slowly with grey light, and the boats began to "
            "shift against their moorings as the tide turned. Nobody on the "
            "quay looked up. They had watched this happen every morning for "
            "thirty years, and the sight had long since stopped being remarkable "
            "to any of them.",
            "Marisol counted the hulls out of habit, marking each one against a "
            "list she no longer needed to consult. Eleven boats, the same eleven "
            "as yesterday, riding progressively higher as the water climbed the "
            "stone. The measurement mattered more than the counting.",
            "What interested her was not the boats but the interval between the "
            "high marks, which had grown inconsistent over the preceding months "
            "in a way that no straightforward explanation could account for.",
        ],
    ),
    (
        "Chapter 2. Instruments and Their Limits",
        [
            "Every instrument lies a little. The trick of the discipline is not "
            "to find one that tells the truth, because none does, but to "
            "understand precisely how each of them distorts what it reports and "
            "then to correct for that distortion afterwards.",
            "The tide gauge in the outer harbour had been installed in an "
            "unfortunate position, sheltered by a breakwater that damped the "
            "shorter oscillations while leaving the longer ones untouched. Its "
            "readings were internally consistent and externally misleading.",
            "Marisol had spent an entire autumn establishing the shape of that "
            "error before she trusted a single number the gauge produced. The "
            "resulting correction table ran to fourteen pages of extraordinarily "
            "tedious arithmetic.",
            "It was, she thought, the most useful work she had ever done, and "
            "nobody would ever read it.",
        ],
    ),
    (
        "Chapter 3. What the Record Showed",
        [
            "The anomaly appeared in the fourth year of observations, and it "
            "appeared gradually enough that it could easily have been dismissed "
            "as instrumental drift by anyone less careful about the difference "
            "between the two.",
            "High water arrived progressively later than prediction, by a margin "
            "that grew from minutes to nearly half an hour over eighteen months. "
            "The pattern was smooth. Nothing about it suggested a fault.",
            "Marisol wrote to three colleagues and received three different "
            "explanations, none of which survived contact with the correction "
            "table. She filed the letters and continued measuring.",
        ],
    ),
]


def _wrap(text: str, width: float, size: float) -> list[str]:
    """Greedy wrap using the real font metrics so line breaks land naturally."""
    font = pymupdf.Font("helv")
    words = text.split()
    lines: list[str] = []
    current: list[str] = []

    for word in words:
        candidate = " ".join(current + [word])
        if font.text_length(candidate, size) <= width and current:
            current.append(word)
        elif not current:
            current = [word]
        else:
            lines.append(" ".join(current))
            current = [word]

    if current:
        lines.append(" ".join(current))
    return lines


def _hyphenate_long_lines(lines: list[str]) -> list[str]:
    """Split a word across two lines with a hyphen, as real typesetting does."""
    output: list[str] = []
    for index, line in enumerate(lines):
        # On every other line, move the tail of the last word onto the next.
        if index % 2 == 1 and index + 1 < len(lines):
            words = line.split()
            if words and len(words[-1]) >= 7:
                word = words[-1]
                split_at = len(word) // 2
                head, tail = word[:split_at], word[split_at:]
                output.append(" ".join(words[:-1] + [head + "-"]))
                lines[index + 1] = tail + " " + lines[index + 1]
                continue
        output.append(line)
    return output


def make_digital_pdf(path: Path, repeat: int = 3) -> dict:
    """Write a multi-chapter PDF with a text layer, outline, headers and page numbers.

    ``repeat`` lengthens each chapter. Running-header detection is a statistic
    over pages and is deliberately disabled on very short documents, so the
    fixture has to be book-length for that pass to engage at all.
    """
    doc = pymupdf.open()
    text_width = PAGE_WIDTH - 2 * MARGIN_X

    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    y = MARGIN_TOP
    page_number = 1
    outline: list[list] = []
    expected_words: list[str] = []

    def new_page() -> None:
        nonlocal page, y, page_number
        # Furniture the converter is expected to strip.
        page.insert_text(
            (MARGIN_X, MARGIN_TOP - 30), RUNNING_HEADER, fontsize=8, fontname="helv"
        )
        page.insert_text(
            (PAGE_WIDTH / 2 - 6, PAGE_HEIGHT - 30),
            str(page_number),
            fontsize=8,
            fontname="helv",
        )
        page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        page_number += 1
        y = MARGIN_TOP

    for title, base_paragraphs in CHAPTERS:
        paragraphs = base_paragraphs * repeat
        if y > MARGIN_TOP + 40:
            new_page()

        outline.append([1, title, page_number])
        page.insert_text(
            (MARGIN_X, y), title, fontsize=HEADING_SIZE, fontname="hebo"
        )
        expected_words.extend(title.split())
        y += HEADING_SIZE + 14

        for paragraph in paragraphs:
            expected_words.extend(paragraph.split())
            lines = _hyphenate_long_lines(_wrap(paragraph, text_width, BODY_SIZE))
            for index, line in enumerate(lines):
                if y > PAGE_HEIGHT - MARGIN_BOTTOM:
                    new_page()
                x = MARGIN_X + (12 if index == 0 else 0)  # first-line indent
                page.insert_text((x, y), line, fontsize=BODY_SIZE, fontname="helv")
                y += LINE_HEIGHT
            y += 4

    page.insert_text((MARGIN_X, MARGIN_TOP - 30), RUNNING_HEADER, fontsize=8, fontname="helv")
    page.insert_text(
        (PAGE_WIDTH / 2 - 6, PAGE_HEIGHT - 30), str(page_number), fontsize=8, fontname="helv"
    )

    doc.set_toc(outline)
    doc.save(str(path))
    doc.close()

    return {
        "path": path,
        "chapters": [title for title, _ in CHAPTERS],
        "words": expected_words,
        "pages": page_number,
        "header": RUNNING_HEADER,
    }


def make_scanned_pdf(source: Path, path: Path, dpi: int = 200) -> dict:
    """Rasterize a PDF into an image-only PDF — a stand-in for a scanned book.

    The text layer is gone entirely, so converting this exercises the real OCR
    path against content whose exact wording is known.
    """
    source_doc = pymupdf.open(source)
    output = pymupdf.open()
    zoom = dpi / 72.0

    for page in source_doc:
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        new_page = output.new_page(width=page.rect.width, height=page.rect.height)
        new_page.insert_image(new_page.rect, stream=io.BytesIO(pixmap.tobytes("png")))

    pages = output.page_count
    output.save(str(path))
    output.close()
    source_doc.close()

    return {"path": path, "pages": pages}
