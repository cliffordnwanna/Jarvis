"""Deterministic clock tools: the model decides WHAT time it needs; code does the arithmetic and the timezone.

Why this exists: a model asked to "work out when to leave to be there by 8:30 with a 10-minute buffer" did the sum in its head, dropped the
buffer, and wrote a naive timestamp ("2026-12-03T07:38:00", no offset) into a reminder; the database read it as UTC, an hour away from the
user's Lagos clock. Clock arithmetic and timezone handling are not things a language model should do in free text, so every tool that
takes or returns a moment in time now goes through the helpers in this file:

  * time_math(...)           the only place the model gets a computed time from.
  * parse_when(...)          turns whatever the model passes to a tool into an aware UTC moment (naive = the user's own timezone).
  * describe(...)            the one human-readable form ("Thu 3 Dec 2026, 07:28 (Africa/Lagos, UTC+01:00)") every tool reports back.

The pure functions take `now` and the timezone as arguments, so they are tested without a clock, a network or a database.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Optional
from zoneinfo import ZoneInfo

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

logger = logging.getLogger(__name__)

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MAX_AHEAD_DAYS = 400


class TimeError(ValueError):
    """A message the model can read and act on (it is returned to it as the tool result)."""


def get_zone(name: Optional[str]) -> tuple[ZoneInfo, bool]:
    """(zone, assumed). `assumed` is True when the name was missing or unknown and UTC was used instead."""
    if name:
        try:
            return ZoneInfo(name), False
        except Exception:
            logger.warning("unknown timezone name in profile; falling back to UTC")
    return ZoneInfo("UTC"), True


def utc_offset_label(dt: datetime) -> str:
    off = dt.utcoffset() or timedelta(0)
    minutes = int(off.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return f"UTC{sign}{minutes // 60:02d}:{minutes % 60:02d}"


def describe(dt: datetime, zone_name: str) -> str:
    """'Thu 3 Dec 2026, 07:28 (Africa/Lagos, UTC+01:00)': the day, the clock time, and the zone, so a person can check it."""
    return f"{dt.strftime('%a')} {dt.day} {dt.strftime('%b %Y, %H:%M')} ({zone_name}, {utc_offset_label(dt)})"


def parse_clock(text: str) -> time:
    """'08:30', '8:30', '8:30am', '8 pm', '20:15', 'noon', 'midnight'."""
    t = (text or "").strip().lower().replace(".", ":")
    if t == "noon":
        return time(12, 0)
    if t == "midnight":
        return time(0, 0)
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", t)
    if not m:
        raise TimeError(f"I could not read the time '{text}'. Use HH:MM (24-hour) such as 08:30 or 20:15.")
    hour, minute, suffix = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if suffix:
        if not 1 <= hour <= 12:
            raise TimeError(f"'{text}' is not a valid 12-hour time.")
        hour = hour % 12 + (12 if suffix == "pm" else 0)
    if hour > 23 or minute > 59:
        raise TimeError(f"'{text}' is not a valid time of day.")
    return time(hour, minute)


def parse_day(text: str, today: date) -> date:
    """'today', 'tomorrow', 'day after tomorrow', 'monday' (the next one), or YYYY-MM-DD."""
    t = (text or "").strip().lower()
    if t in ("", "today"):
        return today
    if t == "tomorrow":
        return today + timedelta(days=1)
    if t in ("day after tomorrow", "the day after tomorrow", "day_after_tomorrow"):
        return today + timedelta(days=2)
    t = t.removeprefix("next ").strip()
    if t in _WEEKDAYS:
        ahead = (_WEEKDAYS.index(t) - today.weekday()) % 7 or 7        # the coming one; never today
        return today + timedelta(days=ahead)
    try:
        return date.fromisoformat(t)
    except ValueError:
        raise TimeError(f"I could not read the date '{text}'. Use today, tomorrow, a weekday name, or YYYY-MM-DD.") from None


def local_moment(day: date, clock: time, zone: ZoneInfo) -> datetime:
    """The wall-clock moment in `zone`. In the hour a DST change skips, the later valid time is used (fold=0 is normal)."""
    return datetime.combine(day, clock, tzinfo=zone)


def time_math_result(day_text: str, time_text: str, offsets_minutes: list[float], zone_name: Optional[str], now_utc: datetime) -> dict:
    """base = that day and clock time in the user's zone (or `now` when time_text is 'now'); result = base + the sum of the offsets."""
    zone, assumed = get_zone(zone_name)
    now_local = now_utc.astimezone(zone)
    offsets = [float(x) for x in (offsets_minutes or [])]
    if any(abs(x) > 60 * 24 * 366 for x in offsets):
        raise TimeError("An offset of more than a year is not plausible; check the number of minutes.")
    total = sum(offsets)
    if (time_text or "").strip().lower() == "now":
        base = now_local
    else:
        base = local_moment(parse_day(day_text, now_local.date()), parse_clock(time_text), zone)
    # Add in absolute time (UTC), then express in the zone: correct across a DST change.
    result = (base.astimezone(timezone.utc) + timedelta(minutes=total)).astimezone(zone)
    name = zone.key if hasattr(zone, "key") else str(zone)
    out = {
        "timezone": name,
        "base": describe(base, name),
        "offsets_minutes": offsets,
        "total_offset_minutes": total,
        "result": describe(result, name),
        "result_local_iso": result.isoformat(),
        "result_utc_iso": result.astimezone(timezone.utc).isoformat(),
        "is_in_the_past": result < now_local,
        "now": describe(now_local, name),
    }
    if assumed:
        out["timezone_note"] = "No timezone is saved for this user, so UTC was used. Say so, and ask the user to confirm their timezone."
    return out


def parse_when(value: str, zone_name: Optional[str], now_utc: datetime, allow_past: bool = False) -> tuple[datetime, str, bool]:
    """What a tool accepts as 'a moment'. Returns (utc_moment, zone_name_used, tz_assumed).
    An ISO string WITH an offset or Z is taken exactly as given; one WITHOUT is the user's own wall-clock time in their timezone
    (never UTC by accident). Past moments are refused with a message the model can act on."""
    raw = (value or "").strip()
    if not raw:
        raise TimeError("No time was given.")
    zone, assumed = get_zone(zone_name)
    name = zone.key if hasattr(zone, "key") else str(zone)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00") if raw.endswith("Z") else raw)
    except ValueError:
        raise TimeError(f"I could not read '{value}' as a date and time. Use the result_local_iso from time_math, e.g. 2026-12-03T07:28:00+01:00.") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    moment = parsed.astimezone(timezone.utc)
    if not allow_past and moment < now_utc - timedelta(seconds=60):
        raise TimeError(f"That time ({describe(moment.astimezone(zone), name)}) has already passed; it is now {describe(now_utc.astimezone(zone), name)}.")
    if moment > now_utc + timedelta(days=MAX_AHEAD_DAYS):
        raise TimeError("That is more than a year away. Check the date.")
    return moment, name, assumed


# ---- write guard: a time that is WRITTEN must have been COMPUTED ---------------------------------------------------------

CLOCK_SOURCES = {"time_math": ("result_local_iso",), "plan_departure": ("leave_by_local_iso", "departure_local_iso")}


def turn_clock_results(messages: list) -> list[datetime]:
    """UTC instants produced by time_math / plan_departure since the user's latest message (this turn only)."""
    import json
    found: list[datetime] = []
    for m in reversed(messages or []):
        kind = m.__class__.__name__
        if kind == "HumanMessage":
            break
        if kind != "ToolMessage" or getattr(m, "name", None) not in CLOCK_SOURCES:
            continue
        try:
            body = json.loads(m.content) if isinstance(m.content, str) else dict(m.content)
        except Exception:
            continue
        for key in CLOCK_SOURCES[m.name]:
            raw = body.get(key) if isinstance(body, dict) else None
            if raw:
                try:
                    found.append(datetime.fromisoformat(raw).astimezone(timezone.utc))
                except ValueError:
                    pass
    return found


def came_from_clock_tools(moment_utc: datetime, messages: list, tolerance_seconds: int = 60) -> bool:
    """True if `moment_utc` equals (within a minute) a time computed by time_math or plan_departure earlier in this turn.
    This is what stops a time remembered from an old answer, or invented, from being written."""
    return any(abs((moment_utc - c).total_seconds()) <= tolerance_seconds for c in turn_clock_results(messages))


# ---- the runtime side: where the user's timezone and the clock come from -------------------------------------------------

async def user_timezone(user_id: str) -> Optional[str]:
    """The zone every clock time the owner states is read in: the saved profile timezone (users.timezone, e.g. 'Africa/Lagos') FIRST (owner's
    rule, 2026-12-14). The device-reported zone in the cached world state is only a fallback when no profile zone is saved: a browser whose
    system zone is UTC or London (a work laptop) would otherwise make "6am" an hour off. Shared by time_math, plan_departure, create_reminder
    and the calendar writes, in chat, Telegram and voice."""
    try:
        from backend.db.postgres import get_supabase
        res = get_supabase().table("users").select("timezone").eq("id", user_id).maybe_single().execute()
        tz = (res.data or {}).get("timezone") if res else None
        if tz and not get_zone(tz)[1]:
            return tz
    except Exception as exc:
        logger.warning("profile timezone lookup failed (%s)", type(exc).__name__)
    try:
        from backend.db.cache import cache_get
        ws = await cache_get(user_id)
        tz = ((ws or {}).get("temporal") or {}).get("timezone")
        if tz and not get_zone(tz)[1]:      # only a zone name this machine can resolve
            return tz
    except Exception as exc:
        logger.warning("world-state timezone lookup failed (%s)", type(exc).__name__)
    return None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def prepare_write_time(user_id: str, scheduled_at: str, messages: Optional[list]):
    """Everything a tool must check before it WRITES a moment in time. Returns (utc_moment, zone_name, tz_assumed, local_text);
    raises TimeError with a message the model can act on. The same function backs the real create_reminder and the eval's dry-run stub."""
    zone_name = await user_timezone(user_id)
    moment, zone_used, assumed = parse_when(scheduled_at, zone_name, utc_now())
    if messages is not None and not came_from_clock_tools(moment, messages):
        logger.info("[write-guard] refused: time not produced by a clock tool this turn")
        raise TimeError("that time did not come from time_math or plan_departure in this turn. "
                        "Call time_math (or plan_departure) first, then pass its result_local_iso / leave_by_local_iso.")
    return moment, zone_used, assumed, describe(moment.astimezone(get_zone(zone_name)[0]), zone_used)


_OFFSET_UNIT_MINUTES = {"offset_minutes": 1, "offset_hours": 60, "offset_days": 1440}


def offsets_to_minutes(offset_minutes=None, offset_hours=None, offset_days=None) -> tuple[list[float], list[str]]:
    """The only place hours and days become minutes. Returns (every adjustment in minutes, each adjustment as the user said it, for the reply)."""
    minutes, said = [], []
    for name, values in (("offset_minutes", offset_minutes), ("offset_hours", offset_hours), ("offset_days", offset_days)):
        unit = name.split("_")[1]
        for v in values or []:
            v = float(v)
            minutes.append(v * _OFFSET_UNIT_MINUTES[name])
            shown = f"{v:+g}".replace("+", "plus ").replace("-", "minus ")
            said.append(f"{shown} {unit[:-1] if abs(v) == 1 else unit}")
    return minutes, said


@tool
async def time_math(
    user_id: Annotated[str, InjectedState("user_id")],
    day: str = "today",
    time_of_day: str = "now",
    offset_minutes: Optional[list[float]] = None,
    offset_hours: Optional[list[float]] = None,
    offset_days: Optional[list[float]] = None,
) -> dict:
    """
    The ONLY way to get a clock time or date that involves arithmetic. NEVER add or subtract minutes, hours or days in your head.

    CALL THIS for: "what time should I leave to be there by 8:30 with a 10-minute buffer", "in 3 hours", "what time is it in 45 minutes",
    "tomorrow at 9", "next Friday at 2pm", and BEFORE every create_reminder, so the time you pass to it came from here.

    How: day = today | tomorrow | day after tomorrow | a weekday name | YYYY-MM-DD.  time_of_day = "08:30" / "8:30am" / "noon" / "now".
    Adjustments: put each one in the list for the unit the user used, as a separate signed number (negative = earlier). Do NOT convert
    between units: the tool does that and adds everything up.
      offset_minutes = [..]   offset_hours = [..]   offset_days = [..]
      "be there by 8:30 tomorrow, 52 minute drive, 10 minute buffer"
         -> day="tomorrow", time_of_day="08:30", offset_minutes=[-52, -10]   (the result is 07:28)
      "in 90 minutes"  -> time_of_day="now", offset_minutes=[90]
      "in 3 hours"     -> time_of_day="now", offset_hours=[3]
      "in 2 days at 9" -> time_of_day="09:00", offset_days=[2]

    Returns the result in the user's own timezone, with the day, the clock time and the zone spelled out in `result` (quote it to the
    user), `result_local_iso` (pass THIS to create_reminder), `adjustments` (what was added, as you passed it), and `now`.
    Dates and times are always in the user's timezone.
    """
    zone_name = await user_timezone(user_id)
    try:
        minutes, said = offsets_to_minutes(offset_minutes, offset_hours, offset_days)
        out = time_math_result(day, time_of_day, minutes, zone_name, utc_now())
        out["adjustments"] = said
        return out
    except (TimeError, ValueError) as exc:
        return {"error": str(exc)}
