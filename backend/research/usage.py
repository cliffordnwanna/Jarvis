"""Daily search/fetch cap for Deep research, per user, across runs.

No schema change: each finished run stores its usage in the assistant turn's messages.meta ({"deep": {"searches": n, "fetches": m}}), and the
cap sums today's (UTC) such turns. Limits (env, 0 turns Deep off for the day): RESEARCH_DAILY_SEARCHES (default 30 = 10 full runs, about
900 Tavily credits a month, inside the 1,000 free) and RESEARCH_DAILY_FETCHES (default 90).

Honest limits: a run that dies before its answer is saved is not counted (the per-run caps still bound it); two runs started at the same
moment can both pass the check; a database error fails OPEN (logged), because the per-run budget still applies.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def _limit(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, "") or default))
    except ValueError:
        return default


def daily_limits() -> tuple[int, int]:
    return _limit("RESEARCH_DAILY_SEARCHES", 30), _limit("RESEARCH_DAILY_FETCHES", 90)


def used_today(user_id: str, db=None) -> tuple[int, int]:
    """(searches, fetches) recorded since 00:00 UTC. Raises on a database error; the caller decides what that means."""
    if db is None:
        from backend.db.postgres import get_supabase
        db = get_supabase()
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    rows = (db.table("messages").select("meta").eq("user_id", user_id).eq("role", "assistant").gte("created_at", start).limit(1000).execute().data or [])
    searches = fetches = 0
    for row in rows:
        deep = (row.get("meta") or {}).get("deep")
        if isinstance(deep, dict):
            searches += int(deep.get("searches") or 0)
            fetches += int(deep.get("fetches") or 0)
    return searches, fetches


def check(user_id: str, db=None) -> str | None:
    """None when a run may start; otherwise the sentence to show the user."""
    max_s, max_f = daily_limits()
    try:
        s, f = used_today(user_id, db)
    except Exception as exc:
        logger.error("[research] daily cap check failed, allowing (%s)", type(exc).__name__)
        return None
    if s >= max_s or f >= max_f:
        return (f"Deep research is at today's limit ({s} of {max_s} searches, {f} of {max_f} page reads). It resets at midnight UTC. "
                "Normal chat is unaffected.")
    return None
