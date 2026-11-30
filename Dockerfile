FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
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
COPY dataset/pei-demo-2026q3-v1.zip ./dataset/pei-demo-2026q3-v1.zip

USER pei
STOPSIGNAL SIGINT
CMD ["python", "-B", "-m", "demo.energy_web", "--bind", "0.0.0.0", "--demo-users"]
