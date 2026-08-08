"""End-to-end conversion tests against synthetic books with known content."""

from __future__ import annotations

import difflib
import re
import shutil
import zipfile
from pathlib import Path

import pytest

import fixtures
from bookconv import pipeline
from bookconv.config import Config

HAS_TESSERACT = shutil.which("tesseract") is not None
NO_LOOKUP = pipeline.Options(lookup=False, validate=True)


def epub_text(path: Path) -> str:
    """All body text from an EPUB's chapter documents, whitespace-normalized."""
    parts: list[str] = []
    with zipfile.ZipFile(path) as archive:
        for name in sorted(archive.namelist()):
            if name.endswith(".xhtml") and "chapter" in name:
                raw = archive.read(name).decode("utf-8")
                raw = re.sub(r"<title>.*?</title>", "", raw, flags=re.S)
                parts.append(re.sub(r"<[^>]+>", " ", raw))
    return " ".join(" ".join(parts).split())


@pytest.fixture(scope="module")
def digital_pdf(tmp_path_factory) -> dict:
    directory = tmp_path_factory.mktemp("books")
    return fixtures.make_digital_pdf(directory / "A Study of Tides - Marisol Vega.pdf")


@pytest.fixture(scope="module")
def scanned_pdf(tmp_path_factory, digital_pdf) -> dict:
    directory = tmp_path_factory.mktemp("scans")
    return fixtures.make_scanned_pdf(digital_pdf["path"], directory / "scanned.pdf")


class TestDetection:
    def test_identifies_digital_pdf(self, digital_pdf):
        info = pipeline.inspect(digital_pdf["path"])
        assert info["format"] == "pdf"
        assert not info["needs_ocr"]
        assert info["has_outline"]

    def test_identifies_scanned_pdf(self, scanned_pdf):
        info = pipeline.inspect(scanned_pdf["path"])
        assert info["needs_ocr"]

    def test_guesses_metadata_from_filename(self, digital_pdf):
        info = pipeline.inspect(digital_pdf["path"])
        assert info["guessed_title"] == "A Study of Tides"
        assert info["guessed_author"] == "Marisol Vega"


class TestDigitalConversion:
    @pytest.fixture(scope="class")
    def converted(self, digital_pdf, tmp_path_factory):
        output = tmp_path_factory.mktemp("out") / "digital.epub"
        return pipeline.convert(digital_pdf["path"], output, NO_LOOKUP, Config())

    def test_produces_a_valid_epub(self, converted):
        assert converted.output.exists()
        assert converted.document.report.validation.startswith("valid")

    def test_recovers_every_chapter(self, converted, digital_pdf):
        assert converted.document.report.chapters == len(digital_pdf["chapters"])

    def test_uses_the_pdf_outline_for_the_toc(self, converted):
        assert converted.document.report.toc_source == "pdf outline"

    def test_word_count_matches_the_source(self, converted, digital_pdf):
        assert converted.document.report.words == len(digital_pdf["words"])

    def test_strips_running_headers_and_page_numbers(self, converted, digital_pdf):
        text = epub_text(converted.output)
        assert digital_pdf["header"] not in text

    def test_rejoins_every_hyphenated_word(self, converted):
        text = epub_text(converted.output)
        assert not [word for word in text.split() if word.endswith("-")]
        assert converted.document.report.hyphens_joined > 0

    def test_reflows_paragraphs(self, converted):
        """Text must not break where the printed page broke."""
        text = epub_text(converted.output)
        paragraph = " ".join(fixtures.CHAPTERS[0][1][0].split())
        assert paragraph in text

    def test_sets_language(self, converted):
        assert converted.document.metadata.language == "en"

    def test_epub_carries_both_navigation_documents(self, converted):
        with zipfile.ZipFile(converted.output) as archive:
            names = archive.namelist()
        # NCX matters: Amazon's converter still reads it for chapter navigation.
        assert any(name.endswith(".ncx") for name in names)
        assert any("nav" in name for name in names)


@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract is not installed")
class TestScannedConversion:
    @pytest.fixture(scope="class")
    def converted(self, scanned_pdf, tmp_path_factory):
        output = tmp_path_factory.mktemp("out") / "scanned.epub"
        options = pipeline.Options(lookup=False, ocr="tesseract", dpi=300)
        return pipeline.convert(scanned_pdf["path"], output, options, Config())

    def test_ocrs_every_page(self, converted, scanned_pdf):
        assert converted.document.report.pages_ocred == scanned_pdf["pages"]
        assert converted.document.report.ocr_backend == "tesseract"

    def test_confidence_is_reported(self, converted):
        assert converted.document.report.ocr_confidence is not None
        assert converted.document.report.ocr_confidence > 50

    def test_recovers_chapters_without_an_outline(self, converted):
        """The scanned PDF has no bookmarks, so headings must be detected."""
        assert converted.document.report.toc_source == "detected headings"
        assert converted.document.report.chapters == len(fixtures.CHAPTERS)

    def test_text_closely_matches_the_original(self, converted, digital_pdf, tmp_path):
        """Score OCR output against the same book's digital text layer."""
        reference = pipeline.convert(
            digital_pdf["path"], tmp_path / "ref.epub", NO_LOOKUP, Config()
        )
        expected = epub_text(reference.output).split()
        actual = epub_text(converted.output).split()

        similarity = difflib.SequenceMatcher(None, expected, actual).ratio()
        assert similarity > 0.97, f"OCR fidelity {similarity:.1%} is too low"

    def test_strips_running_headers(self, converted, digital_pdf):
        assert digital_pdf["header"] not in epub_text(converted.output)

    def test_rejoins_hyphenated_words(self, converted):
        text = epub_text(converted.output)
        assert not [word for word in text.split() if word.endswith("-")]


class TestEbookRoundTrip:
    def test_epub_survives_a_round_trip(self, digital_pdf, tmp_path):
        first = pipeline.convert(digital_pdf["path"], tmp_path / "one.epub", NO_LOOKUP, Config())
        second = pipeline.convert(first.output, tmp_path / "two.epub", NO_LOOKUP, Config())

        assert second.document.report.chapters == first.document.report.chapters
        # Allow a small drift: heading text is re-emitted on the second pass.
        assert second.document.report.words >= first.document.report.words * 0.95

    def test_plain_text_input(self, tmp_path):
        source = tmp_path / "note.txt"
        source.write_text(
            "First paragraph of a very short document.\n\n"
            "Second paragraph, which says something else entirely.",
            encoding="utf-8",
        )
        result = pipeline.convert(source, tmp_path / "note.epub", NO_LOOKUP, Config())
        assert result.output.exists()
        assert "Second paragraph" in epub_text(result.output)


class TestFailureModes:
    def test_missing_file(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            pipeline.convert(tmp_path / "nope.pdf", tmp_path / "out.epub", NO_LOOKUP, Config())

    def test_unsupported_file(self, tmp_path):
        source = tmp_path / "thing.bin"
        source.write_bytes(b"\x00\x01\x02\x03" * 100)
        with pytest.raises(RuntimeError, match="unsupported"):
            pipeline.convert(source, tmp_path / "out.epub", NO_LOOKUP, Config())

    def test_scanned_pdf_with_ocr_disabled_warns(self, scanned_pdf, tmp_path):
        options = pipeline.Options(lookup=False, ocr="none")
        with pytest.raises(RuntimeError, match="no text could be extracted"):
            pipeline.convert(scanned_pdf["path"], tmp_path / "out.epub", options, Config())
