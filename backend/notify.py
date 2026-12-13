"""notify(): the one send path for proactive messages (docs/PROACTIVE_PLAN.md, Stage 1).

Every proactive message becomes a nudge row (the app bell keeps working from it) and, when a channel is enabled, a delivery row that the
delivery job sends. Rules, all in the owner's time zone (users.timezone):
  - quiet hours 22:00-06:30: the delivery is held until 06:30;
  - at most DAILY_CAP proactive deliveries per local day (counted on the day a held message will go); over the cap it is dropped;
  - only BYPASS kinds (reminders the owner set himself, system-failure alerts) skip both, and they do not count toward the cap;
  - one nudge per (user, nudge_type, subject_key, local date). subject_key names the thing: person:<id>, goal:<id>, or
    reminder_key(id, scheduled time) for owner reminders, so a rescheduled reminder is a new subject.

Two switches, both off by default:
  NOTIFY_DB_KEYS=1    only after migration 010 is applied: nudges carry subject_key/local_date and the unique index backs the code check.
  TELEGRAM_ENABLED=1  a channel exists; delivery rows are written only when NOTIFY_DB_KEYS=1 too (their table comes with 010).
With NOTIFY_DB_KEYS=0 notify writes the nudge only, dedupes in code (person_id for person subjects, the message text for other subjects,
never by text for owner reminders) and returns the delivery decision without storing it.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from backend.ownership import written_row

logger = logging.getLogger(__name__)

QUIET_START = time(22, 0)
QUIET_END = time(6, 30)
DAILY_CAP = 8
BYPASS = frozenset({"owner_reminder", "system_failure"})
DEFAULT_TZ = "Africa/Lagos"            # users.timezone default (migration 001)
URGENCIES = ("low", "medium", "high")  # nudge_history.priority check
CHANNEL = "telegram"


@dataclass(frozen=True)
class Delivery:
    status: str                 # pending | suppressed
    reason: str | None          # None | quiet_hours | daily_cap
    send_after: datetime        # UTC
    local_date: date            # the owner's local date the message goes out (the cap's day)
    bypass: bool


@dataclass(frozen=True)
class Notified:
    status: str                 # created | duplicate | failed
    nudge: dict | None
    delivery: Delivery | None


def db_keys_enabled() -> bool:
    """NOTIFY_DB_KEYS=1 only after migration 010 is applied: write subject_key/local_date (the unique index backs the code check)."""
    return os.getenv("NOTIFY_DB_KEYS", "0").strip() == "1"


def delivery_enabled() -> bool:
    """Delivery rows need both: the table (NOTIFY_DB_KEYS, migration 010) and a channel (TELEGRAM_ENABLED)."""
    return db_keys_enabled() and os.getenv("TELEGRAM_ENABLED", "0").strip() == "1"


def reminder_key(reminder_id, scheduled_at) -> str:
    """Owner reminders: id + scheduled time, so moving a reminder never makes it look like one already sent."""
    return f"reminder:{reminder_id}@{scheduled_at}"


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TZ)
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def _quiet(t: time) -> bool:
    return t >= QUIET_START or t < QUIET_END


def plan_delivery(kind: str, now: datetime, tz_name: str | None, count_for_day: Callable[[date], int]) -> Delivery:
    """Pure decision: when (and whether) a proactive message may reach the owner. count_for_day(local_date) = proactive deliveries already
    planned or sent for that local day (non-bypass, not suppressed)."""
    tz = zone(tz_name)
    local = now.astimezone(tz)
    if kind in BYPASS:
        return Delivery("pending", None, now, local.date(), True)
    reason = None
    send_local = local
    if _quiet(local.time()):
        reason = "quiet_hours"
        day = local.date() + timedelta(days=1) if local.time() >= QUIET_START else local.date()
        send_local = datetime.combine(day, QUIET_END, tzinfo=tz)
    send_after = send_local.astimezone(timezone.utc)
    if count_for_day(send_local.date()) >= DAILY_CAP:
        return Delivery("suppressed", "daily_cap", send_after, send_local.date(), False)
    return Delivery("pending", reason, send_after, send_local.date(), False)


def _user_tz(db, user_id: str) -> str | None:
    row = db.table("users").select("timezone").eq("id", user_id).maybe_single().execute()
    return (getattr(row, "data", None) or {}).get("timezone")


def _local_day_bounds(local_day: date, tz: ZoneInfo) -> tuple[str, str]:
    start = datetime.combine(local_day, time(0, 0), tzinfo=tz)
    return start.astimezone(timezone.utc).isoformat(), (start + timedelta(days=1)).astimezone(timezone.utc).isoformat()


def _already_sent(db, user_id, nudge_type, subject_key, person_id, text, local_day, tz) -> bool:
    start, end = _local_day_bounds(local_day, tz)
    rows = db.table("nudge_history").select("id, person_id, message, subject_key").eq("user_id", user_id) \
        .eq("nudge_type", nudge_type).gte("delivered_at", start).lt("delivered_at", end).execute().data or []
    for row in rows:
        if row.get("subject_key"):
            if row["subject_key"] == subject_key:
                return True
        elif subject_key.startswith("reminder:"):
            continue          # no key on old rows: never guess by text, a moved reminder must still arrive (check_due_events sends once per event)
        elif person_id and subject_key.startswith("person:"):
            if row.get("person_id") == person_id:
                return True
        elif row.get("message") == text:
            return True
    return False


def _count_for_day(db, user_id) -> Callable[[date], int]:
    def count(day: date) -> int:
        rows = db.table("notification_deliveries").select("id, bypass, status").eq("user_id", user_id) \
            .eq("local_date", day.isoformat()).in_("status", ["pending", "sending", "sent"]).execute().data or []
        return sum(1 for r in rows if not r.get("bypass"))
    return count


def _is_unique_violation(exc: Exception) -> bool:
    return getattr(exc, "code", None) == "23505" or "23505" in str(getattr(exc, "args", ""))


def notify(user_id: str, kind: str, subject_key: str, text: str, urgency: str = "medium", *, nudge_type: str | None = None,
           person_id: str | None = None, db=None, now: datetime | None = None) -> Notified:
    """Write one proactive message. Never raises: storage problems come back as status 'failed' (logged without the text)."""
    if db is None:
        from backend.db.postgres import get_supabase
        db = get_supabase()
    now = now or datetime.now(timezone.utc)
    nudge_type = nudge_type or kind
    keyed, deliver = db_keys_enabled(), delivery_enabled()
    if not keyed and os.getenv("TELEGRAM_ENABLED", "0").strip() == "1":
        logger.warning("[notify] TELEGRAM_ENABLED=1 without NOTIFY_DB_KEYS=1 (migration 010): nothing is queued for delivery")
    try:
        tz_name = _user_tz(db, user_id)
        tz = zone(tz_name)
        local_day = now.astimezone(tz).date()
        if _already_sent(db, user_id, nudge_type, subject_key, person_id, text, local_day, tz):
            return Notified("duplicate", None, None)
        delivery = plan_delivery(kind, now, tz_name, _count_for_day(db, user_id) if deliver else (lambda day: 0))
        row = {
            "user_id": user_id,
            "nudge_type": nudge_type,
            "message": text,
            "priority": urgency if urgency in URGENCIES else "medium",
            "delivered_at": now.isoformat(),
        }
        if person_id:
            row["person_id"] = person_id
        if keyed:
            row["subject_key"] = subject_key
            row["local_date"] = local_day.isoformat()
        try:
            nudge = written_row(db.table("nudge_history").insert(row).execute())
        except Exception as exc:
            if _is_unique_violation(exc):
                return Notified("duplicate", None, None)
            raise
        if deliver:
            written_row(db.table("notification_deliveries").insert({
                "user_id": user_id,
                "nudge_id": nudge["id"],
                "channel": CHANNEL,
                "kind": kind,
                "bypass": delivery.bypass,
                "status": delivery.status,
                "last_error_code": delivery.reason if delivery.status == "suppressed" else None,
                "send_after": delivery.send_after.isoformat(),
                "local_date": delivery.local_date.isoformat(),
                "attempts": 0,
            }).execute())
        return Notified("created", nudge, delivery)
    except Exception as exc:
        logger.error("[notify] %s for %s not written (%s)", kind, subject_key.split(":", 1)[0], type(exc).__name__)
        return Notified("failed", None, None)
