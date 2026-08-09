"""PDF extraction: digital text layers, embedded figures, and page rasterizing.

For digital PDFs this uses PyMuPDF's structured output rather than plain text,
because span-level font size and weight are the strongest heading signals
available — plain ``get_text()`` throws exactly the information the structure
pass needs.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from ..text.lines import Line, Page

#: PyMuPDF span flag bits.
FLAG_ITALIC = 1 << 1
FLAG_BOLD = 1 << 4

#: Images smaller than this fraction of the page are decoration, not figures.
MIN_FIGURE_RATIO = 0.04
#: Skip images with an extreme aspect ratio — rules, borders and scan edges.
MAX_FIGURE_ASPECT = 12.0


@dataclass
class OutlineEntry:
    level: int
    title: str
    page: int  # 1-based


def open_document(path: Path) -> pymupdf.Document:
    return pymupdf.open(path)


def extract_outline(doc: pymupdf.Document) -> list[OutlineEntry]:
    """The PDF's own bookmarks — ground truth for the table of contents.

    When present this beats every heuristic, so the structure pass prefers it.
    """
    entries: list[OutlineEntry] = []
    try:
        raw = doc.get_toc(simple=True)
    except Exception:  # pragma: no cover - malformed outline
        return entries

    for item in raw:
        if len(item) < 3:
            continue
        level, title, page = item[0], item[1], item[2]
        title = " ".join(str(title).split())
        if not title or page is None or page < 1:
            continue
        entries.append(OutlineEntry(level=int(level), title=title, page=int(page)))
    return entries


def _span_text(span: dict) -> str:
    return span.get("text", "")


def extract_page_lines(page: pymupdf.Page, number: int) -> Page:
    """Pull one page's text layer into ``Line`` objects with layout intact."""
    result = Page(
        number=number,
        width=page.rect.width,
        height=page.rect.height,
        ocr=False,
    )

    try:
        data = page.get_text("dict")
    except Exception:  # pragma: no cover - damaged content stream
        return result

    for block in data.get("blocks", []):
        if block.get("type") != 0:  # 0 = text, 1 = image
            continue
        for raw_line in block.get("lines", []):
            spans = raw_line.get("spans", [])
            text = "".join(_span_text(s) for s in spans)
            text = " ".join(text.split())
            if not text:
                continue

            sizes = [float(s.get("size", 0.0)) for s in spans if s.get("text", "").strip()]
            flags = [int(s.get("flags", 0)) for s in spans if s.get("text", "").strip()]
            bbox = raw_line.get("bbox", (0, 0, 0, 0))

            # A line is bold/italic if the majority of its visible text is.
            bold = sum(1 for f in flags if f & FLAG_BOLD) > len(flags) / 2 if flags else False
            italic = sum(1 for f in flags if f & FLAG_ITALIC) > len(flags) / 2 if flags else False

            result.lines.append(
                Line(
                    text=text,
                    page=number,
                    x0=float(bbox[0]),
                    y0=float(bbox[1]),
                    x1=float(bbox[2]),
                    y1=float(bbox[3]),
                    size=max(sizes) if sizes else 0.0,
                    bold=bold,
                    italic=italic,
                )
            )

    # Reading order: top to bottom, then left to right. PyMuPDF mostly gets
    # this right already, but multi-column pages come back block-interleaved.
    result.lines.sort(key=lambda line: (round(line.y0, 1), line.x0))
    return result


def extract_page_images(doc: pymupdf.Document, page: pymupdf.Page) -> list[tuple[bytes, str]]:
    """Embedded figures worth keeping, as (bytes, media type).

    Full-page scans are excluded by the caller (those pages go to OCR); this is
    for diagrams and plates inside otherwise-digital books.
    """
    images: list[tuple[bytes, str]] = []
    page_area = max(page.rect.width * page.rect.height, 1.0)
    seen: set[int] = set()

    try:
        infos = page.get_images(full=True)
    except Exception:  # pragma: no cover
        return images

    for info in infos:
        xref = info[0]
        if xref in seen:
            continue
        seen.add(xref)

        try:
            rects = page.get_image_rects(xref)
        except Exception:  # pragma: no cover
            rects = []
        if rects:
            rect = rects[0]
            area = abs(rect.width * rect.height)
            if area / page_area < MIN_FIGURE_RATIO:
                continue
            longest, shortest = max(rect.width, rect.height), min(rect.width, rect.height)
            if shortest <= 0 or longest / shortest > MAX_FIGURE_ASPECT:
                continue

        try:
            extracted = doc.extract_image(xref)
        except Exception:  # pragma: no cover
            continue

        data = extracted.get("image")
        ext = (extracted.get("ext") or "png").lower()
        if not data or len(data) < 2048:  # thumbnails and spacers
            continue
        media_type = {"jpg": "image/jpeg", "jpeg": "image/jpeg"}.get(ext, f"image/{ext}")
        images.append((data, media_type))

    return images


def render_page(page: pymupdf.Page, dpi: int = 300) -> bytes:
    """Rasterize a page to PNG bytes for OCR."""
    zoom = dpi / 72.0
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return pixmap.tobytes("png")


def render_page_image(page: pymupdf.Page, dpi: int = 300):
    """Rasterize a page straight to a PIL image, skipping a PNG round-trip."""
    from PIL import Image

    return Image.open(io.BytesIO(render_page(page, dpi=dpi))).convert("L")


def document_metadata(doc: pymupdf.Document) -> dict[str, str]:
    """Whatever the PDF claims about itself. Often wrong, occasionally useful."""
    raw = doc.metadata or {}
    result = {}
    for key in ("title", "author", "subject", "producer", "creator"):
        value = (raw.get(key) or "").strip()
        # Producer strings leak into the title field constantly.
        if value and not value.lower().startswith(("microsoft", "adobe", "untitled")):
            result[key] = value
    return result
