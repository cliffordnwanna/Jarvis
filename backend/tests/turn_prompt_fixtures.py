"""Fixed inputs for the text-prompt snapshot test (clock frozen, no network)."""
import datetime as _dt
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

USER = "22222222-2222-2222-2222-222222222222"
THREAD = "11111111-1111-1111-1111-111111111111"

WORLD_STATE = {
    "temporal": {"timezone": "Europe/Paris", "time_of_day": "afternoon"},
    "location": {"district": "Harbour", "city": "Exampleton", "state": "Exampleshire", "country": "Examplia", "lat": 6.45, "lng": 3.39},
    "environment": {"weather": {
        "temp_c": 29, "feels_like_c": 33, "condition": "Clouds", "description": "scattered clouds",
        "forecast_1h_rain_prob": 0.2, "precipitation_mm": 0, "tomorrow_rain_prob": 0.6, "tomorrow_condition": "Rain",
        "uv_index": 7, "humidity_pct": 70, "wind_speed_kmh": 12,
    }},
}
PROFILE = {"display_name": "Test User", "home_lat": 6.5, "home_lng": 3.4, "home_address": "1 Home Road",
           "work_lat": 6.45, "work_lng": 3.39, "work_address": "12 Example Road"}
SUMMARY = "Earlier we discussed the migration plan."


class _FrozenDT(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        base = _dt.datetime(2026, 11, 30, 14, 5, 0, tzinfo=_dt.timezone.utc)
        return base.astimezone(tz) if tz else base


def patched_inputs(stack: ExitStack, main_module, world_state=WORLD_STATE, profile=PROFILE, summary=SUMMARY):
    """Patch everything build_turn_system_prompt touches; returns the capture dict that build_context fills."""
    captured: dict = {}

    async def fake_build_context(**kwargs):
        captured.update(kwargs)

        class R:
            text = "PROMPT"
            total_tokens = 1
        return R()

    stack.enter_context(patch("datetime.datetime", _FrozenDT))
    stack.enter_context(patch.object(main_module, "cache_get", AsyncMock(return_value=world_state)))
    stack.enter_context(patch.object(main_module, "get_user_profile", AsyncMock(return_value=profile)))
    stack.enter_context(patch.object(main_module, "load_active_conversation_summary", lambda *_a: summary))
    stack.enter_context(patch.object(main_module, "build_context", fake_build_context))
    stack.enter_context(patch("backend.ownership.recent_turns", lambda *_a, **_k: []))
    stack.enter_context(patch("backend.db.postgres.get_supabase", lambda: object()))
    return captured
