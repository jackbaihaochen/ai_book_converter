"""Backend selection.

The rule: an explicit ``--ocr`` flag always wins. Otherwise "auto" prefers a
cloud backend when its key is configured and falls back to Tesseract, so the
tool works out of the box with no key and quietly gets better if you add one.
"""

from __future__ import annotations

from ..config import Config
from .base import OcrBackend, OcrError
from .cloud import ClaudeBackend, GeminiBackend, MistralBackend
from .tesseract import TesseractBackend

#: Order in which "auto" considers cloud backends.
CLOUD_PREFERENCE = ("mistral", "claude", "gemini")

BACKEND_NAMES = ("auto", "tesseract", "mistral", "claude", "gemini", "none")


def make_backend(name: str, config: Config) -> OcrBackend:
    if name == "tesseract":
        return TesseractBackend()
    if name == "mistral":
        return MistralBackend(config.key("mistral"))
    if name == "claude":
        return ClaudeBackend(config.key("anthropic"))
    if name == "gemini":
        return GeminiBackend(config.key("gemini"))
    raise OcrError(f"unknown OCR backend: {name}")


def select(name: str, config: Config) -> tuple[OcrBackend | None, str]:
    """Resolve a backend name to a usable backend.

    Returns ``(backend, note)``. ``backend`` is None when OCR is disabled.
    ``note`` explains the choice, and is surfaced in the quality report.
    """
    name = (name or "auto").lower()

    if name == "none":
        return None, "OCR disabled"

    if name != "auto":
        backend = make_backend(name, config)
        ok, reason = backend.available()
        if not ok:
            raise OcrError(f"OCR backend '{name}' is unavailable: {reason}")
        return backend, f"using {name} (explicitly selected)"

    for candidate in CLOUD_PREFERENCE:
        backend = make_backend(candidate, config)
        ok, _ = backend.available()
        if ok:
            return backend, f"using {candidate} (API key configured)"

    tesseract = TesseractBackend()
    ok, reason = tesseract.available()
    if not ok:
        raise OcrError(
            f"no OCR backend available: {reason}. "
            "Install Tesseract, or configure an API key for a cloud backend."
        )
    return tesseract, "using tesseract (local, no API key needed)"
