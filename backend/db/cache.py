import asyncio
import os
from datetime import datetime, timezone

from backend.db.postgres import get_supabase
from backend.ownership import written_row


async def cache_set(user_id: str, value: dict, ttl_seconds: int = 300):
    db = get_supabase()
    written_row(db.table("world_state").upsert({
        "user_id": user_id,
        "state": value,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="user_id").execute())


def age_seconds(updated_at: str, now: datetime | None = None) -> float:
    """Age of a cache row in seconds. total_seconds(), NOT .seconds: timedelta.seconds wraps every 24 h, so a row one day and
    100 s old used to look 100 s old (fresh). A timestamp slightly in the future (clock skew) counts as age 0, not as expired."""
    updated = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    return max(0.0, ((now or datetime.now(timezone.utc)) - updated).total_seconds())


def _fetch_row(user_id: str):
    return (get_supabase().table("world_state").select("state, updated_at").eq("user_id", user_id).maybe_single().execute())


async def cache_get_with_age(user_id: str) -> tuple[dict | None, float | None]:
    """(state, age in seconds) or (None, None). The database call runs in a thread so it never blocks the event loop."""
    try:
        res = await asyncio.to_thread(_fetch_row, user_id)
        if not res or not res.data:
            return None, None
        return res.data["state"], age_seconds(res.data["updated_at"])
    except Exception:
        return None, None


async def cache_get(user_id: str, ttl_seconds: int = 300) -> dict | None:
    state, age = await cache_get_with_age(user_id)
    if state is None or age is None or age > ttl_seconds:
        return None
    return state


def stale_ok_seconds() -> float:
    return float(os.getenv("WORLD_STATE_STALE_OK_SECONDS", "3600"))


def wait_ms() -> int:
    return int(os.getenv("WORLD_STATE_WAIT_MS", "300"))


async def cache_get_or_recent(user_id: str, ttl_seconds: int = 300, get=None) -> dict | None:
    """The world state for a prompt without ever sleeping a fixed time.
      1. Fresh (within ttl_seconds): use it.
      2. Otherwise wait a short, bounded time (WORLD_STATE_WAIT_MS, default 300) for the page's /context/update, re-checking every 100 ms.
      3. Otherwise use the most recent state if it is at most WORLD_STATE_STALE_OK_SECONDS old (default 1 h): a slightly old
         location and forecast beats telling the model there is none. Older than that -> None (the prompt says it is unavailable).
    `get` is injectable so the caller's own (patched) cache_get is used in tests."""
    get = get or cache_get
    state = await get(user_id)
    if state:
        return state
    deadline = asyncio.get_running_loop().time() + wait_ms() / 1000
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.1)
        state = await get(user_id)
        if state:
            return state
    recent, age = await cache_get_with_age(user_id)
    if recent is not None and age is not None and age <= stale_ok_seconds():
        return recent
    return None


async def cache_delete(user_id: str):
    db = get_supabase()
    db.table("world_state").delete().eq("user_id", user_id).execute()
