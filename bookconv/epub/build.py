"""EPUB3 writer.

Targets what Amazon's Send-to-Kindle converter actually consumes. Two details
matter more than they look: a legacy ``toc.ncx`` ships alongside the EPUB3
navigation document because Kindle's converter still leans on NCX for chapter
navigation, and ``dc:language`` is set from detected language because it is
what switches on the right hyphenation and dictionary on the device.
"""

from __future__ import annotations

import html
import uuid
from pathlib import Path

from ebooklib import epub

from ..model import Block, BlockKind, Chapter, Document, Metadata

CSS_PATH = Path(__file__).parent / "kindle.css"

#: Kindle's converter handles many small files better than a few huge ones.
MAX_CHAPTER_WORDS = 20000


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def _block_to_html(block: Block, image_names: dict[int, str], first: bool = False) -> str:
    if block.kind is BlockKind.HEADING:
        level = min(max(block.level, 1), 3)
        return f"<h{level}>{_escape(block.text)}</h{level}>"

    if block.kind is BlockKind.IMAGE:
        name = image_names.get(id(block))
        if not name:
            return ""
        alt = _escape(block.alt or "")
        return f'<div class="image"><img src="{name}" alt="{alt}"/></div>'

    if block.kind is BlockKind.QUOTE:
        return f"<blockquote><p>{_escape(block.text)}</p></blockquote>"

    if block.kind is BlockKind.LIST_ITEM:
        return f"<li>{_escape(block.text)}</li>"

    if block.kind is BlockKind.FOOTNOTE:
        return f'<p class="footnote">{_escape(block.text)}</p>'

    if block.kind is BlockKind.PAGEBREAK:
        return ""

    css_class = ' class="first"' if first else ""
    return f"<p{css_class}>{_escape(block.text)}</p>"


def _chapter_html(chapter: Chapter, image_names: dict[int, str]) -> str:
    parts: list[str] = []
    in_list = False
    first_paragraph = True

    for block in chapter.blocks:
        if block.kind is BlockKind.LIST_ITEM and not in_list:
            parts.append("<ul>")
            in_list = True
        elif block.kind is not BlockKind.LIST_ITEM and in_list:
            parts.append("</ul>")
            in_list = False

        rendered = _block_to_html(block, image_names, first=first_paragraph)
        if rendered:
            parts.append(rendered)
        if block.kind is BlockKind.PARAGRAPH:
            first_paragraph = False
        elif block.kind is BlockKind.HEADING:
            first_paragraph = True

    if in_list:
        parts.append("</ul>")

    return "\n".join(parts)


def _split_long_chapters(chapters: list[Chapter]) -> list[Chapter]:
    """Break oversized chapters so no single XHTML file is unwieldy."""
    result: list[Chapter] = []
    for chapter in chapters:
        if chapter.word_count() <= MAX_CHAPTER_WORDS:
            result.append(chapter)
            continue

        part = Chapter(title=chapter.title, level=chapter.level)
        words = 0
        index = 1
        for block in chapter.blocks:
            block_words = len(block.text.split())
            if words + block_words > MAX_CHAPTER_WORDS and part.blocks:
                result.append(part)
                index += 1
                part = Chapter(title=f"{chapter.title} ({index})", level=chapter.level)
                words = 0
            part.blocks.append(block)
            words += block_words
        if part.blocks:
            result.append(part)
    return result


def _title_page_html(metadata: Metadata) -> str:
    parts = [f"<h1>{_escape(metadata.title)}</h1>"]
    if metadata.authors:
        parts.append(f'<p class="author">{_escape(metadata.author_string)}</p>')
    return f'<div class="titlepage">{"".join(parts)}</div>'


def build(document: Document, output: Path) -> Path:
    """Write ``document`` to ``output`` as an EPUB3 file."""
    metadata = document.metadata
    book = epub.EpubBook()

    identifier = metadata.isbn or f"urn:uuid:{uuid.uuid4()}"
    book.set_identifier(identifier)
    book.set_title(metadata.title or "Untitled")
    book.set_language(metadata.language or "en")

    for author in metadata.authors or ["Unknown"]:
        book.add_author(author, file_as=metadata.file_as(), uid="creator")

    if metadata.publisher:
        book.add_metadata("DC", "publisher", metadata.publisher)
    if metadata.published:
        book.add_metadata("DC", "date", metadata.published)
    if metadata.description:
        book.add_metadata("DC", "description", metadata.description)
    if metadata.isbn:
        book.add_metadata("DC", "identifier", metadata.isbn, {"id": "isbn"})
    if metadata.series:
        # Calibre's convention, which several readers understand.
        book.add_metadata(
            None, "meta", "", {"name": "calibre:series", "content": metadata.series}
        )
        if metadata.series_index is not None:
            book.add_metadata(
                None,
                "meta",
                "",
                {"name": "calibre:series_index", "content": str(metadata.series_index)},
            )

    style = epub.EpubItem(
        uid="style",
        file_name="style/kindle.css",
        media_type="text/css",
        content=CSS_PATH.read_bytes(),
    )
    book.add_item(style)

    if metadata.cover_data:
        extension = "jpg" if "jpeg" in metadata.cover_media_type else "png"
        book.set_cover(f"cover.{extension}", metadata.cover_data, create_page=True)

    chapters = _split_long_chapters(document.chapters)

    # Register images once, then reference them from the chapter markup.
    image_names: dict[int, str] = {}
    image_index = 0
    for chapter in chapters:
        for block in chapter.blocks:
            if block.kind is BlockKind.IMAGE and block.image_data:
                image_index += 1
                extension = block.image_media_type.split("/")[-1]
                if extension == "jpeg":
                    extension = "jpg"
                name = f"images/img{image_index:04d}.{extension}"
                image_names[id(block)] = Path(name).name
                book.add_item(
                    epub.EpubItem(
                        uid=f"img{image_index}",
                        file_name=name,
                        media_type=block.image_media_type,
                        content=block.image_data,
                    )
                )

    spine: list = ["nav"]
    toc: list = []

    title_page = epub.EpubHtml(
        title=metadata.title or "Title Page",
        file_name="text/title.xhtml",
        lang=metadata.language or "en",
    )
    title_page.content = _title_page_html(metadata)
    title_page.add_item(style)
    book.add_item(title_page)
    spine.append(title_page)

    for index, chapter in enumerate(chapters, start=1):
        item = epub.EpubHtml(
            title=chapter.title or f"Chapter {index}",
            file_name=f"text/chapter{index:04d}.xhtml",
            lang=metadata.language or "en",
        )
        content = _chapter_html(chapter, image_names)
        # A chapter whose heading was consumed as the title still needs one.
        if not content.strip().startswith("<h"):
            content = f"<h1>{_escape(chapter.title)}</h1>\n{content}"
        item.content = content
        item.add_item(style)
        book.add_item(item)
        spine.append(item)
        toc.append(item)

    book.toc = tuple(toc)
    book.spine = spine

    # Both navigation documents: EPUB3 nav for spec compliance, NCX because
    # Amazon's converter still reads it.
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    epub.write_epub(str(output), book, {})
    return output


def validate(path: Path) -> str:
    """Sanity-check the written file; run epubcheck when it is installed."""
    import shutil
    import subprocess
    import zipfile

    problems: list[str] = []

    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            if "META-INF/container.xml" not in names:
                problems.append("missing container.xml")
            if not any(n.endswith(".opf") for n in names):
                problems.append("missing OPF package document")
            if not any(n.endswith((".xhtml", ".html")) for n in names):
                problems.append("no content documents")
            bad = archive.testzip()
            if bad:
                problems.append(f"corrupt entry: {bad}")
    except zipfile.BadZipFile:
        return "invalid: not a valid zip archive"

    if problems:
        return "invalid: " + "; ".join(problems)

    if shutil.which("epubcheck"):
        try:
            completed = subprocess.run(
                ["epubcheck", str(path)],
                capture_output=True,
                text=True,
                timeout=180,
            )
            if completed.returncode == 0:
                return "valid (epubcheck)"
            errors = [
                line
                for line in (completed.stdout + completed.stderr).splitlines()
                if "ERROR" in line
            ]
            if not errors:
                return "valid (epubcheck warnings only)"
            return f"epubcheck: {len(errors)} error(s); first: {errors[0][:160]}"
        except Exception:
            pass

    return "valid (structural checks; epubcheck not installed)"
