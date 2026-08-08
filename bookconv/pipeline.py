"""Conversion orchestration, shared by the CLI and the web UI.

The whole flow is: work out what the file is, get text out of it (from a text
layer where one exists, from OCR where it does not), repair the page-shaped
artifacts, recover chapters, attach metadata, and write an EPUB.
"""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config as config_module
from .epub import build as epub_build
from .inputs import detect as detect_module
from .inputs import ebook, images, pdf
from .inputs.detect import Format, PageKind
from .meta import lookup as meta_lookup
from .model import Document, Metadata
from .ocr import registry as ocr_registry
from .ocr.base import OcrError
from .ocr.tesseract import LOW_CONFIDENCE
from .text import cleanup, structure
from .text.lines import Page

#: message, fraction complete (0-1)
ProgressFn = Callable[[str, float], None]


@dataclass
class Options:
    ocr: str = "auto"
    language: str = "eng"
    dpi: int = 300
    jobs: int = 4
    lookup: bool = True
    title: str = ""
    author: str = ""
    #: Cap on pages processed, for trying a book out quickly.
    max_pages: int = 0
    keep_work: bool = False
    validate: bool = True


@dataclass
class ConversionResult:
    document: Document
    output: Path
    work_dir: Path | None = None
    warnings: list[str] = field(default_factory=list)


def _noop(message: str, fraction: float) -> None:  # pragma: no cover
    pass


def _ocr_pages(
    source_pages: list[tuple[int, object]],
    backend,
    language: str,
    jobs: int,
    progress: ProgressFn,
    start: float,
    span: float,
) -> tuple[list[Page], list[float], list[int]]:
    """OCR a batch of page images, in parallel, preserving page order."""
    results: dict[int, Page] = {}
    confidences: list[float] = []
    low: list[int] = []
    total = len(source_pages) or 1
    done = 0

    def run(item: tuple[int, object]) -> tuple[int, object]:
        number, image = item
        return number, backend.recognize(image, number, language)

    # Tesseract shells out and cloud backends are IO-bound, so threads are the
    # right tool here — neither is holding the GIL while it works.
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        for number, result in pool.map(run, source_pages):
            page = Page(number=number, ocr=True)
            page.lines = result.lines
            page.width = result.width
            page.height = result.height
            if not page.height and result.lines:
                # Backend reported no geometry; fall back to the text extent,
                # which understates short pages but is better than zero.
                page.width = max(line.x1 for line in result.lines) * 1.12
                page.height = max(line.y1 for line in result.lines) * 1.06
            results[number] = page

            if result.confidence is not None:
                confidences.append(result.confidence)
                if result.confidence < LOW_CONFIDENCE:
                    low.append(number)

            done += 1
            progress(
                f"OCR page {done}/{total}",
                start + span * (done / total),
            )

    return [results[key] for key in sorted(results)], confidences, low


def _load_pdf(
    path: Path,
    options: Options,
    cfg: config_module.Config,
    document: Document,
    progress: ProgressFn,
) -> tuple[list[Page], list]:
    """Extract a PDF: digital text where it exists, OCR where it does not."""
    detection = detect_module.detect(path)
    report = document.report
    report.source_kind = detection.summary
    report.pages_total = detection.pages

    if detection.encrypted:
        raise RuntimeError(
            "this PDF is password protected — remove the password first "
            "(e.g. with qpdf --decrypt) and try again"
        )

    doc = pdf.open_document(path)
    outline = pdf.extract_outline(doc)
    if outline:
        report.toc_source = "pdf outline"

    page_count = doc.page_count
    if options.max_pages:
        page_count = min(page_count, options.max_pages)

    pages: list[Page] = []
    to_ocr: list[tuple[int, object]] = []

    progress("reading pages", 0.05)

    with doc:
        for index in range(page_count):
            page = doc[index]
            number = index + 1
            kind = detection.page_kinds[index] if index < len(detection.page_kinds) else PageKind.DIGITAL

            if kind is PageKind.SCANNED:
                to_ocr.append((number, pdf.render_page_image(page, dpi=options.dpi)))
                continue
            if kind is PageKind.BLANK:
                continue

            extracted = pdf.extract_page_lines(page, number)
            extracted.images = pdf.extract_page_images(doc, page)
            report.images += len(extracted.images)
            pages.append(extracted)

            if index % 25 == 0:
                progress(f"reading page {number}/{page_count}", 0.05 + 0.15 * (index / page_count))

        pdf_meta = pdf.document_metadata(doc)

    if to_ocr:
        backend, note = ocr_registry.select(options.ocr, cfg)
        if backend is None:
            report.warn(
                f"{len(to_ocr)} scanned page(s) skipped because OCR is disabled — "
                "the EPUB will be missing that text"
            )
        else:
            report.ocr_backend = backend.name
            progress(f"OCR: {note}", 0.2)
            ocr_pages, confidences, low = _ocr_pages(
                to_ocr, backend, options.language, options.jobs, progress, 0.2, 0.5
            )
            pages.extend(ocr_pages)
            report.pages_ocred = len(ocr_pages)
            if confidences:
                report.ocr_confidence = sum(confidences) / len(confidences)
            report.low_confidence_pages = low
            if low:
                report.warn(
                    f"{len(low)} page(s) OCR'd below {LOW_CONFIDENCE:.0f}% confidence "
                    f"(first: p{low[0]}) — consider --dpi 400, or a cloud OCR backend"
                )

    pages.sort(key=lambda p: p.number)

    if pdf_meta:
        if pdf_meta.get("title") and not document.metadata.title:
            document.metadata.title = pdf_meta["title"]
        if pdf_meta.get("author") and not document.metadata.authors:
            document.metadata.authors = [pdf_meta["author"]]

    return pages, outline


def _load_images(
    path: Path,
    fmt: Format,
    options: Options,
    cfg: config_module.Config,
    document: Document,
    progress: ProgressFn,
) -> list[Page]:
    """Pixel-only inputs — every page goes to OCR."""
    report = document.report
    report.source_kind = f"{fmt.value} (page images)"

    backend, note = ocr_registry.select(options.ocr, cfg)
    if backend is None:
        raise RuntimeError(
            f"{fmt.value} input is page images only — OCR cannot be disabled for it"
        )
    report.ocr_backend = backend.name
    progress(f"OCR: {note}", 0.1)

    batch = list(images.iter_images(path, fmt))
    if options.max_pages:
        batch = batch[: options.max_pages]
    report.pages_total = len(batch)

    pages, confidences, low = _ocr_pages(
        batch, backend, options.language, options.jobs, progress, 0.1, 0.6
    )
    report.pages_ocred = len(pages)
    if confidences:
        report.ocr_confidence = sum(confidences) / len(confidences)
    report.low_confidence_pages = low
    return pages


def _resolve_metadata(
    path: Path,
    document: Document,
    options: Options,
    progress: ProgressFn,
) -> None:
    """Fill in title, author and cover: explicit flags, then filename, then online."""
    metadata = document.metadata
    guessed = meta_lookup.from_filename(path)

    if not metadata.title:
        metadata.title = guessed.title
    if not metadata.authors:
        metadata.authors = guessed.authors
    if not metadata.published:
        metadata.published = guessed.published
    metadata.source = metadata.source or "filename"

    # Explicit flags beat everything, including the online lookup.
    if options.title:
        metadata.title = options.title
    if options.author:
        metadata.authors = [options.author]

    if options.lookup and metadata.title:
        progress("looking up metadata", 0.78)
        found = meta_lookup.lookup(
            metadata.title, metadata.authors[0] if metadata.authors else ""
        )
        if found:
            locked_title = metadata.title if options.title else ""
            locked_authors = metadata.authors if options.author else []
            merged = meta_lookup.merge(metadata, found)
            if locked_title:
                merged.title = locked_title
            if locked_authors:
                merged.authors = locked_authors
            document.metadata = merged
        else:
            document.report.warn("no online metadata match — using the filename guess")

    document.report.metadata_source = document.metadata.source or "filename"


def convert(
    source: Path,
    output: Path | None = None,
    options: Options | None = None,
    cfg: config_module.Config | None = None,
    progress: ProgressFn | None = None,
) -> ConversionResult:
    """Convert ``source`` into a Kindle-ready EPUB at ``output``."""
    source = Path(source)
    options = options or Options()
    cfg = cfg or config_module.load()
    progress = progress or _noop

    if not source.exists():
        raise FileNotFoundError(f"no such file: {source}")

    document = Document()
    work_dir = Path(ebook.make_workdir())
    pages: list[Page] = []
    outline: list = []
    #: True for inputs made of pages (PDF, scans, image archives) as opposed to
    #: ebooks, which arrive with chapters already formed.
    page_based = False

    try:
        fmt = detect_module.sniff_format(source) if source.is_file() else Format.IMAGE
        progress(f"detected {fmt.value}", 0.02)

        if fmt is Format.DJVU:
            progress("converting DJVU", 0.03)
            source_pdf = images.djvu_to_pdf(source, work_dir)
            pages, outline = _load_pdf(source_pdf, options, cfg, document, progress)
            page_based = True

        elif fmt is Format.PDF:
            pages, outline = _load_pdf(source, options, cfg, document, progress)
            page_based = True

        elif fmt in (Format.EPUB, Format.MOBI, Format.AZW3, Format.FB2):
            progress("reading ebook", 0.1)
            chapters, metadata = ebook.load(source, fmt, work_dir)
            document.chapters = chapters
            document.metadata = metadata
            document.report.source_kind = fmt.value
            document.report.toc_source = "source ebook"

        elif fmt in (Format.TXT, Format.HTML):
            progress("reading text", 0.1)
            chapters, metadata = ebook.load_plain_text(source)
            document.chapters = chapters
            document.metadata = metadata
            document.report.source_kind = fmt.value

        elif fmt in (Format.CBZ, Format.CBR, Format.IMAGE) or source.is_dir():
            pages = _load_images(source, fmt, options, cfg, document, progress)
            page_based = True

        else:
            raise RuntimeError(
                f"unsupported file type: {source.name}. "
                "Supported: PDF, EPUB, MOBI, AZW3, FB2, DJVU, CBZ, TXT, HTML, images"
            )

        # Page-based inputs still need structure recovered; ebook inputs arrive
        # with chapters already formed.
        if page_based:
            if not any(page.lines for page in pages):
                raise RuntimeError(
                    "no text could be extracted. If this is a scanned book, it needs OCR: "
                    "check `bookconv info`, drop --ocr none, and make sure the right "
                    "--lang pack is installed"
                )

            progress("cleaning up page artifacts", 0.72)
            document.report.headers_stripped = cleanup.strip_running_headers(pages)
            pages = cleanup.drop_repeated_blank_pages(pages)

            progress("recovering paragraphs and chapters", 0.75)
            blocks, joins = structure.assemble_blocks(pages)
            document.report.hyphens_joined = joins

            chapters = None
            if outline:
                chapters = structure.chapters_from_outline(pages, outline, blocks)
            if chapters is None:
                document.report.toc_source = "detected headings"
                chapters = structure.blocks_to_chapters(blocks, fallback_title="Text")
            document.chapters = chapters

        document.prune_empty()

        if not document.chapters:
            raise RuntimeError("conversion produced no content")

        _resolve_metadata(source, document, options, progress)

        document.metadata.language = structure.detect_language(document.chapters)

        report = document.report
        report.chapters = len(document.chapters)
        report.words = document.word_count()
        if not report.toc_source:
            report.toc_source = "detected headings"
        if report.chapters == 1:
            report.warn(
                "only one chapter was detected — the table of contents will be flat"
            )

        if output is None:
            output = source.with_suffix(".epub")
            if output.resolve() == source.resolve():
                output = source.with_name(source.stem + "-converted.epub")
        output = Path(output)

        progress("writing EPUB", 0.9)
        epub_build.build(document, output)

        if options.validate:
            progress("validating", 0.97)
            report.validation = epub_build.validate(output)

        progress("done", 1.0)
        return ConversionResult(
            document=document,
            output=output,
            work_dir=work_dir if options.keep_work else None,
            warnings=list(report.warnings),
        )

    finally:
        if not options.keep_work:
            shutil.rmtree(work_dir, ignore_errors=True)


def inspect(source: Path, sample: int = 40) -> dict:
    """Diagnose a file without converting it — what `bookconv info` prints."""
    source = Path(source)
    detection = detect_module.detect(source, sample=sample)

    info = {
        "path": str(source),
        "size_mb": round(source.stat().st_size / 1_048_576, 1) if source.is_file() else 0,
        "format": detection.format.value,
        "summary": detection.summary,
        "pages": detection.pages,
        "scanned_sample": detection.scanned_pages,
        "needs_ocr": detection.is_scanned,
        "has_outline": detection.has_outline,
        "encrypted": detection.encrypted,
        "note": detection.note,
    }

    if detection.format is Format.PDF and detection.pages:
        import pymupdf

        with pymupdf.open(source) as doc:
            if not doc.needs_pass:
                sample_text = " ".join(
                    doc[i].get_text("text") or ""
                    for i in range(min(5, doc.page_count))
                )[:3000]
                if len(sample_text.split()) > 20:
                    try:
                        import py3langid

                        info["language"] = str(py3langid.classify(sample_text)[0])
                    except Exception:
                        pass

    guess = meta_lookup.from_filename(source)
    info["guessed_title"] = guess.title
    info["guessed_author"] = guess.authors[0] if guess.authors else ""

    tesseract_ok = shutil.which("tesseract") is not None
    info["tesseract"] = "installed" if tesseract_ok else "not installed"
    info["calibre"] = "installed" if ebook.calibre_available() else "not installed"

    return info
