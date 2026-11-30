"""Vercel entrypoint (backend project). Vercel looks for a top-level `app` in app.py.
The real application lives in backend/main.py; nothing else belongs here."""
from backend.main import app  # noqa: F401
