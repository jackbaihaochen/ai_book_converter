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

## Quick start with Docker (recommended on macOS)

This is the easiest route: no Python setup, no installing Tesseract by hand.

**Apple Silicon (M1–M4) builds natively.** The base image is multi-arch, every Python
dependency ships an `aarch64` wheel or is pure Python, and Tesseract comes from Debian's arm64
packages — nothing compiles from source.

> Don't add `platform: linux/amd64` to `docker-compose.yml`. It's a common reflex when a build
> misbehaves, but here it forces the whole container through Rosetta emulation, and OCR — the
> slowest part of the job — takes the brunt of it. The native build is the fast one.

**1. Install Docker Desktop** — [docker.com/products/docker-desktop](https://www.docker.com/products/docker-desktop/).
Open it once and wait for the whale icon in the menu bar to stop animating. Check it works:

```bash
docker --version
```

**2. Get the code**

```bash
git clone https://github.com/jackbaihaochen/ai_book_converter.git
cd ai_book_converter
```

**3. Build the image** — a few minutes the first time, seconds afterwards:

```bash
docker compose build
```

**4. Start it**

```bash
docker compose up -d
```

**5. Open [http://localhost:8000](http://localhost:8000)** and drag a book onto the page. When
it finishes you get a report and a **Download EPUB** button.

That's the whole loop. To stop it: `docker compose down`.

### Getting the EPUB onto your Kindle

Easiest first time: download the EPUB from the web UI, then email it to your `@kindle.com`
address yourself, or use Amazon's Send to Kindle app.

To have bookconv send it for you, create the config once:

```bash
docker compose run --rm bookconv config --init
```

That writes `config/config.toml` in this folder. Open it in any editor and fill in your Kindle
address and SMTP details — for Gmail you need an
[app password](https://myaccount.google.com/apppasswords), not your normal password:

```toml
[kindle]
address = "yourname@kindle.com"
from_address = "you@gmail.com"
smtp_host = "smtp.gmail.com"
smtp_port = 587
smtp_user = "you@gmail.com"
smtp_password = "your-16-char-app-password"
```

Then restart (`docker compose restart`) and a **Send to Kindle** button appears in the UI.

> Amazon only accepts documents from addresses on your *Approved Personal Document E-mail
> List* — add `from_address` there under Amazon → Manage Your Content and Devices →
> Preferences, or the mail is silently discarded.

### Using the command line in Docker

Anything you drop in the `books/` folder appears inside the container at `/books`:

```bash
cp ~/Downloads/some-book.pdf books/

docker compose run --rm bookconv info some-book.pdf
docker compose run --rm bookconv convert some-book.pdf --send
docker compose run --rm bookconv fetch "communist manifesto" --send
```

The converted `.epub` lands back in `books/` on your Mac.

### Optional settings

Copy `.env.example` to `.env` and uncomment what you want:

```bash
cp .env.example .env
```

- **API keys** (`MISTRAL_API_KEY` and friends) — optional, only to improve OCR on bad scans.
  Take effect on restart.
- **`TESSERACT_LANGS`** — extra OCR languages, e.g. `deu fra chi-sim`. Baked into the image, so
  run `docker compose build` again after changing it, then pass `--lang deu` when converting.
- **`INSTALL_CALIBRE=true`** — needed for MOBI/AZW3 input. Adds ~500 MB; rebuild after setting.
- **`BOOKCONV_PORT`** — if something else already uses port 8000.

### If something goes wrong

| Symptom | Fix |
|---|---|
| `Cannot connect to the Docker daemon` | Docker Desktop isn't running — open it and wait for the menu-bar icon to settle. |
| Port 8000 already in use | Set `BOOKCONV_PORT=8001` in `.env`, then `docker compose up -d`. |
| Page won't load | `docker compose logs bookconv` shows why. |
| Permission errors on `books/` or `config/` (Linux only) | `sudo chown -R 1000:1000 books config`. Not needed on macOS. |
| Changed `.env` and nothing happened | `docker compose up -d` again; for `TESSERACT_LANGS` or `INSTALL_CALIBRE`, rebuild. |

## Install without Docker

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
