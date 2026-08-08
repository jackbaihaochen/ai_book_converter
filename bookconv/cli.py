"""Command line interface."""

from __future__ import annotations

import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn
from rich.table import Table

from . import config as config_module
from . import pipeline
from .model import QualityReport

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Convert book files (PDF, scans, EPUB, MOBI, DJVU, CBZ) into Kindle-ready EPUB.",
)
console = Console()


def _print_report(report: QualityReport, output: Path) -> None:
    table = Table(title="Conversion report", show_header=False, title_justify="left")
    table.add_column(style="dim")
    table.add_column()

    table.add_row("source", report.source_kind or "unknown")
    if report.pages_total:
        table.add_row("pages", str(report.pages_total))
    if report.pages_ocred:
        confidence = (
            f" at {report.ocr_confidence:.1f}% mean confidence"
            if report.ocr_confidence is not None
            else ""
        )
        table.add_row("OCR", f"{report.pages_ocred} page(s) via {report.ocr_backend}{confidence}")
    table.add_row("chapters", f"{report.chapters} (from {report.toc_source})")
    table.add_row("words", f"{report.words:,}")
    if report.images:
        table.add_row("images", str(report.images))
    if report.headers_stripped:
        table.add_row("headers/footers removed", str(report.headers_stripped))
    if report.hyphens_joined:
        table.add_row("hyphenated words rejoined", str(report.hyphens_joined))
    table.add_row("metadata", report.metadata_source)
    table.add_row("validation", report.validation)
    table.add_row("output", str(output))

    console.print(table)

    for warning in report.warnings:
        console.print(f"[yellow]![/yellow] {warning}")


@app.command()
def convert(
    source: Path = typer.Argument(..., help="Book file to convert (or a folder of page images)."),
    output: Path = typer.Option(None, "--output", "-o", help="Output .epub path."),
    ocr: str = typer.Option(
        "auto",
        "--ocr",
        help="OCR backend: auto, tesseract, mistral, claude, gemini, none.",
    ),
    language: str = typer.Option(
        None, "--lang", help="Tesseract language pack, e.g. eng, deu, eng+fra."
    ),
    dpi: int = typer.Option(None, "--dpi", help="Rasterizing resolution for scanned pages."),
    jobs: int = typer.Option(4, "--jobs", "-j", help="Parallel OCR workers."),
    title: str = typer.Option("", "--title", help="Override the book title."),
    author: str = typer.Option("", "--author", help="Override the author."),
    no_lookup: bool = typer.Option(
        False, "--no-lookup", help="Skip the online metadata and cover lookup."
    ),
    max_pages: int = typer.Option(
        0, "--max-pages", help="Only process the first N pages (for a quick trial)."
    ),
    send: bool = typer.Option(False, "--send", help="Email the result to your Kindle."),
    keep_work: bool = typer.Option(False, "--keep-work", help="Keep the temporary work directory."),
) -> None:
    """Convert a book file into a Kindle-ready EPUB."""
    cfg = config_module.load()

    if ocr not in ("auto", "tesseract", "mistral", "claude", "gemini", "none"):
        console.print(f"[red]unknown OCR backend:[/red] {ocr}")
        raise typer.Exit(2)

    options = pipeline.Options(
        ocr=ocr if ocr != "auto" else cfg.ocr_backend,
        language=language or cfg.ocr_language,
        dpi=dpi or cfg.ocr_dpi,
        jobs=jobs,
        lookup=not no_lookup,
        title=title,
        author=author,
        max_pages=max_pages,
        keep_work=keep_work,
    )

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.percentage:>3.0f}%"),
        console=console,
    ) as progress_bar:
        task = progress_bar.add_task("starting", total=100)

        def report_progress(message: str, fraction: float) -> None:
            progress_bar.update(task, description=message, completed=fraction * 100)

        try:
            result = pipeline.convert(source, output, options, cfg, report_progress)
        except Exception as exc:
            progress_bar.stop()
            console.print(f"[red]conversion failed:[/red] {exc}")
            raise typer.Exit(1) from exc

    console.print()
    _print_report(result.document.report, result.output)

    if result.work_dir:
        console.print(f"[dim]work directory kept at {result.work_dir}[/dim]")

    if send:
        from .deliver import kindle_mail

        ok, reason = cfg.can_send_to_kindle()
        if not ok:
            console.print(f"[red]cannot send:[/red] {reason}")
            raise typer.Exit(1)
        console.print(f"sending to {cfg.kindle_address} …")
        try:
            kindle_mail.send(result.output, cfg)
        except Exception as exc:
            console.print(f"[red]send failed:[/red] {exc}")
            raise typer.Exit(1) from exc
        console.print("[green]sent[/green] — it should appear on your Kindle shortly")


@app.command()
def info(
    source: Path = typer.Argument(..., help="File to inspect."),
    sample: int = typer.Option(40, "--sample", help="How many PDF pages to classify."),
) -> None:
    """Diagnose a file: format, page count, whether it needs OCR, and tooling status."""
    try:
        details = pipeline.inspect(source, sample=sample)
    except Exception as exc:
        console.print(f"[red]could not inspect:[/red] {exc}")
        raise typer.Exit(1) from exc

    table = Table(show_header=False, title=f"{source.name}", title_justify="left")
    table.add_column(style="dim")
    table.add_column()

    table.add_row("format", details["summary"])
    if details["size_mb"]:
        table.add_row("size", f"{details['size_mb']} MB")
    if details["pages"]:
        table.add_row("pages", str(details["pages"]))
    table.add_row("needs OCR", "yes" if details["needs_ocr"] else "no")
    table.add_row("has outline (TOC)", "yes" if details["has_outline"] else "no")
    if details.get("language"):
        table.add_row("language", details["language"])
    if details["encrypted"]:
        table.add_row("encrypted", "[red]yes — remove the password first[/red]")
    table.add_row("guessed title", details["guessed_title"] or "—")
    table.add_row("guessed author", details["guessed_author"] or "—")
    table.add_row("tesseract", details["tesseract"])
    table.add_row("calibre", details["calibre"])
    if details["note"]:
        table.add_row("note", details["note"])

    console.print(table)


@app.command()
def meta(
    query: str = typer.Argument(..., help="Book title to look up."),
    author: str = typer.Option("", "--author", help="Narrow the search by author."),
) -> None:
    """Look up book metadata and cover art."""
    from .meta import lookup as meta_lookup

    found = meta_lookup.lookup(query, author)
    if not found:
        console.print("[yellow]no match found[/yellow]")
        raise typer.Exit(1)

    table = Table(show_header=False, title="Match", title_justify="left")
    table.add_column(style="dim")
    table.add_column()
    table.add_row("title", found.title)
    table.add_row("author", found.author_string)
    if found.publisher:
        table.add_row("publisher", found.publisher)
    if found.published:
        table.add_row("published", found.published)
    if found.isbn:
        table.add_row("isbn", found.isbn)
    table.add_row("cover", "found" if found.cover_data else "none")
    table.add_row("source", found.source)
    console.print(table)


@app.command()
def fetch(
    query: str = typer.Argument(
        ..., help="Title/author to search for, or a Project Gutenberg ID."
    ),
    output: Path = typer.Option(None, "--output", "-o", help="Output .epub path."),
    convert_it: bool = typer.Option(
        True, "--convert/--no-convert", help="Convert the download to EPUB."
    ),
    send: bool = typer.Option(False, "--send", help="Email the result to your Kindle."),
    pick: int = typer.Option(
        0, "--pick", help="Choose the Nth search result (1-based) without prompting."
    ),
) -> None:
    """Find and download a public-domain book from Project Gutenberg.

    Everything on Gutenberg is public domain and free to redistribute.
    """
    from .meta import gutenberg

    cfg = config_module.load()

    if query.strip().isdigit():
        book = gutenberg.get(int(query.strip()))
        if book is None:
            console.print(f"[red]no Gutenberg book with id[/red] {query}")
            raise typer.Exit(1)
        chosen = book
    else:
        try:
            results = gutenberg.search(query)
        except Exception as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(1) from exc

        if not results:
            console.print("[yellow]nothing found[/yellow]")
            raise typer.Exit(1)

        table = Table(title=f"Project Gutenberg: {query}", title_justify="left")
        table.add_column("#", style="dim", width=3)
        table.add_column("title")
        table.add_column("author")
        table.add_column("id", style="dim")
        for index, item in enumerate(results, start=1):
            table.add_row(str(index), item.title, item.author_string, str(item.id))
        console.print(table)

        if pick:
            index = pick
        elif len(results) == 1:
            index = 1
        else:
            index = typer.prompt("which one? (number)", type=int, default=1)

        if not 1 <= index <= len(results):
            console.print("[red]no such result[/red]")
            raise typer.Exit(1)
        chosen = results[index - 1]

    console.print(f"downloading [bold]{chosen.title}[/bold] …")
    directory = Path(output).parent if output else Path.cwd()
    try:
        downloaded = gutenberg.download(chosen, directory)
    except Exception as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    console.print(f"saved [bold]{downloaded}[/bold]")

    if not convert_it:
        return

    target = output or downloaded.with_suffix(".epub")
    if downloaded.resolve() == Path(target).resolve():
        target = downloaded.with_name(downloaded.stem + "-converted.epub")

    options = pipeline.Options(
        lookup=False,  # Gutenberg's own metadata is already correct
        title=chosen.title,
        author=chosen.authors[0] if chosen.authors else "",
    )

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.percentage:>3.0f}%"),
        console=console,
    ) as progress_bar:
        task = progress_bar.add_task("starting", total=100)

        def report_progress(message: str, fraction: float) -> None:
            progress_bar.update(task, description=message, completed=fraction * 100)

        try:
            result = pipeline.convert(downloaded, target, options, cfg, report_progress)
        except Exception as exc:
            progress_bar.stop()
            console.print(f"[red]conversion failed:[/red] {exc}")
            raise typer.Exit(1) from exc

    console.print()
    _print_report(result.document.report, result.output)

    if send:
        from .deliver import kindle_mail

        ok, reason = cfg.can_send_to_kindle()
        if not ok:
            console.print(f"[red]cannot send:[/red] {reason}")
            raise typer.Exit(1)
        console.print(f"sending to {cfg.kindle_address} …")
        kindle_mail.send(result.output, cfg)
        console.print("[green]sent[/green]")


@app.command()
def ui(
    port: int = typer.Option(8000, "--port", "-p", help="Port to listen on."),
    host: str = typer.Option("127.0.0.1", "--host", help="Address to bind."),
) -> None:
    """Start the local drag-and-drop web interface."""
    try:
        from .web.server import serve
    except ImportError as exc:
        console.print(
            "[red]the web UI needs extra packages:[/red] pip install 'bookconv[ui]'"
        )
        raise typer.Exit(1) from exc

    console.print(f"bookconv UI on [bold]http://{host}:{port}[/bold]  (ctrl-c to stop)")
    serve(host=host, port=port)


@app.command()
def config(
    init: bool = typer.Option(False, "--init", help="Create the config file if absent."),
    show: bool = typer.Option(False, "--show", help="Show the resolved configuration."),
) -> None:
    """Show or create the configuration file."""
    path = config_module.config_path()

    if init:
        created = config_module.write_template(path)
        console.print(f"config file: [bold]{created}[/bold]")
        console.print("edit it to set your Kindle address, SMTP details, or API keys")
        return

    cfg = config_module.load(path)
    table = Table(show_header=False, title=str(path), title_justify="left")
    table.add_column(style="dim")
    table.add_column()
    table.add_row("exists", "yes" if path.exists() else "no (run: bookconv config --init)")
    table.add_row("OCR backend", cfg.ocr_backend)
    table.add_row("OCR language", cfg.ocr_language)
    table.add_row("OCR dpi", str(cfg.ocr_dpi))
    for name in ("mistral", "anthropic", "gemini"):
        table.add_row(f"{name} key", "set" if cfg.key(name) else "not set")
    table.add_row("kindle address", cfg.kindle_address or "not set")
    ok, reason = cfg.can_send_to_kindle()
    table.add_row("can send", "yes" if ok else f"no — {reason}")
    console.print(table)

    if show and not path.exists():
        console.print("[dim]using built-in defaults[/dim]")


def main() -> None:
    try:
        app()
    except KeyboardInterrupt:  # pragma: no cover
        console.print("\n[dim]interrupted[/dim]")
        sys.exit(130)


if __name__ == "__main__":  # pragma: no cover
    main()
