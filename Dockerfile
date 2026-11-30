# LiveKit Cloud agent image (voice worker). Built by `lk agent create/deploy` from the repo root.
# DRAFT - never built or deployed yet. Python 3.12 matches production (CLAUDE.md).
# LiveKit injects LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET itself: never set them.
# syntax=docker/dockerfile:1
ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim AS base
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1

FROM base AS build
RUN apt-get update && apt-get install -y --no-install-recommends gcc g++ python3-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN python -m venv .venv
ENV PATH="/app/.venv/bin:$PATH"
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend ./backend
COPY rag ./rag

FROM base
ARG UID=10001
RUN adduser --disabled-password --gecos "" --home "/app" --shell "/sbin/nologin" --uid "${UID}" appuser
WORKDIR /app
COPY --from=build --chown=appuser:appuser /app /app
ENV PATH="/app/.venv/bin:$PATH"
USER appuser
# Fixed CMD using the worker `start` subcommand, as LiveKit requires (no wrapper scripts).
CMD ["python", "-m", "backend.livekit_agent", "start"]
