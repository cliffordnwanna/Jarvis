"""How old is the location in the world state, and how should the prompt describe it?

The browser sends the time of its GPS fix and where the fix came from (`fix_time_ms`, `fix_source`); the server stores both in
world_state["_meta"]. The prompt then says how old the fix is instead of presenting coordinates as a live fact.
No imports from FastAPI or main.py: the voice worker uses this through turn_prompt.
"""
from __future__ import annotations

import os
import time

SOURCES = ("gps", "cached", "default")
APPROX_M = 500            # a fix less accurate than this is "approximate" (the frontend uses the same number)
_SOURCE_TEXT = {
    "gps": "browser GPS",
    "cached": "browser GPS, replayed from an earlier visit",
    "default": "default place, NOT the user's position",
    "unknown": "source unknown",
}


def stale_seconds() -> float:
    # The app re-sends the fix every 5 minutes while it is open, so 15 minutes means three missed syncs (app closed or in the
    # background), long enough to have changed neighbourhood. LOCATION_STALE_MINUTES overrides it.
    return float(os.getenv("LOCATION_STALE_MINUTES", "15") or 15) * 60


def fix_info(world_state: dict | None, now: float | None = None) -> dict:
    meta = (world_state or {}).get("_meta") or {}
    now = time.time() if now is None else now
    source = meta.get("fix_source") if meta.get("fix_source") in SOURCES else "unknown"
    ms = meta.get("fix_time_ms")
    fixed_at = ms / 1000 if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms > 0 else None
    age = None if fixed_at is None else max(0.0, now - min(fixed_at, now))   # a clock in the future counts as age 0
    raw = meta.get("fix_accuracy_m")
    accuracy = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw >= 0 else None
    imprecise = accuracy is not None and accuracy > APPROX_M
    approximate = source == "default" or imprecise
    return {"source": source, "age_s": age, "approximate": approximate, "accuracy_m": accuracy, "imprecise": imprecise,
            "stale": source == "default" or age is None or age > stale_seconds()}


def accuracy_text(metres: float) -> str:
    return f"±{metres / 1000:.1f} km" if metres >= 1000 else f"±{round(metres)} m"


def ago(seconds: float) -> str:
    if seconds < 90:
        return "just now"
    if seconds < 3600 * 1.5:
        return f"{round(seconds / 60)} min ago"
    if seconds < 3600 * 48:
        return f"{round(seconds / 3600)} h ago"
    return f"{round(seconds / 86400)} days ago"


def location_label(info: dict) -> str:
    """The text inside 'LOCATION (...)'. A stale or unknown-age fix says so and tells the model not to present it as current."""
    when = "fix time unknown" if info["age_s"] is None else f"fix {ago(info['age_s'])}"
    text = f"{_SOURCE_TEXT[info['source']]}, {when}"
    if info.get("accuracy_m") is not None:
        text += f", accuracy {accuracy_text(info['accuracy_m'])}"
    if info.get("imprecise"):
        text += " (APPROXIMATE: the position can be well off; say it is approximate, name at most the city, and never a neighbourhood or landmark)"
    if info["stale"]:
        return f"STALE: {text}; may be out of date, do not state it as current, and say how old the fix is whenever you rely on it"
    return text
