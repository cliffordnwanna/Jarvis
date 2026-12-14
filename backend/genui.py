"""Cards in chat (UI pass E): after a tool runs, /agent may send the app a small structured card next to the text, e.g. the day's calendar.

Off unless JARVIS_GENUI=1 (and the app's NEXT_PUBLIC_GENUI=1). Contract, one SSE event per card:
    data: {"ui": {"type": "calendar_day" | "email_list" | "weather", "version": 1, "props": {...}}}
Rules:
  * Built from the tool's ARTIFACT (a side channel the model never sees: tools/google_tools.py) or, for get_world_state, from its own
    structured result. The model's input is unchanged, so its answers are unchanged.
  * Only the fields the card shows, every string clipped, lists capped. Never email snippets or bodies, never event descriptions or
    attendees, never ids or links.
  * Third-party text (titles, senders, subjects) is plain text: the app renders it as text, never as HTML or markdown.
  * Text channels only. Telegram and voice ignore these events.
"""
from __future__ import annotations

import json
import os
from typing import Any

VERSION = 1
MAX_TEXT = 120
MAX_EVENTS = 25
MAX_EMAILS = 5


def enabled() -> bool:
    return os.getenv("JARVIS_GENUI", "").strip().lower() in ("1", "true", "on", "yes")


def _text(value: Any, limit: int = MAX_TEXT) -> str:
    s = " ".join(str(value or "").split())
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _calendar(artifact: dict) -> dict | None:
    events = artifact.get("events")
    if not isinstance(events, list):
        return None
    out = []
    for e in events[:MAX_EVENTS]:
        if not isinstance(e, dict):
            continue
        out.append({"title": _text(e.get("title")) or "(no title)", "start": _text(e.get("start"), 40) or None, "end": _text(e.get("end"), 40) or None,
                    "all_day": bool(e.get("all_day")), "location": _text(e.get("location")) or None})
    return {"type": "calendar_day", "version": VERSION, "props": {"range": _text(artifact.get("range"), 20), "day": _text(artifact.get("day"), 10), "events": out}}


def _email(artifact: dict) -> dict | None:
    messages = artifact.get("messages")
    if not isinstance(messages, list) or not messages:
        return None
    out = []
    for m in messages[:MAX_EMAILS]:
        if not isinstance(m, dict):
            continue
        ms = m.get("internal_ms")
        out.append({"from": _text(m.get("from")), "subject": _text(m.get("subject")) or "(no subject)", "date": _text(m.get("date"), 60),
                    "ms": int(ms) if str(ms or "").isdigit() else None})
    return {"type": "email_list", "version": VERSION, "props": {"messages": out}}


def _weather(content: Any) -> dict | None:
    try:
        state = content if isinstance(content, dict) else json.loads(content)
    except (TypeError, ValueError):
        return None
    if not isinstance(state, dict) or state.get("error"):
        return None
    w = (state.get("environment") or {}).get("weather") or {}
    temp = w.get("temp_c")
    if not isinstance(temp, (int, float)):
        return None
    rain = next((w.get(k) for k in ("rain_probability_2h", "forecast_1h_rain_prob", "forecast_3h_rain_prob") if isinstance(w.get(k), (int, float))), None)
    loc = state.get("location") or {}
    return {"type": "weather", "version": VERSION, "props": {"place": _text(loc.get("area") or loc.get("city"), 60), "temp_c": round(float(temp), 1),
                                                           "condition": _text(w.get("condition"), 40), "rain_chance": max(0.0, min(1.0, float(rain))) if rain is not None else None,
                                                           "raining_now": bool(w.get("raining_now"))}}


def card_for(tool_name: str, message: Any) -> dict | None:
    """The card for one finished tool call (a LangChain ToolMessage), or None. Never raises."""
    try:
        artifact = getattr(message, "artifact", None)
        if tool_name == "calendar_list" and isinstance(artifact, dict):
            return _calendar(artifact)
        if tool_name == "gmail_search" and isinstance(artifact, dict):
            return _email(artifact)
        if tool_name == "get_world_state":
            return _weather(getattr(message, "content", None))
    except Exception:
        return None
    return None
