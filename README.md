# bookconv

Turn book files you already have — PDFs, page scans, EPUB, MOBI, AZW3, DJVU, CBZ — into a
proper Kindle-ready EPUB.

The point is not to wrap page images in an ebook container. If a book is scanned, the text is
recovered with OCR so it **reflows**: you get font sizing, dictionary lookup, highlights and
search, instead of pinch-zooming a photograph of a page.

```bash
bookconv convert ~/Downloads/some-book.pdf --send
```

## What it actually does

Getting text out of a PDF is the easy part. Most of the work is undoing the fact that the book
was laid out for paper:

- **Running headers and footers are removed.** The chapter title printed at the top of every
  page becomes noise repeated every few hundred words in a reflowable book. Detected by
  repetition *and* by sitting at a consistent height on the page, so a repeated line of actual
  prose is not mistaken for furniture.
- **Page numbers are dropped.**
- **Paragraphs are reflowed.** Printed line breaks are an artifact of page width. Lines are
  rejoined into paragraphs using vertical spacing, indentation and line length — including
  across page boundaries, where paragraphs run on constantly.
- **Hyphenated words are rejoined.** A word split as `corre-` / `ction` is put back together.
  Genuine compounds are protected: if the hyphenated form appears elsewhere in the same book,
  the hyphen stays.
- **Chapters are recovered** from the PDF's own bookmarks when it has them (authored metadata
  beats any heuristic), otherwise from font size, weight, centering and chapter-word patterns.
- **Metadata and cover art are looked up** so your Kindle library shows a real title, author and
  cover instead of `Untitled — Unknown`.
- **Kindle-safe styling.** Relative font sizes only, no floats or absolute positioning, and both
  an EPUB3 `nav` document and a legacy `toc.ncx` — Amazon's converter still reads the NCX.

Every conversion ends with a report — pages OCR'd, mean confidence, chapters found, headers
stripped, hyphens rejoined, validation result — so you know whether a book came out clean
without opening it.

## Install

```bash
pip install -e '.[all]'
```

System tools:

| Tool | Needed for | macOS | Debian/Ubuntu |
|---|---|---|---|
| **tesseract** | OCR of scanned books | `brew install tesseract` | `apt install tesseract-ocr` |
| calibre | MOBI/AZW3/FB2 input | `brew install --cask calibre` | [calibre-ebook.com](https://calibre-ebook.com/download) |
| djvulibre | DJVU input | `brew install djvulibre` | `apt install djvulibre-bin` |
| epubcheck | stricter validation | `brew install epubcheck` | `apt install epubcheck` |

Only Tesseract really matters, and only for scans. For non-English books install the matching
language pack (`tesseract-ocr-deu`, `tesseract-ocr-chi-sim`, …) and pass `--lang deu`.

## API keys

**None are required.** The default OCR path is Tesseract: local, offline, free.

Optional, and only to improve OCR on difficult scans — low-contrast photocopies, tight
two-column layouts, heavy footnotes:

| Key | Backend | Rough cost |
|---|---|---|
| `MISTRAL_API_KEY` | Mistral OCR — purpose-built for documents, billed per page | ~$2–4 per 1,000 pages |
| `ANTHROPIC_API_KEY` | Claude vision | per-token |
| `GOOGLE_API_KEY` | Gemini vision | per-token |

Set one and `--ocr auto` (the default) picks it up automatically; otherwise it falls back to
Tesseract. Force a choice with `--ocr tesseract` or `--ocr mistral`. Note that cloud backends
upload page images to that provider.

Metadata lookup uses Open Library and Google Books, which need no key.

## Usage

```bash
bookconv info book.pdf              # is it scanned? does it have a TOC? what's installed?
bookconv convert book.pdf           # → book.epub
bookconv convert book.pdf -o out.epub --ocr mistral --lang eng --dpi 400
bookconv convert scans/ --title "The Tide Tables" --author "Marisol Vega"
bookconv convert book.pdf --max-pages 20   # quick trial before committing to 800 pages
bookconv meta "Frankenstein" --author "Mary Shelley"
bookconv ui                         # drag-and-drop page at http://127.0.0.1:8000
```

### Getting public-domain books

`bookconv fetch` searches Project Gutenberg, downloads, converts and optionally sends — the
whole way from a title to a book on your Kindle:

```bash
bookconv fetch "communist manifesto"        # search, pick from the list, convert
bookconv fetch 61 --send                    # straight to a Gutenberg ID, then to your Kindle
bookconv fetch "moby dick" --pick 1 --no-convert
```

Everything on Gutenberg is public domain and free to redistribute. Their licence header and
footer are stripped automatically, and chapter headings in plain-text editions are detected so
you still get a working table of contents.

Run `bookconv info` first on anything large — it tells you whether OCR will run, which is the
difference between ten seconds and ten minutes.

### Send to Kindle

```bash
bookconv config --init      # then edit ~/.config/bookconv/config.toml
bookconv convert book.pdf --send
```

You need your `@kindle.com` address and SMTP credentials (a Gmail **app password**, not your
account password). The sending address must be on your Amazon *Approved Personal Document
E-mail List*, or Amazon silently discards the mail. Amazon's limit is 200 MB per file.

## Notes

- **Speed.** Tesseract is forced to run single-threaded, because pages are already OCR'd in
  parallel. Left to spawn its own OpenMP pool it contends with itself badly — measured at ~98s
  per page versus ~1s with the limit applied. Use `-j` to set the number of parallel pages.
- **Quality knobs.** If OCR confidence comes back low, try `--dpi 400` first, then a cloud
  backend. The report names the pages that scored worst.
- **Encrypted PDFs** are rejected; remove the password first (`qpdf --decrypt`).
- **CBR** archives aren't supported directly — repack as CBZ.

## Scope

This converts files that are already on your disk. It has no search-and-download integration
with shadow libraries, and `bookconv meta` only reads catalogue metadata for a book you already
have — it does not locate or fetch book files.

## Development

```bash
python -m pytest tests/ -q
```

The suite generates a synthetic book with known text, complete with running headers, page
numbers and hyphenated line breaks, converts it, and scores the result against ground truth. It
then rasterizes that same book into an image-only PDF — a stand-in for a scan — and runs the
real OCR pipeline over it, asserting >97% word-level fidelity against the original. OCR tests
skip automatically when Tesseract is absent.
