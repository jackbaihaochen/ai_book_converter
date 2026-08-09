"""Core document model.

Every input format converges on a ``Document`` before anything downstream
touches it. The PDF path, the OCR path and the existing-ebook path all end
here, which is what stops this from becoming three parallel converters.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class BlockKind(str, Enum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    QUOTE = "quote"
    LIST_ITEM = "list_item"
    IMAGE = "image"
    FOOTNOTE = "footnote"
    PAGEBREAK = "pagebreak"


@dataclass
class Block:
    """One semantic chunk of a book."""

    kind: BlockKind
    text: str = ""
    #: Heading depth, 1-6. Only meaningful for HEADING blocks.
    level: int = 0
    #: Source page number (1-based), used for diagnostics and page-list nav.
    page: int | None = None
    #: For IMAGE blocks: raw bytes plus a media type.
    image_data: bytes | None = None
    image_media_type: str = "image/jpeg"
    alt: str = ""

    def is_empty(self) -> bool:
        if self.kind is BlockKind.IMAGE:
            return not self.image_data
        if self.kind is BlockKind.PAGEBREAK:
            return False
        return not self.text.strip()


@dataclass
class Chapter:
    title: str
    blocks: list[Block] = field(default_factory=list)
    #: Nesting depth for the table of contents (1 = top level).
    level: int = 1

    @property
    def text(self) -> str:
        return "\n\n".join(b.text for b in self.blocks if b.text.strip())

    def word_count(self) -> int:
        return sum(len(b.text.split()) for b in self.blocks)


@dataclass
class Metadata:
    title: str = ""
    authors: list[str] = field(default_factory=list)
    language: str = "en"
    publisher: str = ""
    published: str = ""
    isbn: str = ""
    description: str = ""
    series: str = ""
    series_index: float | None = None
    cover_data: bytes | None = None
    cover_media_type: str = "image/jpeg"
    #: Where the metadata came from, e.g. "openlibrary", "pdf", "filename".
    source: str = ""

    @property
    def author_string(self) -> str:
        if not self.authors:
            return "Unknown"
        if len(self.authors) == 1:
            return self.authors[0]
        return ", ".join(self.authors[:-1]) + " & " + self.authors[-1]

    def file_as(self) -> str:
        """Kindle sorts the library by this, so "King, Stephen" not "Stephen King"."""
        if not self.authors:
            return "Unknown"
        parts = self.authors[0].strip().split()
        if len(parts) < 2:
            return self.authors[0]
        return f"{parts[-1]}, {' '.join(parts[:-1])}"


@dataclass
class QualityReport:
    """Surfaced after a conversion so you know if a book came out clean."""

    source_kind: str = ""
    pages_total: int = 0
    pages_ocred: int = 0
    ocr_backend: str = ""
    ocr_confidence: float | None = None
    low_confidence_pages: list[int] = field(default_factory=list)
    chapters: int = 0
    words: int = 0
    images: int = 0
    headers_stripped: int = 0
    hyphens_joined: int = 0
    toc_source: str = ""
    metadata_source: str = ""
    validation: str = "not run"
    warnings: list[str] = field(default_factory=list)

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)


@dataclass
class Document:
    metadata: Metadata = field(default_factory=Metadata)
    chapters: list[Chapter] = field(default_factory=list)
    report: QualityReport = field(default_factory=QualityReport)

    def word_count(self) -> int:
        return sum(c.word_count() for c in self.chapters)

    def prune_empty(self) -> None:
        """Drop empty blocks, then chapters left with no real content."""
        for chapter in self.chapters:
            chapter.blocks = [b for b in chapter.blocks if not b.is_empty()]
        self.chapters = [
            c
            for c in self.chapters
            if c.blocks and any(b.kind is not BlockKind.PAGEBREAK for b in c.blocks)
        ]
