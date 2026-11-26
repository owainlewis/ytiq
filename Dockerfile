# ytiq as one container: the built UI served by FastAPI, with the SQLite file
# streamed to Cloud Storage by Litestream. See deploy/README.md.

FROM node:22-slim AS web
RUN corepack enable && corepack prepare pnpm@10.12.1 --activate
WORKDIR /src/web
COPY web/package.json web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY web/ ./
# Writes into /src/ytiq/static (vite outDir is ../ytiq/static).
RUN pnpm build

FROM python:3.12-slim
# BuildKit sets this; the classic builder Cloud Build uses does not.
ARG TARGETARCH=amd64
ARG LITESTREAM_VERSION=0.3.13
ADD https://github.com/benbjohnson/litestream/releases/download/v${LITESTREAM_VERSION}/litestream-v${LITESTREAM_VERSION}-linux-${TARGETARCH}.tar.gz /tmp/litestream.tar.gz
RUN tar -xzf /tmp/litestream.tar.gz -C /usr/local/bin litestream && rm /tmp/litestream.tar.gz

COPY --from=ghcr.io/astral-sh/uv:0.9.17 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY ytiq ./ytiq
COPY --from=web /src/ytiq/static ./ytiq/static
RUN uv sync --frozen --no-dev

COPY deploy/litestream.yml /etc/litestream.yml
COPY deploy/entrypoint.sh /entrypoint.sh

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    YTIQ_DB_PATH=/data/ytiq.db \
    PORT=8080
EXPOSE 8080
CMD ["/entrypoint.sh"]
