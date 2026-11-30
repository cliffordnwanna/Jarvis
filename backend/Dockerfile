# LiveKit Cloud voice-worker image. Build context = this folder (backend/): `lk agent create/deploy backend`
# (the CLI detects livekit-agents from THIS folder's requirements.txt).
# LiveKit injects LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET itself: never set them as secrets.
# syntax=docker/dockerfile:1
ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim AS base
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1

FROM base AS build
RUN apt-get update && apt-get install -y --no-install-recommends gcc g++ python3-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN python -m venv .venv
ENV PATH="/app/.venv/bin:$PATH"
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
# Put this folder at /app/backend so `backend.*` imports resolve exactly as in the repo.
COPY . ./backend

FROM base
ARG UID=10001
RUN adduser --disabled-password --gecos "" --home "/app" --shell "/sbin/nologin" --uid "${UID}" appuser
WORKDIR /app
COPY --from=build --chown=appuser:appuser /app /app
ENV PATH="/app/.venv/bin:$PATH"
USER appuser
# Fixed CMD using the worker `start` subcommand, as LiveKit requires (no wrapper scripts).
CMD ["python", "-m", "backend.livekit_agent", "start"]
