FROM node:24-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ .
RUN npm run build

FROM python:3.13-slim AS backend
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev
COPY backend/pulse ./pulse
COPY backend/alembic.ini ./
COPY backend/migrations/ ./migrations/
RUN useradd --uid 10001 --no-create-home pulse
COPY --from=frontend /build/dist /app/site
ENV PULSE_FRONTEND_DIR=/app/site
USER pulse
EXPOSE 8000
CMD ["uvicorn", "pulse.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
