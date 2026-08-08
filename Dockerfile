# bookconv — runs the web UI and the CLI.
#
# Builds natively on Apple Silicon and Intel alike: every dependency either
# ships arm64/amd64 wheels or comes from Debian, so there is no emulation and
# no platform pinning needed.

FROM python:3.12-slim-bookworm

#: Extra Tesseract language packs, space-separated Debian package suffixes.
#: e.g. --build-arg TESSERACT_LANGS="deu fra chi-sim"
ARG TESSERACT_LANGS=""
#: Calibre adds MOBI/AZW3 input but roughly half a gigabyte to the image, so
#: it is opt-in: --build-arg INSTALL_CALIBRE=true
ARG INSTALL_CALIBRE=false

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    # Pages are OCR'd in parallel already; Tesseract's own thread pool only
    # contends with that. See bookconv/ocr/tesseract.py.
    OMP_THREAD_LIMIT=1

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        tesseract-ocr \
        tesseract-ocr-eng \
        tesseract-ocr-osd \
        djvulibre-bin \
        poppler-utils \
        libglib2.0-0 \
    ; \
    for lang in ${TESSERACT_LANGS}; do \
        apt-get install -y --no-install-recommends "tesseract-ocr-${lang}"; \
    done; \
    if [ "${INSTALL_CALIBRE}" = "true" ]; then \
        apt-get install -y --no-install-recommends calibre; \
    fi; \
    apt-get clean; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependency metadata first so `pip install` stays cached across code edits.
COPY pyproject.toml README.md ./
COPY bookconv/__init__.py ./bookconv/
RUN pip install --no-cache-dir '.[all]'

COPY bookconv ./bookconv
COPY tests ./tests
RUN pip install --no-cache-dir --no-deps -e .

# Run unprivileged. /books is the bind-mount point for your library and /work
# holds in-flight conversions.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /books /work /home/app/.config/bookconv \
    && chown -R app:app /books /work /home/app /app

USER app
ENV HOME=/home/app \
    TMPDIR=/work
WORKDIR /books

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/status', timeout=4).status==200 else 1)"

ENTRYPOINT ["bookconv"]
# 0.0.0.0 so the port is reachable from the host; the container is the only
# thing listening on it.
CMD ["ui", "--host", "0.0.0.0", "--port", "8000"]
