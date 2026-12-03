"""Daily voice-minute cap, per user, with no schema change.

The worker stamps every voice turn it saves with {"voice": {"session": <id>, "s": <seconds since the session started>}} in messages.meta. Today's (UTC)
minutes are the sum over sessions of the largest "s" seen. VOICE_DAILY_MINUTES (default 30; the LiveKit Build plan is 1,000 agent minutes a month, about 33 a day;
0 turns voice off for the day) is checked when a voice token is requested.

Honest limits: a session with no saved turn is not counted (at most the 60 s idle limit each); time after the last turn is not counted; a database error fails
open (logged), because the 60 s idle disconnect still bounds an idle session.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def daily_limit_minutes() -> int:
    try:
        return max(0, int(os.getenv("VOICE_DAILY_MINUTES", "") or 30))
    except ValueError:
        return 30


def seconds_used_today(user_id: str, db=None) -> float:
    if db is None:
        from backend.db.postgres import get_supabase
        db = get_supabase()
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    rows = (db.table("messages").select("meta").eq("user_id", user_id).gte("created_at", start).limit(2000).execute().data or [])
    longest: dict[str, float] = {}
    for row in rows:
        voice = (row.get("meta") or {}).get("voice")
        if isinstance(voice, dict) and voice.get("session"):
            longest[str(voice["session"])] = max(longest.get(str(voice["session"]), 0.0), float(voice.get("s") or 0))
    return sum(longest.values())


def check(user_id: str, db=None) -> str | None:
    """None when a new voice session may start; otherwise the sentence to show."""
    limit = daily_limit_minutes()
    try:
        used = seconds_used_today(user_id, db)
    except Exception as exc:
        logger.error("[voice] daily cap check failed, allowing (%s)", type(exc).__name__)
        return None
    if used >= limit * 60:
        return f"Live voice is at today's limit ({int(used // 60)} of {limit} minutes). It resets at midnight UTC. Text chat is unaffected."
    return None
