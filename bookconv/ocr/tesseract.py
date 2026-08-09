"""Tesseract backend — the default: free, offline, no API key.

Scans out of the wild are rarely clean, and Tesseract is markedly sensitive to
input quality, so the preprocessing here earns its keep: raising contrast and
correcting even a one-degree skew moves accuracy more than any parameter
tuning does.
"""

from __future__ import annotations

import os
import shutil
from collections import defaultdict

from ..text.lines import Line
from .base import OcrBackend, OcrResult


def _limit_openmp_threads() -> None:
    """Force Tesseract to run single-threaded.

    Tesseract is built with OpenMP and, left alone, spawns a thread pool per
    process. Because pages are already converted in parallel, those pools
    oversubscribe the CPU and contend badly — measured here at ~98s per page
    versus ~1s with the limit applied. Page-level parallelism is by far the
    better trade, so the internal pool is disabled.

    Set OMP_THREAD_LIMIT yourself to override.
    """
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")

#: Tesseract reports -1 for words it did not score; those are dropped.
MIN_WORD_CONFIDENCE = 0.0
#: Below this mean confidence a page is flagged for re-OCR or manual review.
LOW_CONFIDENCE = 75.0


def preprocess(image):
    """Grayscale, deskew, and stretch contrast before recognition."""
    from PIL import Image, ImageOps

    if image.mode != "L":
        image = image.convert("L")

    image = ImageOps.autocontrast(image, cutoff=1)

    angle = _estimate_skew(image)
    if abs(angle) > 0.15:
        image = image.rotate(
            angle, resample=Image.BICUBIC, expand=True, fillcolor=255
        )

    return image


def _estimate_skew(image, limit: float = 5.0, step: float = 0.5) -> float:
    """Find page rotation by maximizing row-wise variance of ink.

    Text lines are horizontal bands of dark pixels; when the page is straight
    those bands line up with image rows and the per-row sums vary sharply. The
    angle with the sharpest variation is the correction angle.
    """
    try:
        import numpy as np
    except ImportError:
        return 0.0

    from PIL import Image

    small = image.copy()
    small.thumbnail((800, 800))
    data = np.asarray(small, dtype=np.uint8)
    binary = (data < 160).astype(np.float32)

    if binary.sum() < 50:  # effectively blank
        return 0.0

    best_angle, best_score = 0.0, -1.0
    angle = -limit
    while angle <= limit:
        if angle == 0.0:
            rotated = binary
        else:
            rotated = np.asarray(
                Image.fromarray((binary * 255).astype(np.uint8)).rotate(
                    angle, resample=Image.BILINEAR, fillcolor=0
                ),
                dtype=np.float32,
            ) / 255.0
        profile = rotated.sum(axis=1)
        score = float(((profile[1:] - profile[:-1]) ** 2).sum())
        if score > best_score:
            best_score, best_angle = score, angle
        angle += step

    return best_angle


class TesseractBackend(OcrBackend):
    name = "tesseract"

    def __init__(self, psm: int = 3, oem: int = 3) -> None:
        #: PSM 3 = fully automatic page segmentation, right for book pages.
        self.psm = psm
        self.oem = oem
        _limit_openmp_threads()

    def available(self) -> tuple[bool, str]:
        if shutil.which("tesseract") is None:
            return False, (
                "tesseract is not installed "
                "(macOS: brew install tesseract; Debian/Ubuntu: apt install tesseract-ocr)"
            )
        try:
            import pytesseract  # noqa: F401
        except ImportError:
            return False, "pytesseract is not installed (pip install pytesseract)"
        return True, ""

    def languages(self) -> list[str]:
        try:
            import pytesseract

            return list(pytesseract.get_languages(config=""))
        except Exception:
            return []

    def recognize(self, image, page_number: int, language: str = "eng") -> OcrResult:
        import pytesseract
        from pytesseract import Output

        prepared = preprocess(image)
        config = f"--oem {self.oem} --psm {self.psm}"

        data = pytesseract.image_to_data(
            prepared,
            lang=language,
            config=config,
            output_type=Output.DICT,
        )

        # Tesseract emits one row per word; regroup into physical lines.
        grouped: dict[tuple[int, int, int, int], list[int]] = defaultdict(list)
        for index, text in enumerate(data["text"]):
            if not text or not text.strip():
                continue
            try:
                confidence = float(data["conf"][index])
            except (TypeError, ValueError):
                confidence = -1.0
            if confidence < MIN_WORD_CONFIDENCE:
                continue
            key = (
                data["page_num"][index],
                data["block_num"][index],
                data["par_num"][index],
                data["line_num"][index],
            )
            grouped[key].append(index)

        lines: list[Line] = []
        confidences: list[float] = []

        for key in sorted(grouped, key=lambda k: (k[1], k[2], k[3])):
            indices = sorted(grouped[key], key=lambda i: data["left"][i])
            words = [data["text"][i].strip() for i in indices]
            text = " ".join(w for w in words if w)
            if not text:
                continue

            x0 = min(data["left"][i] for i in indices)
            y0 = min(data["top"][i] for i in indices)
            x1 = max(data["left"][i] + data["width"][i] for i in indices)
            y1 = max(data["top"][i] + data["height"][i] for i in indices)
            scores = [float(data["conf"][i]) for i in indices]
            confidences.extend(scores)

            lines.append(
                Line(
                    text=text,
                    page=page_number,
                    x0=float(x0),
                    y0=float(y0),
                    x1=float(x1),
                    y1=float(y1),
                    # No font metrics from OCR; line height stands in, which is
                    # enough for relative heading comparisons.
                    size=float(y1 - y0),
                    confidence=sum(scores) / len(scores) if scores else None,
                )
            )

        lines.sort(key=lambda line: (round(line.y0), line.x0))
        mean = sum(confidences) / len(confidences) if confidences else None

        return OcrResult(
            lines=lines,
            confidence=mean,
            backend=self.name,
            width=float(prepared.width),
            height=float(prepared.height),
        )
