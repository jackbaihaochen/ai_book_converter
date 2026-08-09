"""Tests for the page-artifact repair pass."""

from __future__ import annotations

from collections import Counter

import pytest

from bookconv.text import cleanup
from bookconv.text.lines import Line, Page


def make_page(number: int, texts: list[str], height: float = 800.0) -> Page:
    """A page with evenly stacked lines, header at top and footer at bottom."""
    page = Page(number=number, width=500.0, height=height)
    step = (height - 100) / max(len(texts), 1)
    for index, text in enumerate(texts):
        y = 20.0 if index == 0 else 60.0 + index * step
        page.lines.append(
            Line(text=text, page=number, x0=50.0, y0=y, x1=450.0, y1=y + 12.0, size=10.0)
        )
    return page


class TestPageNumbers:
    @pytest.mark.parametrize(
        "text", ["7", "  12  ", "[45]", "- 9 -", "xiv", "IX", "Page 22"]
    )
    def test_recognizes_page_numbers(self, text):
        assert cleanup.is_page_number(text)

    @pytest.mark.parametrize(
        "text", ["Chapter 3", "1985 was a long year", "", "The 7th Seal"]
    )
    def test_leaves_real_text_alone(self, text):
        assert not cleanup.is_page_number(text)


class TestHeaderSignature:
    def test_ignores_embedded_page_numbers(self):
        # The same running header with a different folio must match itself.
        assert cleanup.header_signature("12  THE GREAT TIDE") == cleanup.header_signature(
            "418  the great tide"
        )


class TestRunningHeaders:
    def test_detects_repeated_header(self):
        pages = [make_page(i, ["A Study of Tides", f"body text on page {i}"]) for i in range(1, 11)]
        assert "a study of tides" in cleanup.find_running_headers(pages)

    def test_ignores_short_documents(self):
        # Too few pages for repetition to mean anything.
        pages = [make_page(i, ["A Study of Tides", "body"]) for i in range(1, 4)]
        assert cleanup.find_running_headers(pages) == set()

    def test_keeps_long_repeated_body_text(self):
        """A repeated sentence is content, not furniture."""
        refrain = (
            "and so the tide came in again exactly as it always had done before "
            "without any regard for what anyone happened to think about it"
        )
        pages = [make_page(i, ["Real Header", refrain]) for i in range(1, 11)]
        headers = cleanup.find_running_headers(pages)
        assert "real header" in headers
        assert not any("tide came in again" in h for h in headers)

    def test_requires_consistent_position(self):
        """Text drifting down the page is body text that happens to repeat."""
        pages = []
        for i in range(1, 11):
            page = Page(number=i, width=500.0, height=800.0)
            y = 100.0 + i * 40  # wanders down the page
            page.lines.append(Line(text="wandering line", page=i, x0=50, y0=y, x1=300, y1=y + 12))
            page.lines.append(Line(text="Fixed Header", page=i, x0=50, y0=20, x1=300, y1=32))
            pages.append(page)
        headers = cleanup.find_running_headers(pages)
        assert "fixed header" in headers
        assert "wandering line" not in headers

    def test_strip_removes_headers_and_folios(self):
        pages = [make_page(i, ["A Study of Tides", "real body text", str(i)]) for i in range(1, 11)]
        removed = cleanup.strip_running_headers(pages)
        assert removed >= 10
        remaining = " ".join(line.text for page in pages for line in page.lines)
        assert "A Study of Tides" not in remaining
        assert "real body text" in remaining


class TestDehyphenation:
    def test_joins_split_word(self):
        vocabulary = Counter({"correction": 3})
        joined, removed = cleanup.join_hyphenated("the corre-", "ction table", vocabulary)
        assert removed
        assert joined.startswith("the correction table")

    def test_keeps_genuine_compound(self):
        """A hyphen the book itself uses elsewhere is real punctuation."""
        vocabulary = Counter({"self-esteem": 4})
        joined, removed = cleanup.join_hyphenated("his self-", "esteem was low", vocabulary)
        assert not removed
        assert "self-esteem" in joined

    def test_does_not_join_proper_noun(self):
        vocabulary = Counter()
        joined, removed = cleanup.join_hyphenated("the Anglo-", "Saxon period", vocabulary)
        assert not removed
        assert "Anglo-Saxon" in joined

    def test_lines_are_merged_and_counted(self):
        lines = ["a beauti-", "ful morning", "with no hyphens"]
        merged, joins = cleanup.dehyphenate_lines(lines, Counter({"beautiful": 2}))
        assert joins == 1
        assert "beautiful morning" in " ".join(merged)


class TestNormalize:
    def test_expands_ligatures_and_collapses_space(self):
        assert cleanup.normalize_text("the ﬁrst  ofﬁce") == "the first office"

    def test_strips_soft_hyphens_and_zero_widths(self):
        assert cleanup.normalize_text("wo­rd​") == "word"
