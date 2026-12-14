"""The morning briefing as it goes out on Telegram (docs/PROACTIVE_PLAN.md, Stage 1): one line of counts and times, then the app link.

  ⛅ 31°C, rain likely (70%) · 2 meetings, first at 9:00 · 2 important emails · 1 reminder due · Focus: Ship Telegram linking
  https://<app>

Bot messages are not end-to-end encrypted, so the line never carries names, email subjects, event titles, reminder text or amounts: only
numbers, times, a fixed weather word, and the owner's own top goal title (dropped if it mentions money). Built at send time from the
world-state cache, Google Calendar and Gmail (when connected), reminders and goals; every source is best effort with a short timeout and
is simply left out when it is missing, slow or failing. The full briefing stays in the app.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, time, timedelta, timezone

from backend import notify

logger = logging.getLogger(__name__)

SOURCE_TIMEOUT = 6.0
WEATHER_MAX_AGE = timedelta(hours=6)
GOAL_CHARS = 60
CAL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
IMPORTANT_QUERY = "is:important is:unread newer_than:1d"
ICONS = {"clear": "☀️", "partly_cloudy": "⛅", "foggy": "🌫️", "drizzle": "🌦️", "rain": "🌧️", "rain_showers": "🌧️",
         "thunderstorm": "⛈️", "snow": "❄️"}
URGENCY_RANK = {"high": 0, "medium": 1, "low": 2}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _clock(dt: datetime) -> str:
    return f"{dt.hour}:{dt.minute:02d}"


def _parse(ts) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _weather(db, user_id, now) -> str | None:
    rows = db.table("world_state").select("state").eq("user_id", user_id).limit(1).execute().data or []
    w = ((rows[0].get("state") or {}).get("environment") or {}).get("weather") or {} if rows else {}
    fetched = _parse(w.get("fetched_at"))
    if not w or w.get("temp_c") is None or (fetched and now - fetched > WEATHER_MAX_AGE):
        return None
    part = f"{ICONS.get(w.get('condition'), '🌤️')} {round(float(w['temp_c']))}°C"
    rain = max(float(w.get("forecast_3h_rain_prob") or 0), float(w.get("forecast_1h_rain_prob") or 0))
    if w.get("raining_now"):
        part += ", raining now"
    elif rain >= 0.5:
        part += f", rain likely ({round(rain * 100)}%)"
    return part


async def _meetings(user_id, start: datetime, end: datetime, tz) -> str | None:
    from backend.connections import google
    r = await google.call(user_id, "google_calendar", "GET", CAL, params={
        "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true", "orderBy": "startTime", "maxResults": 50})
    if r.status_code != 200:
        return None
    starts = sorted(dt for e in r.json().get("items", []) if e.get("status") != "cancelled"
                    for dt in [_parse((e.get("start") or {}).get("dateTime"))] if dt)          # timed events only: all-day ones are not meetings
    if not starts:
        return "no meetings"
    return f"{_plural(len(starts), 'meeting')}, first at {_clock(starts[0].astimezone(tz))}"


async def _important_emails(user_id) -> str | None:
    from backend.connections import google
    r = await google.call(user_id, "google_gmail", "GET", GMAIL, params={"q": IMPORTANT_QUERY, "maxResults": 50})
    if r.status_code != 200:
        return None
    body = r.json()
    n = len(body.get("messages") or [])
    return _plural(n, "important email") if n else None


def _reminders_due(db, user_id, now, end) -> str | None:
    rows = db.table("relationship_events").select("id, event_type, scheduled_at").eq("user_id", user_id).eq("nudge_sent", False) \
        .is_("completed_at", "null").gte("scheduled_at", now.isoformat()).lt("scheduled_at", end.isoformat()).execute().data or []
    n = sum(1 for r in rows if r.get("event_type") in ("reminder", "task"))
    return f"{_plural(n, 'reminder')} due" if n else None


def _focus(db, user_id) -> str | None:
    from backend.delivery import _MONEY
    rows = db.table("goals").select("title, urgency, last_touched_at").eq("user_id", user_id).eq("status", "active").execute().data or []
    if not rows:
        return None
    top = sorted(rows, key=lambda g: (URGENCY_RANK.get(g.get("urgency"), 3), str(g.get("last_touched_at") or "")))[0]
    title = re.sub(r"\s+", " ", str(top.get("title") or "")).strip()
    if not title or _MONEY.search(title) or re.search(r"\d{3,}", title):
        return None
    return f"Focus: {title[:GOAL_CHARS].rstrip()}"


async def _safely(label, make):
    try:
        result = make()
        if asyncio.iscoroutine(result):
            result = await asyncio.wait_for(result, SOURCE_TIMEOUT)
        return result
    except Exception as exc:
        logger.info("[briefing_summary] %s left out (%s)", label, type(exc).__name__)
        return None


async def summary_text(db, user_id: str, now: datetime | None = None) -> str:
    from backend.delivery import app_url
    now = now or datetime.now(timezone.utc)
    tz = notify.zone(await _safely("timezone", lambda: notify._user_tz(db, user_id)))
    local = now.astimezone(tz)
    day_start = datetime.combine(local.date(), time(0, 0), tzinfo=tz)
    day_end = day_start + timedelta(days=1)
    weather, meetings, emails, reminders, focus = await asyncio.gather(
        _safely("weather", lambda: _weather(db, user_id, now)),
        _safely("calendar", lambda: _meetings(user_id, day_start, day_end, tz)),
        _safely("gmail", lambda: _important_emails(user_id)),
        _safely("reminders", lambda: _reminders_due(db, user_id, now, day_end.astimezone(timezone.utc))),
        _safely("goal", lambda: _focus(db, user_id)),
    )
    parts = [p for p in (weather, meetings if meetings != "no meetings" else None, emails, reminders, focus) if p]
    if not parts:
        return f"Your morning briefing is ready: {app_url()}"
    return " · ".join(parts) + "\n" + app_url()
