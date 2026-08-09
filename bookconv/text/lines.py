"""Intermediate representation shared by every extractor.

PDF text extraction and OCR both produce ``Page``/``Line`` objects, so the
cleanup and structure passes are written once and work identically whether the
text came from a digital text layer or from recognizing pixels.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field


@dataclass
class Line:
    text: str
    page: int
    #: Bounding box in page coordinates, origin top-left.
    x0: float = 0.0
    y0: float = 0.0
    x1: float = 0.0
    y1: float = 0.0
    #: Font size for digital text; estimated cap height for OCR.
    size: float = 0.0
    bold: bool = False
    italic: bool = False
    #: OCR confidence 0-100, or None for digital text.
    confidence: float | None = None

    @property
    def height(self) -> float:
        return max(self.y1 - self.y0, 0.0)

    @property
    def width(self) -> float:
        return max(self.x1 - self.x0, 0.0)

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Page:
    number: int
    width: float = 0.0
    height: float = 0.0
    lines: list[Line] = field(default_factory=list)
    #: True when this page's text came from OCR rather than a text layer.
    ocr: bool = False
    images: list[tuple[bytes, str]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


def median_font_size(pages: list[Page]) -> float:
    """Body-text font size, used as the baseline for heading detection."""
    sizes = [line.size for page in pages for line in page.lines if line.size > 0]
    return statistics.median(sizes) if sizes else 0.0


def median_line_gap(page: Page) -> float:
    """Typical vertical distance between consecutive baselines on a page.

    Paragraph detection keys off lines that sit further apart than this.
    """
    gaps = []
    ordered = sorted(page.lines, key=lambda line: line.y0)
    for previous, current in zip(ordered, ordered[1:]):
        gap = current.y0 - previous.y0
        if 0 < gap < page.height / 2:
            gaps.append(gap)
    return statistics.median(gaps) if gaps else 0.0


def body_left_margin(pages: list[Page]) -> float:
    """The x-coordinate most lines start at — the text block's left edge.

    Indented first lines and centered headings are both detected relative to
    this, so it has to be a mode rather than a minimum (a single stray
    marginal note would wreck a minimum).
    """
    starts = [round(line.x0) for page in pages for line in page.lines]
    if not starts:
        return 0.0
    try:
        return float(statistics.mode(starts))
    except statistics.StatisticsError:
        return float(min(starts))
