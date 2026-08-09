"""Cloud OCR backends, used when a matching API key is configured.

These earn their cost on the scans Tesseract struggles with: low-contrast
photocopies, tight two-column layouts, footnote-heavy academic texts. They
return markdown rather than word geometry, so the markdown structure is
translated back into ``Line`` objects with synthesized layout — heading level
becomes font size, which is what the structure pass reads.
"""

from __future__ import annotations

import base64
import io
import re

from ..text.lines import Line
from .base import OcrBackend, OcrError, OcrResult

TRANSCRIBE_PROMPT = (
    "Transcribe all text from this book page image, exactly as printed. "
    "Return markdown. Use # / ## for chapter and section headings that appear "
    "on the page. Preserve paragraph breaks; join words split across line "
    "breaks by a hyphen. Do not translate, summarize, correct, or add anything "
    "that is not printed on the page. Omit running headers, running footers "
    "and page numbers. If the page is blank, return nothing."
)

#: Nominal page geometry for synthesized line boxes.
PAGE_WIDTH = 600.0
PAGE_HEIGHT = 800.0
BODY_SIZE = 10.0
LINE_STEP = 14.0


def _encode_png(image) -> str:
    buffer = io.BytesIO()
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    image.save(buffer, format="PNG", optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def markdown_to_lines(markdown: str, page_number: int) -> list[Line]:
    """Turn transcribed markdown into positioned lines.

    Layout is synthetic but internally consistent: headings get a larger
    ``size`` and paragraphs are separated by a wider vertical gap, which is
    exactly the signal the structure pass keys off.
    """
    lines: list[Line] = []
    y = 40.0

    for raw in markdown.splitlines():
        text = raw.rstrip()
        if not text.strip():
            y += LINE_STEP * 0.9  # blank line widens the gap => paragraph break
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", text.strip())
        if heading:
            depth = len(heading.group(1))
            content = heading.group(2).strip()
            size = BODY_SIZE * (1.9 - 0.2 * min(depth, 4))
            y += LINE_STEP
            lines.append(
                Line(
                    text=content,
                    page=page_number,
                    x0=60.0,
                    y0=y,
                    x1=60.0 + len(content) * size * 0.5,
                    y1=y + size,
                    size=size,
                    bold=True,
                )
            )
            y += size + LINE_STEP * 0.6
            continue

        content = re.sub(r"^\s*[-*+]\s+", "", text.strip())
        content = re.sub(r"\*\*(.+?)\*\*", r"\1", content)
        content = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"\1", content)
        if not content:
            continue

        lines.append(
            Line(
                text=content,
                page=page_number,
                x0=60.0,
                y0=y,
                x1=min(60.0 + len(content) * BODY_SIZE * 0.5, PAGE_WIDTH - 60),
                y1=y + BODY_SIZE,
                size=BODY_SIZE,
            )
        )
        y += LINE_STEP

    return lines


def _result(markdown: str, page_number: int, backend: str) -> OcrResult:
    """Wrap transcribed markdown as an ``OcrResult`` with synthetic geometry."""
    lines = markdown_to_lines(markdown, page_number)
    height = max((line.y1 for line in lines), default=0.0) + 40.0
    return OcrResult(
        lines=lines,
        confidence=None,
        backend=backend,
        width=PAGE_WIDTH,
        height=max(height, PAGE_HEIGHT),
    )


class MistralBackend(OcrBackend):
    """Mistral's dedicated OCR endpoint. Billed per page, not per token."""

    name = "mistral"

    def __init__(self, api_key: str, model: str = "mistral-ocr-latest") -> None:
        self.api_key = api_key
        self.model = model

    def available(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, "no Mistral API key (set MISTRAL_API_KEY or keys.mistral)"
        return True, ""

    def recognize(self, image, page_number: int, language: str = "eng") -> OcrResult:
        import httpx

        encoded = _encode_png(image)
        try:
            response = httpx.post(
                "https://api.mistral.ai/v1/ocr",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "document": {
                        "type": "image_url",
                        "image_url": f"data:image/png;base64,{encoded}",
                    },
                },
                timeout=180,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            raise OcrError(f"Mistral OCR failed on page {page_number}: {exc}") from exc

        markdown = "\n\n".join(
            page.get("markdown", "") for page in payload.get("pages", [])
        )
        return _result(markdown, page_number, self.name)


class ClaudeBackend(OcrBackend):
    name = "claude"

    def __init__(self, api_key: str, model: str = "claude-sonnet-5") -> None:
        self.api_key = api_key
        self.model = model

    def available(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, "no Anthropic API key (set ANTHROPIC_API_KEY or keys.anthropic)"
        return True, ""

    def recognize(self, image, page_number: int, language: str = "eng") -> OcrResult:
        import httpx

        encoded = _encode_png(image)
        try:
            response = httpx.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": self.model,
                    "max_tokens": 8000,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": "image/png",
                                        "data": encoded,
                                    },
                                },
                                {"type": "text", "text": TRANSCRIBE_PROMPT},
                            ],
                        }
                    ],
                },
                timeout=180,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            raise OcrError(f"Claude OCR failed on page {page_number}: {exc}") from exc

        markdown = "".join(
            part.get("text", "")
            for part in payload.get("content", [])
            if part.get("type") == "text"
        )
        return _result(markdown, page_number, self.name)


class GeminiBackend(OcrBackend):
    name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash") -> None:
        self.api_key = api_key
        self.model = model

    def available(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, "no Google API key (set GOOGLE_API_KEY or keys.gemini)"
        return True, ""

    def recognize(self, image, page_number: int, language: str = "eng") -> OcrResult:
        import httpx

        encoded = _encode_png(image)
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )
        try:
            response = httpx.post(
                url,
                headers={
                    "x-goog-api-key": self.api_key,
                    "Content-Type": "application/json",
                },
                json={
                    "contents": [
                        {
                            "parts": [
                                {"text": TRANSCRIBE_PROMPT},
                                {
                                    "inline_data": {
                                        "mime_type": "image/png",
                                        "data": encoded,
                                    }
                                },
                            ]
                        }
                    ]
                },
                timeout=180,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            raise OcrError(f"Gemini OCR failed on page {page_number}: {exc}") from exc

        markdown = ""
        for candidate in payload.get("candidates", []):
            for part in candidate.get("content", {}).get("parts", []):
                markdown += part.get("text", "")

        return _result(markdown, page_number, self.name)
