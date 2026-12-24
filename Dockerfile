FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OPENBANKSYNC_DB=/data/openbanksync.db \
    OPENBANKSYNC_PUBLIC_URL=http://127.0.0.1:8787

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 openbanksync \
    && mkdir -p /data \
    && chown openbanksync:openbanksync /data

USER openbanksync

VOLUME ["/data"]
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/healthz')" || exit 1

CMD ["openbanksync", "serve", "--host", "0.0.0.0", "--port", "8787"]
