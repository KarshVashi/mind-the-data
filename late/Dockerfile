# The late-trip checker's web service (ADR-022): the page, the API and /mcp (ADR-024) only.
# No collector code and no AWS libraries: the daily load runs in GitHub
# Actions, and this image only reads the store.
#
#   docker build --file late/Dockerfile --tag mtd-late .
#   docker run --env LATE_DATABASE_URL --publish 8000:8000 mtd-late
#
# The same image runs `python -m mtd_late migrate` and `grant-reader` to set
# up a database (docs/runbook.md, Late-trip checker).

FROM ghcr.io/astral-sh/uv:0.11.16@sha256:440fd6477af86a2f1b38080c539f1672cd22acb1b1a47e321dba5158ab08864d AS uv

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /src
COPY pyproject.toml uv.lock ./
# The web group alone, from the lock: FastAPI, uvicorn, psycopg and the MCP SDK.
RUN uv sync --locked --only-group late --no-install-project

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
RUN groupadd --system --gid 10001 late \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin late
COPY --from=build /opt/venv /opt/venv
COPY pg/mtd_pg /app/mtd_pg
COPY late/mtd_late /app/mtd_late
ENV PATH=/opt/venv/bin:/usr/local/bin:/usr/bin:/bin \
    PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "mtd_late", "serve"]
