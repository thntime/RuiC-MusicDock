FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MUSICDOCK_HOST=0.0.0.0 \
    MUSICDOCK_PORT=8765 \
    MUSICDOCK_HOME=/data \
    MUSICDOCK_MUSIC_DIR=/music

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY musicdock ./musicdock
COPY web ./web

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -e . \
    && mkdir -p /data /music

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)"

CMD ["python", "-m", "musicdock", "serve", "--no-open"]
