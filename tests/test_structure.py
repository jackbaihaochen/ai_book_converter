"""Tests for paragraph reflow and chapter detection."""

from __future__ import annotations

from bookconv.model import BlockKind
from bookconv.text import structure
from bookconv.text.lines import Line, Page


def line(text: str, y: float, page: int = 1, x0: float = 50.0, size: float = 10.0, **kw) -> Line:
    return Line(text=text, page=page, x0=x0, y0=y, x1=x0 + 350.0, y1=y + 12.0, size=size, **kw)


def page_of(lines: list[Line], number: int = 1) -> Page:
    page = Page(number=number, width=500.0, height=800.0)
    page.lines = lines
    return page


class TestParagraphAssembly:
    def test_wrapped_lines_join_into_one_paragraph(self):
        pages = [
            page_of(
                [
                    line("The harbour filled slowly with grey light and the", 100),
                    line("boats began to shift against their moorings as the", 115),
                    line("tide turned once more.", 130),
                ]
            )
        ]
        blocks, _ = structure.assemble_blocks(pages)
        paragraphs = [b for b in blocks if b.kind is BlockKind.PARAGRAPH]
        assert len(paragraphs) == 1
        assert "grey light and the boats began" in paragraphs[0].text

    def test_indent_starts_a_new_paragraph(self):
        pages = [
            page_of(
                [
                    line("first paragraph running to the margin here", 100),
                    line("and continuing onto a second line of text", 115),
                    line("second paragraph, indented", 130, x0=62.0),
                ]
            )
        ]
        blocks, _ = structure.assemble_blocks(pages)
        assert len([b for b in blocks if b.kind is BlockKind.PARAGRAPH]) == 2

    def test_paragraph_continues_across_a_page_break(self):
        """Books wrap paragraphs over page boundaries constantly."""
        pages = [
            page_of([line("the sentence begins on one page and keeps", 700)], number=1),
            page_of([line("going straight on to the following page", 100)], number=2),
        ]
        blocks, _ = structure.assemble_blocks(pages)
        paragraphs = [b for b in blocks if b.kind is BlockKind.PARAGRAPH]
        assert len(paragraphs) == 1
        assert "keeps going straight on" in paragraphs[0].text

    def test_hyphen_joins_across_a_page_break(self):
        pages = [
            page_of([line("he consulted the corre-", 700)], number=1),
            page_of([line("ction table before answering", 100)], number=2),
        ]
        blocks, joins = structure.assemble_blocks(pages)
        assert joins == 1
        assert "correction table" in blocks[0].text


class TestHeadingDetection:
    def test_larger_isolated_line_is_a_heading(self):
        pages = [
            page_of(
                [
                    line("Chapter 1. The Harbour", 100, size=18.0, bold=True),
                    line("body text at the usual size begins here", 140),
                    line("and continues across a second line", 155),
                ]
            )
        ]
        blocks, _ = structure.assemble_blocks(pages)
        assert blocks[0].kind is BlockKind.HEADING
        assert "Chapter 1" in blocks[0].text

    def test_body_text_is_not_a_heading(self):
        pages = [
            page_of(
                [
                    line("this is ordinary running text of the book", 100),
                    line("carrying on in the same size and weight", 115),
                ]
            )
        ]
        blocks, _ = structure.assemble_blocks(pages)
        assert all(b.kind is not BlockKind.HEADING for b in blocks)


class TestChapterSplitting:
    def test_splits_at_top_level_headings(self):
        pages = [
            page_of(
                [
                    line("Chapter 1. Beginnings", 100, size=18.0, bold=True),
                    line("the first chapter says something here", 140),
                    line("Chapter 2. Endings", 200, size=18.0, bold=True),
                    line("the second chapter says something else", 240),
                ]
            )
        ]
        blocks, _ = structure.assemble_blocks(pages)
        chapters = structure.blocks_to_chapters(blocks)
        assert len(chapters) == 2
        assert chapters[0].title.startswith("Chapter 1")
        assert chapters[1].title.startswith("Chapter 2")

    def test_empty_input_yields_no_chapters(self):
        assert structure.blocks_to_chapters([]) == []


class TestLanguage:
    def test_detects_english(self):
        from bookconv.model import Block, Chapter

        text = (
            "The harbour filled slowly with grey light and the boats began to "
            "shift against their moorings as the tide turned. Nobody on the quay "
            "looked up at any point during the morning."
        )
        chapter = Chapter(title="x", blocks=[Block(kind=BlockKind.PARAGRAPH, text=text)])
        assert structure.detect_language([chapter]) == "en"

    def test_falls_back_when_there_is_too_little_text(self):
        from bookconv.model import Block, Chapter

        chapter = Chapter(title="x", blocks=[Block(kind=BlockKind.PARAGRAPH, text="short")])
        assert structure.detect_language([chapter]) == "en"
