"""Project Gutenberg search and download.

The one book source worth wiring in directly: everything on Gutenberg is
public domain, freely redistributable, and available as clean text or EPUB, so
"find me a book and put it on my Kindle" works end to end without touching a
shadow library.

Search goes through Gutendex, the community JSON API over the Gutenberg
catalogue.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

GUTENDEX = "https://gutendex.com/books"
#: Direct download, used when a catalogue entry omits a usable format link.
FALLBACK_TEXT = "https://www.gutenberg.org/cache/epub/{book_id}/pg{book_id}.txt"
TIMEOUT = 45

#: Preference order. EPUB carries the publisher's own structure; plain text is
#: cleaner to re-derive chapters from than Gutenberg's HTML.
FORMAT_PREFERENCE = (
    ("application/epub+zip", ".epub"),
    ("text/plain; charset=utf-8", ".txt"),
    ("text/plain; charset=us-ascii", ".txt"),
    ("text/plain", ".txt"),
)


@dataclass
class GutenbergBook:
    id: int
    title: str
    authors: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    downloads: int = 0
    formats: dict[str, str] = field(default_factory=dict)

    @property
    def author_string(self) -> str:
        return ", ".join(self.authors) if self.authors else "Unknown"

    def best_format(self) -> tuple[str, str] | None:
        """The best available (url, suffix), or None if nothing usable."""
        for media_type, suffix in FORMAT_PREFERENCE:
            for available, url in self.formats.items():
                # Catalogue media types carry charset suffixes inconsistently.
                if available.startswith(media_type.split(";")[0]) and ".zip" not in url:
                    if media_type.startswith("text/plain") and "charset" in available:
                        if "utf-8" not in available and "us-ascii" not in available:
                            continue
                    return url, suffix
        return None


def _http_get(url: str, params: dict | None = None):
    import httpx

    return httpx.get(
        url,
        params=params,
        timeout=TIMEOUT,
        follow_redirects=True,
        headers={"User-Agent": "bookconv/0.1 (personal ebook conversion)"},
    )


def _parse(entry: dict) -> GutenbergBook:
    return GutenbergBook(
        id=int(entry.get("id", 0)),
        title=" ".join(str(entry.get("title", "")).split()),
        authors=[a.get("name", "") for a in entry.get("authors", []) if a.get("name")],
        languages=list(entry.get("languages") or []),
        downloads=int(entry.get("download_count") or 0),
        formats=dict(entry.get("formats") or {}),
    )


def search(query: str, limit: int = 10) -> list[GutenbergBook]:
    """Search the Gutenberg catalogue by title and author."""
    try:
        response = _http_get(GUTENDEX, {"search": query})
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        raise RuntimeError(f"Gutenberg search failed: {exc}") from exc

    return [_parse(entry) for entry in payload.get("results", [])[:limit]]


def get(book_id: int) -> GutenbergBook | None:
    """Look up a single catalogue entry by its Gutenberg ID."""
    try:
        response = _http_get(f"{GUTENDEX}/{book_id}")
        response.raise_for_status()
        return _parse(response.json())
    except Exception:
        return None


def download(book: GutenbergBook, directory: Path) -> Path:
    """Download ``book`` into ``directory``, returning the saved path."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    chosen = book.best_format()
    if chosen:
        url, suffix = chosen
    else:
        url, suffix = FALLBACK_TEXT.format(book_id=book.id), ".txt"

    safe_author = book.authors[0] if book.authors else "Unknown"
    stem = f"{book.title} - {safe_author}".replace("/", "-")[:120]
    target = directory / f"{stem}{suffix}"

    try:
        response = _http_get(url)
        response.raise_for_status()
        data = response.content
    except Exception as exc:
        raise RuntimeError(f"could not download Gutenberg #{book.id}: {exc}") from exc

    if not data:
        raise RuntimeError(f"Gutenberg #{book.id} returned an empty file")

    target.write_bytes(data)
    return target


BOILERPLATE_START = "*** START OF"
BOILERPLATE_END = "*** END OF"


def strip_boilerplate(text: str) -> str:
    """Remove Gutenberg's licence header and footer from a plain-text book.

    Left in place it becomes a chapter of legal text at each end of the EPUB.
    The markers are stable across the catalogue; if they are missing the text
    is returned untouched rather than guessing.
    """
    start = text.find(BOILERPLATE_START)
    if start != -1:
        line_end = text.find("\n", start)
        if line_end != -1:
            text = text[line_end + 1 :]

    end = text.find(BOILERPLATE_END)
    if end != -1:
        text = text[:end]

    return text.strip("\n")
