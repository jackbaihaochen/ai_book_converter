"""The OCR backend contract.

Backends are interchangeable: each takes a page image and returns ``Line``
objects with geometry, so everything downstream (header stripping, paragraph
reflow, heading detection) works the same whether the text came from Tesseract
running locally or from a cloud model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..text.lines import Line


@dataclass
class OcrResult:
    lines: list[Line]
    #: Mean per-word confidence 0-100, or None when the backend reports none.
    confidence: float | None = None
    backend: str = ""
    #: Dimensions of the recognized page image, in the same coordinate space as
    #: the line boxes. Header/footer zones are a fraction of page height, so
    #: this has to be the real page — inferring it from the text extent
    #: collapses the zone on short pages (a chapter's last page) and leaves
    #: their running headers in place.
    width: float = 0.0
    height: float = 0.0

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


@runtime_checkable
class OcrBackend(Protocol):
    name: str

    def available(self) -> tuple[bool, str]:
        """Whether this backend can run, and why not if it cannot."""

    def recognize(self, image, page_number: int, language: str) -> OcrResult:
        """Recognize one page image (a PIL ``Image``)."""


class OcrError(RuntimeError):
    pass
