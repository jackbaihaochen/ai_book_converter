"""Work out what a file actually is, and whether its pages are scans.

Extensions lie — plenty of "epub" downloads are really PDFs — so format is
sniffed from magic bytes. The scanned-vs-digital call is the one that decides
whether OCR runs at all, so it is made per page: books with a digital
introduction wrapped around scanned body text are common.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

#: A page with fewer characters than this is suspicious regardless of images.
MIN_CHARS_PER_PAGE = 100
#: An image covering more of the page than this is a scan of the whole sheet.
FULL_PAGE_IMAGE_RATIO = 0.55
#: Characters per 1000 sq. points below which a page reads as empty of text.
MIN_TEXT_DENSITY = 0.12


class Format(str, Enum):
    PDF = "pdf"
    EPUB = "epub"
    MOBI = "mobi"
    AZW3 = "azw3"
    FB2 = "fb2"
    DJVU = "djvu"
    CBZ = "cbz"
    CBR = "cbr"
    TXT = "txt"
    HTML = "html"
    IMAGE = "image"
    UNKNOWN = "unknown"


class PageKind(str, Enum):
    DIGITAL = "digital"
    SCANNED = "scanned"
    BLANK = "blank"


@dataclass
class Detection:
    format: Format
    path: Path
    pages: int = 0
    page_kinds: list[PageKind] = None  # type: ignore[assignment]
    has_outline: bool = False
    encrypted: bool = False
    note: str = ""

    def __post_init__(self) -> None:
        if self.page_kinds is None:
            self.page_kinds = []

    @property
    def scanned_pages(self) -> int:
        return sum(1 for k in self.page_kinds if k is PageKind.SCANNED)

    @property
    def is_scanned(self) -> bool:
        """True when OCR is needed for a meaningful share of the book."""
        real = [k for k in self.page_kinds if k is not PageKind.BLANK]
        if not real:
            return False
        return self.scanned_pages / len(real) > 0.25

    @property
    def summary(self) -> str:
        if self.format is not Format.PDF:
            return self.format.value
        if not self.page_kinds:
            return "pdf"
        if self.scanned_pages == 0:
            return "digital pdf (has text layer)"
        real = len([k for k in self.page_kinds if k is not PageKind.BLANK]) or 1
        if self.scanned_pages == real:
            return "scanned pdf (no text layer)"
        return f"mixed pdf ({self.scanned_pages}/{real} pages scanned)"


def sniff_format(path: Path) -> Format:
    """Identify a file by content, falling back to its extension."""
    try:
        with path.open("rb") as handle:
            head = handle.read(4096)
    except OSError:
        return Format.UNKNOWN

    if head.startswith(b"%PDF"):
        return Format.PDF
    if head.startswith(b"AT&TFORM") or head[:4] == b"FORM" and b"DJV" in head[:16]:
        return Format.DJVU
    if head.startswith(b"PK\x03\x04"):
        # Zip container: EPUB declares its type in the first stored entry.
        if b"application/epub+zip" in head or b"mimetypeapplication/epub" in head:
            return Format.EPUB
        if path.suffix.lower() in {".cbz", ".zip"}:
            return Format.CBZ
        return Format.EPUB if path.suffix.lower() == ".epub" else Format.CBZ
    if head.startswith(b"Rar!"):
        return Format.CBR
    if b"BOOKMOBI" in head[:100]:
        return Format.MOBI
    if b"TPZ" in head[:8] or head[:4] == b"\xea\x44\x52\x49":
        return Format.AZW3
    if head.lstrip()[:5] == b"<?xml" and b"FictionBook" in head:
        return Format.FB2
    if head.startswith((b"\xff\xd8\xff", b"\x89PNG", b"GIF8")):
        return Format.IMAGE
    lowered = head.lstrip()[:200].lower()
    if lowered.startswith((b"<!doctype html", b"<html")):
        return Format.HTML

    by_extension = {
        ".pdf": Format.PDF,
        ".epub": Format.EPUB,
        ".mobi": Format.MOBI,
        ".prc": Format.MOBI,
        ".azw": Format.AZW3,
        ".azw3": Format.AZW3,
        ".fb2": Format.FB2,
        ".djvu": Format.DJVU,
        ".djv": Format.DJVU,
        ".cbz": Format.CBZ,
        ".cbr": Format.CBR,
        ".txt": Format.TXT,
        ".text": Format.TXT,
        ".md": Format.TXT,
        ".htm": Format.HTML,
        ".html": Format.HTML,
        ".jpg": Format.IMAGE,
        ".jpeg": Format.IMAGE,
        ".png": Format.IMAGE,
        ".tif": Format.IMAGE,
        ".tiff": Format.IMAGE,
    }
    return by_extension.get(path.suffix.lower(), Format.UNKNOWN)


def classify_pdf_page(page) -> PageKind:  # noqa: ANN001 - fitz.Page
    """Decide whether one PDF page needs OCR.

    Two signals together: how much extractable text there is relative to the
    page area, and whether a large image is sitting underneath. Either alone
    gives false positives — full-page figures in digital books, and scanned
    pages carrying a thin layer of garbage OCR from the original uploader.
    """
    text = page.get_text("text") or ""
    stripped = "".join(text.split())
    area = max(page.rect.width * page.rect.height, 1.0)
    density = len(stripped) / (area / 1000.0)

    image_area = 0.0
    try:
        for info in page.get_image_info():
            bbox = info.get("bbox")
            if bbox:
                image_area += abs(bbox[2] - bbox[0]) * abs(bbox[3] - bbox[1])
    except Exception:  # pragma: no cover - malformed image dictionaries
        pass
    image_ratio = image_area / area

    has_big_image = image_ratio >= FULL_PAGE_IMAGE_RATIO
    has_real_text = len(stripped) >= MIN_CHARS_PER_PAGE and density >= MIN_TEXT_DENSITY

    if has_real_text:
        return PageKind.DIGITAL
    if has_big_image:
        return PageKind.SCANNED
    if len(stripped) == 0:
        return PageKind.BLANK
    # Sparse text, no image: a title page or a part divider, not a scan.
    return PageKind.DIGITAL


def detect(path: Path, sample: int = 0) -> Detection:
    """Inspect ``path``. ``sample`` limits how many PDF pages are classified."""
    path = Path(path)
    fmt = sniff_format(path)
    result = Detection(format=fmt, path=path)

    if fmt is not Format.PDF:
        return result

    import pymupdf

    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # pragma: no cover - corrupt file
        result.note = f"could not open PDF: {exc}"
        return result

    with doc:
        if doc.needs_pass:
            result.encrypted = True
            result.note = "PDF is password protected"
            return result

        result.pages = doc.page_count
        result.has_outline = bool(doc.get_toc())

        indices = range(doc.page_count)
        if sample and doc.page_count > sample:
            # Even spread rather than the first N: front matter is rarely
            # representative of the body.
            step = doc.page_count / sample
            indices = [int(i * step) for i in range(sample)]

        kinds = [classify_pdf_page(doc[i]) for i in indices]

        if sample and doc.page_count > sample:
            result.page_kinds = kinds  # a representative sample
            result.note = f"classified a {len(kinds)}-page sample"
        else:
            result.page_kinds = kinds

    return result
