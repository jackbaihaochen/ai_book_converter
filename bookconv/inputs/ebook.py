"""Existing ebooks in: EPUB, and MOBI/AZW3/FB2 via Calibre when installed.

An EPUB that is already fine still benefits from a pass through here: many
Z-library-era EPUBs carry broken navigation, missing language tags or absent
covers, all of which degrade the Kindle reading experience.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from ..model import Block, BlockKind, Chapter, Metadata
from .detect import Format

#: Tags that carry content, mapped to block kinds.
_TAG_KINDS = {
    "h1": (BlockKind.HEADING, 1),
    "h2": (BlockKind.HEADING, 2),
    "h3": (BlockKind.HEADING, 3),
    "h4": (BlockKind.HEADING, 3),
    "h5": (BlockKind.HEADING, 3),
    "h6": (BlockKind.HEADING, 3),
    "p": (BlockKind.PARAGRAPH, 0),
    "blockquote": (BlockKind.QUOTE, 0),
    "li": (BlockKind.LIST_ITEM, 0),
    "div": (BlockKind.PARAGRAPH, 0),
}


def calibre_available() -> bool:
    return shutil.which("ebook-convert") is not None


def convert_with_calibre(path: Path, workdir: Path) -> Path:
    """Normalize a non-EPUB ebook to EPUB using Calibre's converter."""
    if not calibre_available():
        raise RuntimeError(
            f"{path.suffix} input needs Calibre's ebook-convert on PATH "
            "(https://calibre-ebook.com/download) — or convert to EPUB/PDF first"
        )

    output = workdir / (path.stem + ".epub")
    completed = subprocess.run(
        ["ebook-convert", str(path), str(output)],
        capture_output=True,
        text=True,
        timeout=900,
    )
    if completed.returncode != 0 or not output.exists():
        tail = (completed.stderr or completed.stdout or "").strip().splitlines()
        raise RuntimeError(
            "ebook-convert failed: " + (tail[-1] if tail else "unknown error")
        )
    return output


def _text_of(node) -> str:
    return " ".join(node.get_text(" ", strip=True).split())


def _walk(soup, images: dict[str, tuple[bytes, str]]) -> list[Block]:
    from bs4 import Tag

    blocks: list[Block] = []
    body = soup.body or soup
    seen_text: set[int] = set()

    for node in body.find_all(list(_TAG_KINDS) + ["img"], recursive=True):
        if not isinstance(node, Tag):
            continue

        if node.name == "img":
            source = node.get("src") or ""
            key = Path(source).name
            if key in images:
                data, media_type = images[key]
                blocks.append(
                    Block(
                        kind=BlockKind.IMAGE,
                        image_data=data,
                        image_media_type=media_type,
                        alt=node.get("alt", ""),
                    )
                )
            continue

        # A div wrapping paragraphs would duplicate their text; only take divs
        # holding text directly.
        if node.name == "div" and node.find(["p", "div", "h1", "h2", "h3"]):
            continue
        if any(id(parent) in seen_text for parent in node.parents):
            continue

        text = _text_of(node)
        if not text:
            continue
        seen_text.add(id(node))

        kind, level = _TAG_KINDS[node.name]
        blocks.append(Block(kind=kind, text=text, level=level))

    return blocks


#: Filename stems conventionally used for front-matter title and cover pages.
_TITLE_PAGE_STEMS = {"title", "titlepage", "title_page", "cover", "coverpage"}
#: Above this word count the section is real content whatever it is called.
_TITLE_PAGE_MAX_WORDS = 60


def _is_title_page(item, soup, blocks: list[Block]) -> bool:
    """Whether a section is a title/cover page rather than book content."""
    words = sum(len(block.text.split()) for block in blocks)
    if words > _TITLE_PAGE_MAX_WORDS:
        return False

    if soup.find(class_=["titlepage", "title-page", "cover"]) is not None:
        return True

    stem = Path(item.get_name()).stem.lower().replace("-", "_")
    return stem in _TITLE_PAGE_STEMS


def _spine_documents(book) -> list:
    """Content documents in reading order, excluding navigation.

    The manifest is an unordered bag, so iterating it can hand back chapters
    scrambled. The spine is the authored reading order and is the only correct
    thing to follow. The nav document and the NCX are structure, not content,
    and would otherwise show up as spurious chapters.
    """
    from ebooklib import ITEM_DOCUMENT, epub

    ordered: list = []
    seen: set[str] = set()

    for entry in getattr(book, "spine", []) or []:
        idref = entry[0] if isinstance(entry, (tuple, list)) else entry
        item = book.get_item_with_id(idref)
        if item is None or item.get_type() != ITEM_DOCUMENT:
            continue
        if isinstance(item, epub.EpubNav):
            continue
        ordered.append(item)
        seen.add(item.get_id())

    # Anything the spine forgot still belongs in the book, appended at the end.
    for item in book.get_items_of_type(ITEM_DOCUMENT):
        if item.get_id() not in seen and not isinstance(item, epub.EpubNav):
            ordered.append(item)

    return ordered


def load_epub(path: Path) -> tuple[list[Chapter], Metadata]:
    """Read an EPUB into chapters and whatever metadata it declares."""
    import warnings

    from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

    # XHTML content documents are parsed with the HTML parser on purpose: a
    # strict XML parser rejects the malformed markup that turns up constantly
    # in real-world ebooks, and losing the whole book to one unclosed tag is a
    # far worse outcome than parsing it loosely.
    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
    from ebooklib import ITEM_COVER, ITEM_DOCUMENT, ITEM_IMAGE, epub

    book = epub.read_epub(str(path), {"ignore_ncx": False})

    metadata = Metadata(source="epub")
    titles = book.get_metadata("DC", "title")
    if titles:
        metadata.title = str(titles[0][0]).strip()
    metadata.authors = [str(a[0]).strip() for a in book.get_metadata("DC", "creator") if a[0]]
    languages = book.get_metadata("DC", "language")
    if languages:
        metadata.language = str(languages[0][0]).strip() or "en"
    publishers = book.get_metadata("DC", "publisher")
    if publishers:
        metadata.publisher = str(publishers[0][0]).strip()
    dates = book.get_metadata("DC", "date")
    if dates:
        metadata.published = str(dates[0][0]).strip()

    images: dict[str, tuple[bytes, str]] = {}
    for item in book.get_items():
        if item.get_type() in (ITEM_IMAGE, ITEM_COVER):
            name = Path(item.get_name()).name
            images[name] = (item.get_content(), item.media_type or "image/jpeg")
            lowered = name.lower()
            if not metadata.cover_data and "cover" in lowered:
                metadata.cover_data = item.get_content()
                metadata.cover_media_type = item.media_type or "image/jpeg"

    chapters: list[Chapter] = []
    for item in _spine_documents(book):
        content = item.get_content()
        if not content:
            continue
        soup = BeautifulSoup(content, "lxml")
        blocks = _walk(soup, images)
        if not blocks:
            continue
        if _is_title_page(item, soup, blocks):
            # A generated title page would otherwise pile up another copy on
            # every re-conversion. The builder writes a fresh one regardless.
            continue

        title = ""
        for block in blocks:
            if block.kind is BlockKind.HEADING:
                title = block.text
                break
        if not title and soup.title and soup.title.string:
            title = soup.title.string.strip()
        if not title:
            title = f"Section {len(chapters) + 1}"

        chapters.append(Chapter(title=title, blocks=blocks, level=1))

    return chapters, metadata


def load(path: Path, fmt: Format, workdir: Path) -> tuple[list[Chapter], Metadata]:
    """Load any supported ebook format into chapters plus metadata."""
    if fmt is Format.EPUB:
        return load_epub(path)

    converted = convert_with_calibre(path, workdir)
    return load_epub(converted)


def load_plain_text(path: Path) -> tuple[list[Chapter], Metadata]:
    """Plain text and HTML, split on blank lines and obvious chapter markers."""
    raw = path.read_text(encoding="utf-8", errors="replace")

    if path.suffix.lower() in {".html", ".htm"} or raw.lstrip()[:200].lower().startswith(
        ("<!doctype html", "<html")
    ):
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(raw, "lxml")
        blocks = _walk(soup, {})
        title = soup.title.string.strip() if soup.title and soup.title.string else path.stem
        return [Chapter(title=title, blocks=blocks)], Metadata(title=title, source="html")

    from ..meta import gutenberg
    from ..text.structure import blocks_to_chapters

    metadata = Metadata(title=path.stem, source="filename")

    # Project Gutenberg files carry a licence header and footer. Left in, each
    # becomes a chapter of legal text bracketing the book.
    if gutenberg.BOILERPLATE_START in raw:
        title, author = _gutenberg_header_metadata(raw)
        if title:
            metadata.title = title
        if author:
            metadata.authors = [author]
        metadata.source = "gutenberg"
        raw = gutenberg.strip_boilerplate(raw)

    blocks = _plain_text_blocks(raw)
    chapters = blocks_to_chapters(blocks, fallback_title=metadata.title)
    return chapters or [Chapter(title=metadata.title, blocks=blocks)], metadata


def _gutenberg_header_metadata(raw: str) -> tuple[str, str]:
    """Read Title/Author out of Gutenberg's header block."""
    title = author = ""
    for line in raw[:4000].splitlines():
        lowered = line.lower()
        if not title and lowered.startswith("title:"):
            title = line.split(":", 1)[1].strip()
        elif not author and lowered.startswith("author:"):
            author = line.split(":", 1)[1].strip()
        if title and author:
            break
    return title, author


#: A heading is a short line standing alone between blank lines.
_MAX_PLAIN_HEADING_CHARS = 70


def _plain_text_blocks(raw: str) -> list[Block]:
    """Split plain text into paragraphs, promoting standalone lines to headings.

    Plain text carries no font information, so a heading can only be
    recognized by shape: a short line, alone in its paragraph, that either
    matches a chapter pattern or is set in capitals.
    """
    import re

    from ..text.structure import _looks_like_chapter_title

    blocks: list[Block] = []

    for chunk in re.split(r"\n\s*\n", raw):
        lines = [line.strip() for line in chunk.splitlines() if line.strip()]
        if not lines:
            continue

        if len(lines) == 1:
            text = lines[0]
            is_short = len(text) <= _MAX_PLAIN_HEADING_CHARS
            capitalized = text.isupper() and len(text) > 2
            if is_short and (_looks_like_chapter_title(text) or capitalized):
                blocks.append(Block(kind=BlockKind.HEADING, text=text, level=1))
                continue

        text = " ".join(" ".join(lines).split())
        if text:
            blocks.append(Block(kind=BlockKind.PARAGRAPH, text=text))

    return blocks


def make_workdir() -> Path:
    return Path(tempfile.mkdtemp(prefix="bookconv-"))
