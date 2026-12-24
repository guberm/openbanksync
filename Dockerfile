FROM python:3.13-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN pip install --no-cache-dir .

ENV OPENBANKSYNC_DB=/data/openbanksync.db \
    OPENBANKSYNC_PUBLIC_URL=http://127.0.0.1:8787

VOLUME ["/data"]
EXPOSE 8787

CMD ["openbanksync", "serve", "--host", "0.0.0.0", "--port", "8787"]
