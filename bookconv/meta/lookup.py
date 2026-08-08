"""Metadata and cover lookup against Open Library and Google Books.

This is what stops a Kindle library from being a wall of "Untitled — Unknown".
It identifies a book you already have so the EPUB carries the right title,
author, cover and sort key; it does not locate or fetch book files.
"""

from __future__ import annotations

import re
from pathlib import Path

from ..model import Metadata

OPENLIBRARY_SEARCH = "https://openlibrary.org/search.json"
OPENLIBRARY_COVER = "https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"
GOOGLE_BOOKS = "https://www.googleapis.com/books/v1/volumes"

TIMEOUT = 20
#: Covers larger than this are downscaled; Kindle gains nothing from more.
MAX_COVER_BYTES = 2_000_000

#: Noise that download sites bolt onto filenames.
_JUNK_RE = re.compile(
    r"\b(z[- ]?lib(rary)?(\.org)?|libgen|annas?[- ]archive|epub|mobi|azw3?|pdf|"
    r"retail|scan|ocr|v\d+(\.\d+)?|\d{3,4}dpi|unabridged|ebook)\b",
    re.IGNORECASE,
)
_BRACKETS_RE = re.compile(r"[\[\({][^\]\)}]*[\]\)}]")
_YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20\d{2})\b")


def clean_filename_text(value: str) -> str:
    value = _BRACKETS_RE.sub(" ", value)
    value = _JUNK_RE.sub(" ", value)
    value = value.replace("_", " ").replace(".", " ")
    return " ".join(value.split()).strip(" -–—,;")


def from_filename(path: Path) -> Metadata:
    """Guess title and author from a filename.

    Download sites use a handful of conventions — "Author - Title",
    "Title - Author", "Title (Author)" — and get it wrong often enough that
    this is only ever a starting point for the online lookup.
    """
    stem = path.stem
    metadata = Metadata(source="filename")

    year = _YEAR_RE.search(stem)
    if year:
        metadata.published = year.group(1)

    parenthetical = re.search(r"\(([^)]+)\)\s*$", stem)
    author_hint = ""
    if parenthetical and not _YEAR_RE.fullmatch(parenthetical.group(1).strip()):
        author_hint = clean_filename_text(parenthetical.group(1))
        stem = stem[: parenthetical.start()]

    stem = clean_filename_text(stem)

    parts = [p.strip() for p in re.split(r"\s+[-–—]{1,2}\s+", stem) if p.strip()]
    if len(parts) >= 2:
        left, right = parts[0], parts[1]
        # A short side with two or three capitalized words is a person's name.
        def looks_like_name(value: str) -> bool:
            words = value.split()
            return 1 < len(words) <= 4 and all(w[:1].isupper() for w in words if w)

        if looks_like_name(left) and not looks_like_name(right):
            metadata.authors = [left]
            metadata.title = right
        elif looks_like_name(right) and not looks_like_name(left):
            metadata.title = left
            metadata.authors = [right]
        else:
            metadata.title = left
            metadata.authors = [right] if looks_like_name(right) else []
    else:
        metadata.title = stem

    if author_hint and not metadata.authors:
        metadata.authors = [author_hint]

    metadata.title = metadata.title.strip() or path.stem
    return metadata


def _http_get(url: str, params: dict | None = None):
    import httpx

    return httpx.get(
        url,
        params=params,
        timeout=TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": "bookconv/0.1 (personal ebook conversion)"},
    )


def search_openlibrary(title: str, author: str = "") -> Metadata | None:
    params = {"limit": 5, "fields": "*"}
    if title:
        params["title"] = title
    if author:
        params["author"] = author
    if not title and not author:
        return None

    try:
        response = _http_get(OPENLIBRARY_SEARCH, params)
        response.raise_for_status()
        docs = response.json().get("docs", [])
    except Exception:
        return None

    if not docs:
        return None

    doc = docs[0]
    metadata = Metadata(source="openlibrary")
    metadata.title = (doc.get("title") or "").strip()
    metadata.authors = [a for a in (doc.get("author_name") or []) if a][:3]
    publishers = doc.get("publisher") or []
    metadata.publisher = publishers[0] if publishers else ""
    year = doc.get("first_publish_year")
    metadata.published = str(year) if year else ""
    isbns = doc.get("isbn") or []
    metadata.isbn = next((i for i in isbns if len(i) == 13), isbns[0] if isbns else "")

    cover_id = doc.get("cover_i")
    if cover_id:
        metadata.cover_data = fetch_cover(OPENLIBRARY_COVER.format(cover_id=cover_id))

    return metadata if metadata.title else None


def search_google_books(title: str, author: str = "") -> Metadata | None:
    query = []
    if title:
        query.append(f'intitle:"{title}"')
    if author:
        query.append(f'inauthor:"{author}"')
    if not query:
        return None

    try:
        response = _http_get(GOOGLE_BOOKS, {"q": " ".join(query), "maxResults": 5})
        response.raise_for_status()
        items = response.json().get("items", [])
    except Exception:
        return None

    if not items:
        return None

    info = items[0].get("volumeInfo", {})
    metadata = Metadata(source="googlebooks")
    metadata.title = (info.get("title") or "").strip()
    if info.get("subtitle"):
        metadata.title = f"{metadata.title}: {info['subtitle'].strip()}"
    metadata.authors = [a for a in (info.get("authors") or []) if a][:3]
    metadata.publisher = (info.get("publisher") or "").strip()
    metadata.published = (info.get("publishedDate") or "").strip()
    metadata.description = (info.get("description") or "").strip()[:2000]

    for identifier in info.get("industryIdentifiers", []):
        if identifier.get("type") == "ISBN_13":
            metadata.isbn = identifier.get("identifier", "")
            break

    links = info.get("imageLinks") or {}
    cover_url = links.get("extraLarge") or links.get("large") or links.get("thumbnail")
    if cover_url:
        metadata.cover_data = fetch_cover(cover_url.replace("http://", "https://"))

    return metadata if metadata.title else None


def fetch_cover(url: str) -> bytes | None:
    try:
        response = _http_get(url)
        response.raise_for_status()
        data = response.content
    except Exception:
        return None

    # Open Library serves a 1x1 placeholder when it has no cover.
    if not data or len(data) < 3000:
        return None
    if len(data) > MAX_COVER_BYTES:
        data = _downscale(data) or data
    return data


def _downscale(data: bytes, max_side: int = 1600) -> bytes | None:
    try:
        import io

        from PIL import Image

        image = Image.open(io.BytesIO(data))
        image.thumbnail((max_side, max_side))
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format="JPEG", quality=85, optimize=True)
        return buffer.getvalue()
    except Exception:
        return None


def lookup(title: str, author: str = "") -> Metadata | None:
    """Open Library first (better coverage of older books), Google Books second."""
    for search in (search_openlibrary, search_google_books):
        found = search(title, author)
        if found:
            return found

    # Retry title-only: a wrong author guess from the filename otherwise
    # suppresses an otherwise-good match.
    if author:
        for search in (search_openlibrary, search_google_books):
            found = search(title, "")
            if found:
                return found
    return None


def merge(base: Metadata, found: Metadata | None) -> Metadata:
    """Overlay looked-up metadata onto what we already had, filling gaps only."""
    if found is None:
        return base

    result = Metadata(
        title=found.title or base.title,
        authors=found.authors or base.authors,
        language=base.language or found.language,
        publisher=found.publisher or base.publisher,
        published=found.published or base.published,
        isbn=found.isbn or base.isbn,
        description=found.description or base.description,
        series=base.series or found.series,
        series_index=base.series_index if base.series_index is not None else found.series_index,
        cover_data=base.cover_data or found.cover_data,
        cover_media_type=base.cover_media_type,
        source=found.source,
    )
    if result.cover_data is found.cover_data and found.cover_data:
        result.cover_media_type = "image/jpeg"
    return result
