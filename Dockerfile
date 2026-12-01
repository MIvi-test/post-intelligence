FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
FROM node:24-bookworm-slim AS frontend
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend ./
RUN npm run build

FROM python:3.13-slim-bookworm

WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --no-create-home pei
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
ENV PATH="/app/.venv/bin:$PATH"
COPY backend ./backend
COPY demo ./demo
COPY docs/03_ENERGY_ANALYTICS.md docs/04_INFRASTRUCTURE_MAP.md docs/05_CRISIS_NAVIGATOR.md docs/06_SIMULATION_MATH.md docs/07_SAVINGS_PORTFOLIO.md ./docs/
COPY scripts/audit_demo_archive.py scripts/stage_demo_archive.py scripts/validate_v2_archive.py ./scripts/
COPY --from=frontend /ui/dist ./frontend/dist
COPY dataset/pei-demo-2026q3-v1.zip ./dataset/pei-demo-2026q3-v1.zip
COPY dataset/geography/veliky-novgorod*.csv ./dataset/geography/
COPY examples/import ./examples/import

USER pei
STOPSIGNAL SIGINT
CMD ["python", "-B", "-m", "demo.http_api", "--bind", "0.0.0.0"]
