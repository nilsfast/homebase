FROM ghcr.io/astral-sh/uv:0.11.16 AS uv

FROM python:3.14-slim AS build
COPY --from=uv /uv /bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so that code changes do not reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra pdf --no-install-project
# schema.yaml is what src/homebase/example-schema.yaml links to.
COPY README.md LICENSE schema.yaml ./
COPY src ./src
RUN uv sync --frozen --no-dev --extra pdf --no-editable

FROM python:3.14-slim
# Pango and HarfBuzz for WeasyPrint (PDF export), DejaVu for umlauts and symbols.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 1000 --create-home homebase \
    && install -d -o homebase -g homebase /data
COPY --from=build /app/.venv /app/.venv
# The example schema, as a default. Mount your own over it.
COPY schema.yaml /config/schema.yaml
ENV PATH=/app/.venv/bin:$PATH \
    HOMEBASE_HOST=0.0.0.0 \
    HOMEBASE_PORT=8000 \
    HOMEBASE_DB_PATH=/data/db.json \
    HOMEBASE_SCHEMA_PATH=/config/schema.yaml
USER homebase
# Mount the directory, never db.json alone: it is replaced on every save.
VOLUME /data
EXPOSE 8000
# The home page reads the database, so an unreadable /data shows as unhealthy.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"HOMEBASE_PORT\"]}/', timeout=4)"]
CMD ["homebase", "serve"]
