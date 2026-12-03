import os
import pytz
import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from typing import Literal, Optional
from datetime import datetime
import time

from backend.auth import get_current_user
from backend.db.cache import cache_set, cache_get
from backend.db.postgres import get_supabase
from backend.ownership import attach_owned_people
from backend.nudge_engine import evaluate_nudges
from backend.world_state import build_world_state

router = APIRouter()


class SensorPayload(BaseModel):
    lat: Optional[float] = None
    lng: Optional[float] = None
    timezone: Optional[str] = "Africa/Lagos"
    device: Optional[dict] = {}
    behavioral: Optional[dict] = {}
    # When the browser took the GPS fix (epoch ms) and where it came from; lets the prompt say how old the location is.
    fix_time_ms: Optional[int] = None
    fix_source: Optional[Literal["gps", "cached", "default"]] = None
    # The browser's own accuracy radius for the fix (Geolocation `coords.accuracy`, metres). Desktop Wi-Fi/IP positioning is often kilometres off.
    fix_accuracy_m: Optional[float] = Field(default=None, ge=0, le=10_000_000)


@router.post("/update")
async def update_context(
    payload: SensorPayload,
    user_id: str = Depends(get_current_user),
):
    """Receive sensor data, build world state, evaluate nudges, cache result."""
    lat = payload.lat
    lng = payload.lng

    fix_time_ms, fix_source, fix_accuracy_m = payload.fix_time_ms, payload.fix_source, payload.fix_accuracy_m
    # IP geolocation fallback when GPS not provided
    if not lat or not lng:
        # Not the user's position (the lookup below sees the SERVER's address), so it is stamped "default" and the prompt says so.
        fix_time_ms, fix_source, fix_accuracy_m = int(time.time() * 1000), "default", None
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get("http://ip-api.com/json")
                data = resp.json()
                lat = data.get("lat", 6.5244)
                lng = data.get("lon", 3.3792)
        except Exception:
            lat, lng = 6.5244, 3.3792  # Lagos default

    behavioral = payload.behavioral or {}
    behavioral["timezone"] = payload.timezone or os.getenv("DEFAULT_TIMEZONE", "Africa/Lagos")

    # Fetch active goals from DB
    db = get_supabase()
    goals_res = db.table("goals").select("*").eq("user_id", user_id).eq("status", "active").execute()
    db_goals = goals_res.data or []

    # Fetch upcoming relationship events
    try:
        tz = pytz.timezone(payload.timezone or "Africa/Lagos")
        now_local = datetime.now(tz).isoformat()
        events_res = db.table("relationship_events") \
            .select("*") \
            .eq("user_id", user_id) \
            .is_("completed_at", "null") \
            .gte("scheduled_at", now_local) \
            .order("scheduled_at") \
            .limit(10) \
            .execute()
        upcoming_events = attach_owned_people(events_res.data or [], user_id, db=db)
    except Exception as exc:
        print(f"[context] upcoming events unavailable ({type(exc).__name__})")
        upcoming_events = []

    world_state = await build_world_state(
        lat=lat,
        lng=lng,
        device_payload=payload.device or {},
        location_history=[],
        behavioral=behavioral,
        db_goals=db_goals,
    )

    world_state.setdefault("_meta", {}).update({"fix_time_ms": fix_time_ms, "fix_source": fix_source, "fix_accuracy_m": fix_accuracy_m})
    world_state["user_id"] = user_id
    world_state["upcoming_relationship_events"] = upcoming_events

    await cache_set(user_id, world_state)

    nudges = await evaluate_nudges(world_state, user_id)

    return {
        "status": "ok",
        "nudges_generated": len(nudges),
        "location": world_state.get("location", {}),
        "weather": world_state.get("environment", {}).get("weather", {}),
    }


@router.get("/latest")
async def get_latest(user_id: str = Depends(get_current_user)):
    state = await cache_get(user_id)
    if not state:
        return {"status": "empty", "message": "No world state yet. POST to /context/update first."}
    return state
