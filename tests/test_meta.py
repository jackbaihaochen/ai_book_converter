"""Tests for filename guessing and metadata lookup parsing.

The lookup itself is network-bound, so the response handling is exercised
against recorded-shape payloads rather than the live services.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bookconv.meta import lookup
from bookconv.model import Metadata


class FakeResponse:
    def __init__(self, payload: dict, content: bytes = b"") -> None:
        self._payload = payload
        self.content = content

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict:
        return self._payload


class TestFilenameGuessing:
    @pytest.mark.parametrize(
        "name,title,author",
        [
            ("Ada Lovelace - Notes on the Engine.pdf", "Notes on the Engine", "Ada Lovelace"),
            ("Notes on the Engine (Ada Lovelace).epub", "Notes on the Engine", "Ada Lovelace"),
            ("Notes on the Engine -- Ada Lovelace -- 1843.pdf", "Notes on the Engine", "Ada Lovelace"),
        ],
    )
    def test_parses_common_conventions(self, name, title, author):
        result = lookup.from_filename(Path(name))
        assert result.title == title
        assert result.authors == [author]

    def test_strips_download_site_noise(self):
        result = lookup.from_filename(
            Path("Notes on the Engine -- Ada Lovelace -- z-lib.org retail epub.pdf")
        )
        assert "z-lib" not in result.title.lower()
        assert "retail" not in result.title.lower()
        assert result.title == "Notes on the Engine"

    def test_extracts_year(self):
        result = lookup.from_filename(Path("Notes on the Engine -- Ada Lovelace -- 1843.pdf"))
        assert result.published == "1843"

    def test_underscores_become_spaces(self):
        result = lookup.from_filename(Path("notes_on_the_engine.pdf"))
        assert result.title == "notes on the engine"

    def test_title_only_filename(self):
        result = lookup.from_filename(Path("Untitled Manuscript.pdf"))
        assert result.title == "Untitled Manuscript"
        assert result.authors == []


class TestOpenLibraryParsing:
    def test_maps_fields(self, monkeypatch):
        payload = {
            "docs": [
                {
                    "title": "Notes on the Engine",
                    "author_name": ["Ada Lovelace"],
                    "publisher": ["Taylor"],
                    "first_publish_year": 1843,
                    "isbn": ["1234567890", "9781234567897"],
                    "cover_i": None,
                }
            ]
        }
        monkeypatch.setattr(lookup, "_http_get", lambda url, params=None: FakeResponse(payload))
        result = lookup.search_openlibrary("Notes on the Engine", "Ada Lovelace")

        assert result is not None
        assert result.title == "Notes on the Engine"
        assert result.authors == ["Ada Lovelace"]
        assert result.publisher == "Taylor"
        assert result.published == "1843"
        assert result.isbn == "9781234567897"  # prefers ISBN-13
        assert result.source == "openlibrary"

    def test_no_results_returns_none(self, monkeypatch):
        monkeypatch.setattr(lookup, "_http_get", lambda url, params=None: FakeResponse({"docs": []}))
        assert lookup.search_openlibrary("nothing at all") is None


class TestGoogleBooksParsing:
    def test_maps_fields_and_subtitle(self, monkeypatch):
        payload = {
            "items": [
                {
                    "volumeInfo": {
                        "title": "Notes on the Engine",
                        "subtitle": "A Commentary",
                        "authors": ["Ada Lovelace"],
                        "publisher": "Taylor",
                        "publishedDate": "1843",
                        "industryIdentifiers": [
                            {"type": "ISBN_13", "identifier": "9781234567897"}
                        ],
                    }
                }
            ]
        }
        monkeypatch.setattr(lookup, "_http_get", lambda url, params=None: FakeResponse(payload))
        result = lookup.search_google_books("Notes on the Engine")

        assert result is not None
        assert result.title == "Notes on the Engine: A Commentary"
        assert result.isbn == "9781234567897"


class TestMerge:
    def test_found_fills_gaps_without_losing_existing(self):
        base = Metadata(title="Guessed", authors=[], language="fr")
        found = Metadata(title="Real Title", authors=["Ada Lovelace"], publisher="Taylor")
        merged = lookup.merge(base, found)

        assert merged.title == "Real Title"
        assert merged.authors == ["Ada Lovelace"]
        assert merged.publisher == "Taylor"
        assert merged.language == "fr"  # detected from the text, not the catalogue

    def test_none_leaves_base_untouched(self):
        base = Metadata(title="Guessed")
        assert lookup.merge(base, None) is base


class TestFileAs:
    def test_sorts_by_surname(self):
        assert Metadata(authors=["Ada Lovelace"]).file_as() == "Lovelace, Ada"

    def test_single_word_name_is_left_alone(self):
        assert Metadata(authors=["Aristotle"]).file_as() == "Aristotle"

    def test_missing_author(self):
        assert Metadata().file_as() == "Unknown"
