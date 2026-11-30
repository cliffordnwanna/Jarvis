"""Vercel entrypoint (backend project). Vercel looks for a top-level `app` in app.py.
The real application lives in backend/main.py; nothing else belongs here."""
import os

# Vercel's filesystem is read-only except /tmp. Mem0 creates ~/.mem0 (config + telemetry store) at
# import time, which crashes the function on a read-only home. Must be set BEFORE anything imports mem0.
os.environ.setdefault("MEM0_DIR", "/tmp/.mem0")
os.environ.setdefault("MEM0_TELEMETRY", "False")

from backend.main import app  # noqa: E402,F401
