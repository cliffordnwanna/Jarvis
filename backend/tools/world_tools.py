import re
from typing import Annotated, Literal
import httpx
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from backend.context.location_age import fix_info, location_label
from backend.db.cache import cache_get, cache_get_with_age
from backend.db.postgres import get_supabase
from backend.ownership import require_owned_record, written_row
from datetime import datetime, timezone


@tool
async def set_named_location(
    user_id: Annotated[str, InjectedState("user_id")],
    location_type: str,
    address: str = None,
    lat: float = None,
    lng: float = None,
) -> dict:
    """
    Save a named location (home, work, gym, etc.) for the user.

    CALL THIS when user says:
    - "Set this as my home" / "Save my location as home"
    - "My work address is X" / "Save X as my office"
    - "Remember this place as X"
    - "Set home to [address]"

    If address is given but no coordinates, geocodes it automatically.
    If neither address nor coordinates are given, uses current GPS location.

    Args:
        user_id: The user's ID
        location_type: home, work, gym, or any custom label
        address: Human-readable address (geocoded if no lat/lng provided)
        lat: Latitude (optional if address given)
        lng: Longitude (optional if address given)
    """
    from backend.main import bust_profile_cache
    db = get_supabase()

    resolved_lat = lat
    resolved_lng = lng
    resolved_address = address

    # Geocode address if coordinates not provided
    if address and (not resolved_lat or not resolved_lng):
        try:
            async with httpx.AsyncClient() as client:
                r = await client.get(
                    "https://nominatim.openstreetmap.org/search",
                    params={"q": address + ", Lagos, Nigeria", "format": "json", "limit": 1},
                    headers={"User-Agent": "JARVIS/1.0"},
                    timeout=8.0,
                )
                results = r.json()
                if results:
                    resolved_lat = float(results[0]["lat"])
                    resolved_lng = float(results[0]["lon"])
                    resolved_address = results[0].get("display_name", address)
                else:
                    return {"error": f"Could not find '{address}' on the map"}
        except Exception as e:
            return {"error": f"Geocoding failed: {e}"}

    # Fall back to current GPS from cache
    if not resolved_lat or not resolved_lng:
        ws = await cache_get(user_id)
        if ws:
            loc = ws.get("location", {})
            resolved_lat = loc.get("lat") or ws.get("_meta", {}).get("lat")
            resolved_lng = loc.get("lng") or ws.get("_meta", {}).get("lng")
            district = loc.get("district", "")
            city = loc.get("city", "")
            resolved_address = f"{district}, {city}" if district and district != city else city

    if not resolved_lat or not resolved_lng:
        return {"error": "Could not determine location coordinates"}

    lt = location_type.lower()
    if lt in ("home", "house"):
        written_row(db.table("users").update({
            "home_lat": resolved_lat,
            "home_lng": resolved_lng,
            "home_address": resolved_address,
        }).eq("id", user_id).execute())
    elif lt in ("work", "office", "job"):
        written_row(db.table("users").update({
            "work_lat": resolved_lat,
            "work_lng": resolved_lng,
            "work_address": resolved_address,
        }).eq("id", user_id).execute())
    else:
        try:
            existing = db.table("users").select("named_locations")\
                .eq("id", user_id).maybe_single().execute()
            named = ((existing.data if existing else None) or {}).get("named_locations") or {}
            named[lt] = {"lat": resolved_lat, "lng": resolved_lng, "address": resolved_address}
            written_row(db.table("users").update({"named_locations": named}).eq("id", user_id).execute())
        except Exception as e:
            return {"error": f"Could not save custom location: {e}"}

    bust_profile_cache(user_id)

    return {
        "status": "saved",
        "location_type": location_type,
        "address": resolved_address,
        "lat": resolved_lat,
        "lng": resolved_lng,
    }


TIMER_UNIT_SECONDS = {"seconds": 1, "minutes": 60, "hours": 3600}
TIMER_MAX_SECONDS = 24 * 3600


def timer_seconds(amount: float, unit: str) -> int:
    """The only place a timer's length is converted to seconds. Raises ValueError for an unknown unit, a non-positive amount or more than 24 hours."""
    factor = TIMER_UNIT_SECONDS.get(str(unit).strip().lower())
    if factor is None:
        raise ValueError(f"unit must be seconds, minutes or hours, not {unit!r}")
    seconds = int(round(float(amount) * factor))
    if seconds < 1:
        raise ValueError("a timer must be at least one second")
    if seconds > TIMER_MAX_SECONDS:
        raise ValueError("a timer can be at most 24 hours; use a reminder for longer")
    return seconds


def timer_words(seconds: int) -> str:
    """Spoken form of a length that is already in seconds: 600 -> '10 minutes', 90 -> '1 minute 30 seconds', 5400 -> '1 hour 30 minutes'."""
    parts = []
    for name, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        n, seconds = divmod(seconds, size)
        if n:
            parts.append(f"{n} {name}{'' if n == 1 else 's'}")
    return " ".join(parts[:2])


@tool
def create_timer(label: str, amount: float, unit: Literal["seconds", "minutes", "hours"] = "minutes") -> str:
    """
    Create a countdown timer that appears in the user's chat interface.

    CALL THIS when user says:
    - "set a timer for X seconds/minutes/hours"
    - "timer for my pasta / tea / workout"
    - "count down X minutes"
    - Any request for a countdown timer

    Args:
        label: Short description e.g. "pasta", "tea break". No underscores.
        amount: The number the user said, in the unit they said it. Do NOT convert units yourself.
        unit: seconds, minutes or hours, as the user said it.
              "ten minutes"        -> amount 10, unit minutes
              "90 seconds"         -> amount 90, unit seconds
              "an hour and a half" -> amount 1.5, unit hours
              "half an hour"       -> amount 0.5, unit hours

    Returns the confirmation to say, then a sentinel line the frontend uses to render an inline countdown.
    """
    try:
        seconds = timer_seconds(amount, unit)
    except ValueError as exc:
        return f"No timer was set: {exc}."
    clean = re.sub(r"[_\n\r]+", " ", str(label)).strip()[:60] or "timer"
    return f"Timer set for {timer_words(seconds)}.\n__TIMER__:{seconds}:{clean}"


@tool
async def get_world_state(user_id: Annotated[str, InjectedState("user_id")]) -> dict:
    """
    Get the user's current real-world context including location, weather, and time.

    CALL THIS when the user asks about:
    - Current weather or temperature
    - What time or day it is
    - Their current location
    - Whether to bring an umbrella
    - Any location-aware recommendation

    Returns location (city, district, country), weather (temp, condition,
    rain probability), and time (hour, day, timezone), plus `location_fix`: how old the
    GPS fix is and where it came from. If `location_fix.stale` is true, say how old the
    fix is; never present it as the user's current position.
    """
    state, age = await cache_get_with_age(user_id)
    if not state:
        return {"error": "No world state available. User needs to grant location permission and POST to /context/update."}
    info = fix_info(state)
    if info.get("imprecise") and isinstance(state.get("location"), dict):
        # A fix accurate only to kilometres must not hand the model a neighbourhood to repeat as fact.
        state = {**state, "location": {k: v for k, v in state["location"].items() if k not in ("district", "area", "neighbourhood", "neighborhood", "road", "street")}}
    # `age` is how long ago the browser last SENT its position; the fix itself may be older (a replayed browser cache).
    return {**state, "location_fix": {**info, "label": location_label(info), "last_sync_s_ago": None if age is None else round(age)}}


@tool
async def send_nudge(
    user_id: Annotated[str, InjectedState("user_id")],
    nudge_type: str,
    message: str,
    priority: str = "medium",
    person_id: str = None,
) -> dict:
    """
    Send a proactive nudge/notification that appears in the user's nudge panel.

    CALL THIS when you want to:
    - Alert the user about something important
    - Add a task or reminder to their nudge panel immediately
    - Surface a relationship alert (birthday, overdue contact)
    - Flag a weather warning or goal reminder

    nudge_type options: weather, goal, relationship_birthday,
                        relationship_cooling, relationship_followup, general
    priority options: low, medium, high
    """
    db = get_supabase()
    data = {
        "user_id": user_id,
        "nudge_type": nudge_type,
        "message": message,
        "priority": priority,
        "delivered_at": datetime.now(timezone.utc).isoformat(),
    }
    if person_id:
        require_owned_record("people", person_id, user_id, db=db)
        data["person_id"] = person_id
    written_row(db.table("nudge_history").insert(data).execute())
    return {"status": "nudge_sent", "message": message}


