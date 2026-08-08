"""Recovering paragraphs and chapters from a stream of laid-out lines.

Two jobs. First, decide where paragraphs begin — a book's text lines are a
consequence of page width, and joining them back up is what makes the result
reflow properly on a Kindle. Second, find the chapter headings, which become
both the table of contents and the file split.

When the source PDF ships an outline, that outline wins: it is authored
metadata, and no amount of font-size heuristics beats it.
"""

from __future__ import annotations

import re
import statistics

from ..model import Block, BlockKind, Chapter
from .cleanup import build_vocabulary, dehyphenate_lines, normalize_text
from .lines import Line, Page, body_left_margin, median_font_size, median_line_gap

#: A line this much larger than body text is a heading.
HEADING_SIZE_RATIO = 1.15
#: Headings are short. Longer than this and it is a paragraph in a big font.
MAX_HEADING_CHARS = 90
#: A vertical gap this much larger than normal separates paragraphs.
PARAGRAPH_GAP_RATIO = 1.45
#: A first line indented at least this many points starts a paragraph.
INDENT_THRESHOLD = 6.0
#: A line ending this far short of the right margin ends a paragraph.
SHORT_LINE_RATIO = 0.80

_CHAPTER_RE = re.compile(
    r"^\s*(chapter|chap\.?|part|book|section|canto|volume|appendix|prologue|"
    r"epilogue|introduction|foreword|preface|afterword|conclusion|interlude)"
    r"\b[\s.:—–-]*(\d+|[ivxlcdm]+)?\s*[.:—–-]?\s*(.*)$",
    re.IGNORECASE,
)
_NUMBER_ONLY_RE = re.compile(r"^\s*(\d{1,3}|[IVXLCDM]{1,7})\s*[.:—–-]?\s*$")
_TERMINAL_RE = re.compile(r"[.!?…\"'”’»)\]]\s*$")


def _looks_like_chapter_title(text: str) -> bool:
    stripped = text.strip()
    if not stripped or len(stripped) > MAX_HEADING_CHARS:
        return False
    if _CHAPTER_RE.match(stripped):
        return True
    if _NUMBER_ONLY_RE.match(stripped):
        return True
    return False


def _is_centered(line: Line, page: Page, margin: float) -> bool:
    if not page.width:
        return False
    page_center = page.width / 2
    offset = abs(line.center_x - page_center)
    indented = line.x0 - margin
    return offset < page.width * 0.08 and indented > INDENT_THRESHOLD


def detect_headings(pages: list[Page]) -> dict[int, int]:
    """Map ``id(line)`` to heading level for every line that reads as a heading.

    Font size carries most of the signal in digital PDFs. For OCR'd pages the
    size is only an estimate from line height, so weight, isolation, centering
    and the chapter-word pattern have to carry more of the decision.
    """
    body_size = median_font_size(pages)
    margin = body_left_margin(pages)
    headings: dict[int, int] = {}

    #: Collect candidate sizes so levels can be ranked afterwards.
    candidates: list[tuple[Line, float]] = []

    for page in pages:
        gap = median_line_gap(page)
        ordered = sorted(page.lines, key=lambda line: line.y0)

        for index, line in enumerate(ordered):
            text = line.text.strip()
            if not text or len(text) > MAX_HEADING_CHARS:
                continue

            bigger = body_size > 0 and line.size >= body_size * HEADING_SIZE_RATIO
            pattern = _looks_like_chapter_title(text)
            centered = _is_centered(line, page, margin)
            all_caps = text.isupper() and len(text) > 2

            space_above = gap > 0 and index > 0 and (line.y0 - ordered[index - 1].y1) > gap * 1.2
            isolated = space_above or index == 0

            score = 0
            if bigger:
                score += 2
            if pattern:
                score += 2
            if line.bold:
                score += 1
            if centered:
                score += 1
            if all_caps:
                score += 1
            if isolated:
                score += 1
            # A heading does not end mid-sentence with a comma.
            if text.endswith(","):
                score -= 2

            if score >= 3:
                candidates.append((line, line.size if line.size else body_size))

    if not candidates:
        return headings

    # Rank distinct sizes so a book with H1 and H2 gets both, without inventing
    # six levels out of anti-aliasing noise in OCR line heights.
    sizes = sorted({round(size, 1) for _, size in candidates}, reverse=True)
    if len(sizes) > 3:
        sizes = sizes[:3]

    for line, size in candidates:
        rounded = round(size, 1)
        level = 1
        for rank, known in enumerate(sizes, start=1):
            if rounded >= known:
                level = rank
                break
        else:
            level = len(sizes)
        headings[id(line)] = min(level, 3)

    return headings


def _ends_paragraph(previous: Line, right_edge: float) -> bool:
    """A line stopping well short of the right margin, mid-sentence-complete."""
    return (
        right_edge > 0
        and previous.x1 < right_edge * SHORT_LINE_RATIO
        and bool(_TERMINAL_RE.search(previous.text))
    )


def _paragraph_breaks(
    page: Page,
    margin: float,
    headings: dict[int, int],
    previous_line: Line | None = None,
    previous_right_edge: float = 0.0,
) -> list[bool]:
    """For each line on a page, whether it starts a new paragraph.

    ``previous_line`` is the last line of the preceding page. Paragraphs run
    across page boundaries constantly, so treating every page as a fresh
    paragraph would chop the text — and would strand a hyphenated word split
    across the break.
    """
    ordered = sorted(page.lines, key=lambda line: line.y0)
    gap = median_line_gap(page)
    right_edge = max((line.x1 for line in ordered), default=0.0)
    breaks = []

    for index, line in enumerate(ordered):
        if index == 0:
            if previous_line is None:
                breaks.append(True)
                continue
            # Same tests as mid-page, minus the vertical gap, which means
            # nothing across a page boundary.
            if id(line) in headings or id(previous_line) in headings:
                breaks.append(True)
            elif previous_line.text.rstrip().endswith(tuple("-‐‑‒–")):
                breaks.append(False)  # a word split across the page break
            elif line.x0 - margin > INDENT_THRESHOLD:
                breaks.append(True)
            elif _ends_paragraph(previous_line, previous_right_edge or right_edge):
                breaks.append(True)
            else:
                breaks.append(False)
            continue

        previous = ordered[index - 1]

        if id(line) in headings or id(previous) in headings:
            breaks.append(True)
            continue

        vertical = line.y0 - previous.y0
        if gap > 0 and vertical > gap * PARAGRAPH_GAP_RATIO:
            breaks.append(True)
            continue

        if line.x0 - margin > INDENT_THRESHOLD:
            breaks.append(True)
            continue

        if _ends_paragraph(previous, right_edge):
            breaks.append(True)
            continue

        breaks.append(False)

    return breaks


def assemble_blocks(pages: list[Page]) -> tuple[list[Block], int]:
    """Flatten laid-out pages into ordered blocks. Returns ``(blocks, joins)``."""
    headings = detect_headings(pages)
    margin = body_left_margin(pages)
    vocabulary = build_vocabulary(pages)

    blocks: list[Block] = []
    total_joins = 0

    # Buffer of physical lines making up the paragraph currently being built.
    buffer: list[str] = []
    buffer_page: int | None = None

    def flush() -> None:
        nonlocal buffer, buffer_page, total_joins
        if not buffer:
            return
        merged, joins = dehyphenate_lines(buffer, vocabulary)
        total_joins += joins
        text = normalize_text(" ".join(merged))
        if text:
            blocks.append(Block(kind=BlockKind.PARAGRAPH, text=text, page=buffer_page))
        buffer = []
        buffer_page = None

    previous_line: Line | None = None
    previous_right_edge = 0.0

    for page in pages:
        ordered = sorted(page.lines, key=lambda line: line.y0)
        breaks = _paragraph_breaks(
            page, margin, headings, previous_line, previous_right_edge
        )

        for line, starts_paragraph in zip(ordered, breaks):
            level = headings.get(id(line))

            if level is not None:
                flush()
                text = normalize_text(line.text)
                if text:
                    blocks.append(
                        Block(
                            kind=BlockKind.HEADING,
                            text=text,
                            level=level,
                            page=page.number,
                        )
                    )
                continue

            if starts_paragraph:
                flush()
                buffer_page = page.number

            buffer.append(line.text)
            if buffer_page is None:
                buffer_page = page.number

        if ordered:
            previous_line = ordered[-1]
            previous_right_edge = max(line.x1 for line in ordered)

        for data, media_type in page.images:
            flush()
            blocks.append(
                Block(
                    kind=BlockKind.IMAGE,
                    image_data=data,
                    image_media_type=media_type,
                    page=page.number,
                )
            )

    flush()
    return blocks, total_joins


def blocks_to_chapters(blocks: list[Block], fallback_title: str = "Text") -> list[Chapter]:
    """Split a block stream into chapters at its top-level headings."""
    if not blocks:
        return []

    top_level = min(
        (b.level for b in blocks if b.kind is BlockKind.HEADING and b.level > 0),
        default=1,
    )

    chapters: list[Chapter] = []
    current = Chapter(title=fallback_title, level=1)
    seen_content = False

    for block in blocks:
        is_split = block.kind is BlockKind.HEADING and block.level == top_level
        if is_split:
            if seen_content and current.blocks:
                chapters.append(current)
            current = Chapter(title=block.text, level=1)
            current.blocks.append(block)
            seen_content = True
            continue

        current.blocks.append(block)
        if block.kind is not BlockKind.PAGEBREAK:
            seen_content = True

    if current.blocks:
        chapters.append(current)

    # Front matter that landed before the first heading keeps its own file, but
    # a chapter holding only its own title is a stray - fold it forward.
    merged: list[Chapter] = []
    for chapter in chapters:
        body = [b for b in chapter.blocks if b.kind is not BlockKind.HEADING]
        if not body and merged:
            merged[-1].blocks.extend(chapter.blocks)
            continue
        merged.append(chapter)

    return merged or chapters


def chapters_from_outline(
    pages: list[Page],
    outline: list,
    blocks: list[Block],
) -> list[Chapter] | None:
    """Use the PDF's own bookmarks to split, matching titles against the text.

    Returns ``None`` when the outline is unusable so the caller can fall back
    to heuristics.
    """
    usable = [entry for entry in outline if entry.level <= 2]
    if len(usable) < 2:
        return None

    # Anchor each outline entry to the first block at or after its page whose
    # text matches the entry title; fall back to the page's first block.
    def normalize(value: str) -> str:
        return re.sub(r"[^a-z0-9 ]", "", value.lower()).strip()

    starts: list[tuple[int, str]] = []
    used: set[int] = set()

    for entry in usable:
        target = normalize(entry.title)
        chosen: int | None = None
        for index, block in enumerate(blocks):
            if block.page is None or block.page < entry.page or index in used:
                continue
            if block.page > entry.page + 1:
                break
            text = normalize(block.text)
            if text and (text.startswith(target[:40]) or target.startswith(text[:40])):
                chosen = index
                break
        if chosen is None:
            for index, block in enumerate(blocks):
                if index not in used and block.page is not None and block.page >= entry.page:
                    chosen = index
                    break
        if chosen is not None and chosen not in used:
            used.add(chosen)
            starts.append((chosen, entry.title))

    if len(starts) < 2:
        return None

    starts.sort()
    chapters: list[Chapter] = []

    if starts[0][0] > 0:
        front = Chapter(title="Front Matter", level=1)
        front.blocks = blocks[: starts[0][0]]
        if any(b.kind is not BlockKind.PAGEBREAK for b in front.blocks):
            chapters.append(front)

    for position, (index, title) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(blocks)
        chapter = Chapter(title=title, level=1)
        chapter.blocks = blocks[index:end]
        # Promote the matched block to a proper heading so it renders as one.
        if chapter.blocks and chapter.blocks[0].kind is BlockKind.PARAGRAPH:
            if normalize(chapter.blocks[0].text) == normalize(title):
                chapter.blocks[0] = Block(
                    kind=BlockKind.HEADING,
                    text=title,
                    level=1,
                    page=chapter.blocks[0].page,
                )
        if chapter.blocks:
            chapters.append(chapter)

    return chapters or None


def detect_language(chapters: list[Chapter]) -> str:
    """BCP-47 language tag, which drives Kindle hyphenation and dictionaries."""
    sample = " ".join(chapter.text for chapter in chapters[:5])[:4000]
    if len(sample.split()) < 20:
        return "en"
    try:
        import py3langid

        code, _ = py3langid.classify(sample)
        return str(code)
    except Exception:
        return "en"


def estimate_reading_stats(chapters: list[Chapter]) -> dict[str, float]:
    words = sum(chapter.word_count() for chapter in chapters)
    lengths = [chapter.word_count() for chapter in chapters if chapter.word_count()]
    return {
        "words": words,
        "chapters": len(chapters),
        "median_chapter_words": statistics.median(lengths) if lengths else 0,
    }
