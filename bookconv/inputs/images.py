"""Page-image inputs: CBZ/CBR comic archives, DJVU, image folders.

Everything here is pixels only, so every page goes through OCR — there is no
text layer to prefer.
"""

from __future__ import annotations

import io
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Iterator

from .detect import Format

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp"}


def _natural_key(name: str) -> list:
    """Sort page-02.jpg before page-10.jpg, which a plain sort gets wrong."""
    import re

    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", name)
    ]


def iter_archive_images(path: Path) -> Iterator[tuple[int, "object"]]:
    """Yield ``(page_number, PIL image)`` from a CBZ/zip archive."""
    from PIL import Image

    with zipfile.ZipFile(path) as archive:
        names = [
            name
            for name in archive.namelist()
            if Path(name).suffix.lower() in IMAGE_SUFFIXES
            and not Path(name).name.startswith(".")
        ]
        names.sort(key=_natural_key)

        for number, name in enumerate(names, start=1):
            with archive.open(name) as handle:
                data = handle.read()
            try:
                yield number, Image.open(io.BytesIO(data)).convert("L")
            except Exception:
                continue


def iter_folder_images(path: Path) -> Iterator[tuple[int, "object"]]:
    from PIL import Image

    names = sorted(
        (p for p in path.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES),
        key=lambda p: _natural_key(p.name),
    )
    for number, image_path in enumerate(names, start=1):
        try:
            yield number, Image.open(image_path).convert("L")
        except Exception:
            continue


def djvu_to_pdf(path: Path, workdir: Path) -> Path:
    """Convert DJVU to PDF so the normal PDF path can handle it."""
    if shutil.which("ddjvu") is None:
        raise RuntimeError(
            "DJVU input needs djvulibre on PATH "
            "(macOS: brew install djvulibre; Debian/Ubuntu: apt install djvulibre-bin)"
        )

    output = workdir / (path.stem + ".pdf")
    completed = subprocess.run(
        ["ddjvu", "-format=pdf", "-quality=85", str(path), str(output)],
        capture_output=True,
        text=True,
        timeout=900,
    )
    if completed.returncode != 0 or not output.exists():
        raise RuntimeError(f"ddjvu failed: {(completed.stderr or '').strip()[:200]}")
    return output


def iter_images(path: Path, fmt: Format) -> Iterator[tuple[int, "object"]]:
    """Yield page images for any pixel-only input."""
    from PIL import Image

    if path.is_dir():
        yield from iter_folder_images(path)
    elif fmt is Format.CBZ:
        yield from iter_archive_images(path)
    elif fmt is Format.CBR:
        raise RuntimeError(
            "CBR (RAR) archives are not supported directly — "
            "repack as CBZ, or convert with `unrar` first"
        )
    elif fmt is Format.IMAGE:
        yield 1, Image.open(path).convert("L")
    else:
        raise RuntimeError(f"cannot read page images from {fmt.value}")


def count_images(path: Path, fmt: Format) -> int:
    if path.is_dir():
        return sum(1 for p in path.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)
    if fmt is Format.CBZ:
        with zipfile.ZipFile(path) as archive:
            return sum(
                1
                for name in archive.namelist()
                if Path(name).suffix.lower() in IMAGE_SUFFIXES
            )
    return 1
