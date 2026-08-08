"""Tests for Project Gutenberg search, download and plain-text handling.

The network calls are mocked; what is verified here is the catalogue parsing,
the format preference, and the plain-text cleanup that turns a Gutenberg .txt
into a properly chaptered EPUB.
"""

from __future__ import annotations

import pytest

from bookconv.inputs import ebook
from bookconv.meta import gutenberg
from bookconv.model import BlockKind


class FakeResponse:
    def __init__(self, payload=None, content=b"") -> None:
        self._payload = payload or {}
        self.content = content

    def raise_for_status(self) -> None:
        pass

    def json(self):
        return self._payload


CATALOGUE_ENTRY = {
    "id": 61,
    "title": "A Treatise on Tides",
    "authors": [{"name": "Vega, Marisol"}],
    "languages": ["en"],
    "download_count": 4321,
    "formats": {
        "text/html": "https://example.org/61.html",
        "application/epub+zip": "https://example.org/61.epub",
        "text/plain; charset=utf-8": "https://example.org/61.txt",
        "application/zip": "https://example.org/61.zip",
    },
}


class TestSearch:
    def test_parses_results(self, monkeypatch):
        monkeypatch.setattr(
            gutenberg,
            "_http_get",
            lambda url, params=None: FakeResponse({"results": [CATALOGUE_ENTRY]}),
        )
        results = gutenberg.search("tides")

        assert len(results) == 1
        assert results[0].id == 61
        assert results[0].title == "A Treatise on Tides"
        assert results[0].author_string == "Vega, Marisol"

    def test_raises_on_network_failure(self, monkeypatch):
        def boom(url, params=None):
            raise OSError("no route to host")

        monkeypatch.setattr(gutenberg, "_http_get", boom)
        with pytest.raises(RuntimeError, match="Gutenberg search failed"):
            gutenberg.search("tides")


class TestFormatChoice:
    def test_prefers_epub(self):
        book = gutenberg._parse(CATALOGUE_ENTRY)
        url, suffix = book.best_format()
        assert suffix == ".epub"
        assert url.endswith("61.epub")

    def test_falls_back_to_plain_text(self):
        entry = dict(CATALOGUE_ENTRY)
        entry["formats"] = {"text/plain; charset=utf-8": "https://example.org/61.txt"}
        url, suffix = gutenberg._parse(entry).best_format()
        assert suffix == ".txt"

    def test_never_picks_a_zip(self):
        entry = dict(CATALOGUE_ENTRY)
        entry["formats"] = {"application/zip": "https://example.org/61.zip"}
        assert gutenberg._parse(entry).best_format() is None


class TestDownload:
    def test_writes_named_file(self, monkeypatch, tmp_path):
        monkeypatch.setattr(
            gutenberg, "_http_get", lambda url, params=None: FakeResponse(content=b"book bytes")
        )
        saved = gutenberg.download(gutenberg._parse(CATALOGUE_ENTRY), tmp_path)

        assert saved.exists()
        assert saved.read_bytes() == b"book bytes"
        assert "A Treatise on Tides" in saved.name

    def test_empty_download_is_an_error(self, monkeypatch, tmp_path):
        monkeypatch.setattr(
            gutenberg, "_http_get", lambda url, params=None: FakeResponse(content=b"")
        )
        with pytest.raises(RuntimeError, match="empty file"):
            gutenberg.download(gutenberg._parse(CATALOGUE_ENTRY), tmp_path)


#: Mimics the shape of a Gutenberg plain-text file, with original content.
GUTENBERG_TEXT = """\
The Project Gutenberg eBook of A Treatise on Tides

Title: A Treatise on Tides

Author: Marisol Vega

*** START OF THE PROJECT GUTENBERG EBOOK A TREATISE ON TIDES ***

CHAPTER I. THE HARBOUR

The harbour filled slowly with grey light, and the boats began to shift
against their moorings as the tide turned.

Nobody on the quay looked up at any point during that particular morning.

CHAPTER II. THE INSTRUMENTS

Every instrument lies a little, and the whole discipline consists of
working out precisely how each one of them distorts what it reports.

*** END OF THE PROJECT GUTENBERG EBOOK A TREATISE ON TIDES ***

This eBook is for the use of anyone anywhere at no cost and with almost
no restrictions whatsoever. Redistribution is subject to the licence.
"""


class TestPlainTextHandling:
    def test_strips_licence_header_and_footer(self):
        stripped = gutenberg.strip_boilerplate(GUTENBERG_TEXT)
        assert "Project Gutenberg eBook of" not in stripped
        assert "Redistribution is subject" not in stripped
        assert "The harbour filled slowly" in stripped

    def test_leaves_text_without_markers_alone(self):
        plain = "Just some text.\n\nWith two paragraphs."
        assert gutenberg.strip_boilerplate(plain) == plain

    def test_reads_title_and_author_from_the_header(self, tmp_path):
        source = tmp_path / "pg61.txt"
        source.write_text(GUTENBERG_TEXT, encoding="utf-8")
        _, metadata = ebook.load_plain_text(source)

        assert metadata.title == "A Treatise on Tides"
        assert metadata.authors == ["Marisol Vega"]
        assert metadata.source == "gutenberg"

    def test_detects_chapters_in_plain_text(self, tmp_path):
        source = tmp_path / "pg61.txt"
        source.write_text(GUTENBERG_TEXT, encoding="utf-8")
        chapters, _ = ebook.load_plain_text(source)

        titles = [chapter.title for chapter in chapters]
        assert any("CHAPTER I" in title for title in titles)
        assert any("CHAPTER II" in title for title in titles)

    def test_joins_wrapped_lines_into_paragraphs(self, tmp_path):
        source = tmp_path / "pg61.txt"
        source.write_text(GUTENBERG_TEXT, encoding="utf-8")
        chapters, _ = ebook.load_plain_text(source)

        text = " ".join(chapter.text for chapter in chapters)
        assert "boats began to shift against their moorings" in text

    def test_licence_text_does_not_become_a_chapter(self, tmp_path):
        source = tmp_path / "pg61.txt"
        source.write_text(GUTENBERG_TEXT, encoding="utf-8")
        chapters, _ = ebook.load_plain_text(source)

        text = " ".join(chapter.text for chapter in chapters)
        assert "no restrictions whatsoever" not in text


class TestEndToEnd:
    def test_gutenberg_text_converts_to_a_chaptered_epub(self, tmp_path):
        from bookconv import pipeline
        from bookconv.config import Config

        source = tmp_path / "pg61.txt"
        source.write_text(GUTENBERG_TEXT, encoding="utf-8")

        result = pipeline.convert(
            source, tmp_path / "out.epub", pipeline.Options(lookup=False), Config()
        )

        assert result.output.exists()
        assert result.document.report.chapters == 2
        assert result.document.metadata.title == "A Treatise on Tides"
        assert result.document.metadata.authors == ["Marisol Vega"]
