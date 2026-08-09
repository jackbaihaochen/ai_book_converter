"""Local drag-and-drop web interface.

Deliberately local-only: it binds to loopback by default, holds jobs in memory,
and writes into a temporary directory. It is a convenience wrapper around the
same pipeline the CLI uses, not a service.
"""

from __future__ import annotations

import asyncio
import json
import queue
import shutil
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from .. import config as config_module
from .. import pipeline

STATIC = Path(__file__).parent / "static"
#: Upload ceiling, matching Amazon's own per-file limit.
MAX_UPLOAD_BYTES = 200 * 1024 * 1024


@dataclass
class Job:
    id: str
    name: str
    work_dir: Path
    events: queue.Queue = field(default_factory=queue.Queue)
    output: Path | None = None
    report: dict | None = None
    error: str = ""
    done: bool = False


JOBS: dict[str, Job] = {}


def _report_to_dict(report) -> dict:
    return {
        "source": report.source_kind,
        "pages": report.pages_total,
        "ocr_pages": report.pages_ocred,
        "ocr_backend": report.ocr_backend,
        "ocr_confidence": (
            round(report.ocr_confidence, 1) if report.ocr_confidence is not None else None
        ),
        "chapters": report.chapters,
        "words": report.words,
        "images": report.images,
        "headers_stripped": report.headers_stripped,
        "hyphens_joined": report.hyphens_joined,
        "toc_source": report.toc_source,
        "metadata_source": report.metadata_source,
        "validation": report.validation,
        "warnings": report.warnings,
    }


def _run_job(job: Job, source: Path, options: pipeline.Options, cfg) -> None:
    def progress(message: str, fraction: float) -> None:
        job.events.put({"type": "progress", "message": message, "fraction": fraction})

    try:
        result = pipeline.convert(source, job.work_dir / "book.epub", options, cfg, progress)
        job.output = result.output
        job.report = _report_to_dict(result.document.report)
        job.events.put({"type": "done", "report": job.report})
    except Exception as exc:
        job.error = str(exc)
        job.events.put({"type": "error", "message": str(exc)})
    finally:
        job.done = True


async def index(request: Request) -> HTMLResponse:
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"))


async def start_convert(request: Request) -> JSONResponse:
    form = await request.form()
    upload = form.get("file")
    if upload is None or not getattr(upload, "filename", ""):
        return JSONResponse({"error": "no file uploaded"}, status_code=400)

    work_dir = Path(tempfile.mkdtemp(prefix="bookconv-web-"))
    source = work_dir / Path(upload.filename).name

    size = 0
    with source.open("wb") as handle:
        while chunk := await upload.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                handle.close()
                shutil.rmtree(work_dir, ignore_errors=True)
                return JSONResponse({"error": "file exceeds 200 MB"}, status_code=413)
            handle.write(chunk)

    cfg = config_module.load()
    options = pipeline.Options(
        ocr=str(form.get("ocr") or "auto"),
        language=str(form.get("lang") or cfg.ocr_language),
        dpi=int(form.get("dpi") or cfg.ocr_dpi),
        jobs=4,
        lookup=str(form.get("lookup", "true")).lower() != "false",
        title=str(form.get("title") or ""),
        author=str(form.get("author") or ""),
    )

    job = Job(id=uuid.uuid4().hex[:12], name=source.name, work_dir=work_dir)
    JOBS[job.id] = job

    threading.Thread(
        target=_run_job, args=(job, source, options, cfg), daemon=True
    ).start()

    return JSONResponse({"job": job.id})


async def events(request: Request) -> StreamingResponse:
    job = JOBS.get(request.path_params["job_id"])
    if job is None:
        return JSONResponse({"error": "unknown job"}, status_code=404)

    async def stream():
        loop = asyncio.get_running_loop()
        while True:
            try:
                event = await loop.run_in_executor(None, job.events.get, True, 30)
            except queue.Empty:
                if job.done:
                    break
                yield ": keepalive\n\n"
                continue
            yield f"data: {json.dumps(event)}\n\n"
            if event["type"] in ("done", "error"):
                break

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def download(request: Request) -> FileResponse | JSONResponse:
    job = JOBS.get(request.path_params["job_id"])
    if job is None or not job.output or not job.output.exists():
        return JSONResponse({"error": "not ready"}, status_code=404)

    stem = Path(job.name).stem
    return FileResponse(
        job.output,
        media_type="application/epub+zip",
        filename=f"{stem}.epub",
    )


async def send_to_kindle(request: Request) -> JSONResponse:
    job = JOBS.get(request.path_params["job_id"])
    if job is None or not job.output or not job.output.exists():
        return JSONResponse({"error": "not ready"}, status_code=404)

    from ..deliver import kindle_mail

    cfg = config_module.load()
    ok, reason = cfg.can_send_to_kindle()
    if not ok:
        return JSONResponse({"error": reason}, status_code=400)

    try:
        kindle_mail.send(job.output, cfg, subject=Path(job.name).stem)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)

    return JSONResponse({"sent": cfg.kindle_address})


async def status(request: Request) -> JSONResponse:
    cfg = config_module.load()
    ok, reason = cfg.can_send_to_kindle()
    return JSONResponse(
        {
            "can_send": ok,
            "send_reason": reason,
            "kindle_address": cfg.kindle_address,
            "default_lang": cfg.ocr_language,
            "default_dpi": cfg.ocr_dpi,
        }
    )


app = Starlette(
    routes=[
        Route("/", index),
        Route("/api/status", status),
        Route("/api/convert", start_convert, methods=["POST"]),
        Route("/api/events/{job_id}", events),
        Route("/api/download/{job_id}", download),
        Route("/api/send/{job_id}", send_to_kindle, methods=["POST"]),
    ]
)


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level="warning")
