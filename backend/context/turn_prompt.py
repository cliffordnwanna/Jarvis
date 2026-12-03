"""Shared assembly of the per-turn context texts (profile, location, weather, summary) for BOTH text and voice.

No FastAPI / main.py import, so the voice worker can use it. The text path (main.build_turn_system_prompt) and the
voice path call the same `format_turn_texts`, so voice knows the user's name, location, time and weather exactly as
text does. `format_turn_texts` is a verbatim move of the code that used to live in main.py; a snapshot test
(backend/tests/test_turn_prompt_snapshot.py) proves the text output did not change.
"""
from __future__ import annotations

import asyncio
import logging
import datetime as _dt
from zoneinfo import ZoneInfo

from backend.context.location_age import fix_info, location_label

logger = logging.getLogger(__name__)

_PROFILE_COLUMNS = ("display_name, timezone, morning_nudge_time, home_lat, home_lng, home_address, "
                    "work_lat, work_lng, work_address")


def format_turn_texts(user_id: str, world_state: dict | None, profile: dict, summary: str | None,
                      extra_context: str = "") -> tuple[str, str | None]:
    """Returns (profile_text, world_state_text) for build_context. `extra_context` (e.g. recent voice exchange) is
    placed after the summary, as before. Clock comes from datetime.now (patched in tests)."""
    now_utc = _dt.datetime.now(_dt.timezone.utc)
    user_tz_str = "UTC"
    if world_state:
        user_tz_str = world_state.get("temporal", {}).get("timezone", "UTC") or "UTC"
    try:
        user_tz = ZoneInfo(user_tz_str)
        now_local = _dt.datetime.now(user_tz)
    except Exception:
        now_local = now_utc

    today_str = now_local.strftime("%A, %B %d, %Y")
    time_str = now_local.strftime("%H:%M")
    tomorrow_str = (now_local + _dt.timedelta(days=1)).strftime("%Y-%m-%d")
    day_after_str = (now_local + _dt.timedelta(days=2)).strftime("%Y-%m-%d")

    if world_state:
        temporal = world_state.get("temporal", {})
        location = world_state.get("location", {})
        weather = world_state.get("environment", {}).get("weather", {})

        time_of_day = temporal.get("time_of_day", "")
        district = location.get("district", "")
        city = location.get("city", "")
        state = location.get("state", "")
        country = location.get("country", "")
        _loc_parts = []
        if fix_info(world_state).get("imprecise"):
            district = ""                       # an inaccurate fix must not name a neighbourhood
        if district and district.lower() != city.lower():
            _loc_parts.append(district)
        if city:
            _loc_parts.append(city)
        if state and state.lower() != city.lower():
            _loc_parts.append(state)
        if country:
            _loc_parts.append(country)
        location_str = ", ".join(_loc_parts)

        temp_c = weather.get("temp_c")
        feels_like = weather.get("feels_like_c")
        condition = weather.get("condition", "")
        description = weather.get("description", "") or condition
        rain_1h = weather.get("forecast_1h_rain_prob", 0) or 0
        precip_mm = weather.get("precipitation_mm", 0) or 0
        # "Raining now" needs the CURRENT condition to say rain as well as precipitation (precipitation alone lingers after rain stops and is
        # model output). Older cached states have no raining_now: fall back to the same two-part test.
        is_raining = weather["raining_now"] if "raining_now" in weather else (
            precip_mm > 0.1 and any(w in (condition or "").lower() for w in ("rain", "drizzle", "shower", "thunder")))
        tomorrow_rain = weather.get("tomorrow_rain_prob", 0) or 0
        tomorrow_cond = weather.get("tomorrow_condition", "")

        if is_raining:
            rain_status = f"Raining now ({precip_mm}mm). {int(rain_1h * 100)}% chance next hour."
        elif rain_1h > 0.5:
            rain_status = f"No rain now but {int(rain_1h * 100)}% chance in the next hour."
        else:
            rain_status = f"No rain. {int(rain_1h * 100)}% chance next hour."
        fetched = weather.get("fetched_at")
        if fetched:
            try:
                age_min = int((_dt.datetime.now(_dt.timezone.utc) - _dt.datetime.fromisoformat(str(fetched).replace("Z", "+00:00"))).total_seconds() // 60)
                if age_min > 30:
                    rain_status = f"(weather fetched {age_min} min ago, may be out of date: do not state it as current) " + rain_status
            except (TypeError, ValueError):
                pass

        lat = location.get("lat") or world_state.get("_meta", {}).get("lat")
        lng = location.get("lng") or world_state.get("_meta", {}).get("lng")

        world_context = (
            f"DATE: {today_str} | TIME: {time_str} ({user_tz_str}) | {time_of_day}\n"
            f"Today ISO: {now_local.strftime('%Y-%m-%d')} | Tomorrow: {tomorrow_str} | Day after: {day_after_str}\n"
            f"For dates beyond tomorrow, calculate from today's ISO date and day-of-week.\n"
            f"LOCATION ({location_label(fix_info(world_state))}): {location_str}{(' | GPS: ' + str(lat) + ', ' + str(lng)) if lat and lng else ''}\n"
            f"WEATHER: {temp_c}°C (feels {feels_like}°C), {description}. {rain_status} Tomorrow: {tomorrow_cond} {int(tomorrow_rain * 100)}% rain.\n"
        )
    else:
        world_context = (
            f"DATE: {today_str} | TIME: {time_str}\n"
            f"Today ISO: {now_local.strftime('%Y-%m-%d')} | Tomorrow: {tomorrow_str} | Day after: {day_after_str}\n"
            "Location/weather not available — user needs to grant location permission.\n"
        )

    conversation_context = ""
    if summary:
        conversation_context = "CONVERSATION SUMMARY (this conversation only):\n" + summary + "\n\n"
    conversation_context += extra_context

    user_name = profile.get("display_name") or ""
    name_line = f"USER'S NAME: {user_name} — address them by this name.\n" if user_name else ""
    home_lat, home_lng = profile.get("home_lat"), profile.get("home_lng")
    home_addr = profile.get("home_address") or "Home"
    work_lat, work_lng = profile.get("work_lat"), profile.get("work_lng")
    work_addr = profile.get("work_address") or "Work"
    home_line = (
        f"Home: {home_addr} (coordinates: {home_lat}, {home_lng})\n"
        f"→ For directions home: get_route_and_traffic(user_id, dest_lat={home_lat}, dest_lng={home_lng}, destination_label='Home')\n"
        if home_lat and home_lng else ""
    )
    work_line = (
        f"Work: {work_addr} (coordinates: {work_lat}, {work_lng})\n"
        f"→ For directions to work: get_route_and_traffic(user_id, dest_lat={work_lat}, dest_lng={work_lng}, destination_label='Work')\n"
        if work_lat and work_lng else ""
    )
    profile_text = (f"USER ID (use this exact UUID for ALL tool calls that need user_id): {user_id}\n"
                    + name_line + home_line + work_line) or None
    world_state_text = (conversation_context + world_context) or None
    return profile_text, world_state_text


async def fetch_profile(user_id: str) -> dict:
    """Profile row for the worker (no main.py import, no process cache: a voice session fetches once)."""
    from backend.db.postgres import get_supabase

    def _q() -> dict:
        res = (get_supabase().table("users").select(_PROFILE_COLUMNS).eq("id", user_id).maybe_single().execute())
        return res.data or {}

    try:
        return await asyncio.to_thread(_q)
    except Exception as exc:
        logger.error("voice profile unavailable (%s)", type(exc).__name__)
        return {}


async def fetch_world_state(user_id: str) -> dict | None:
    from backend.db.cache import cache_get
    try:
        return await cache_get(user_id)
    except Exception as exc:
        logger.error("voice world state unavailable (%s)", type(exc).__name__)
        return None
