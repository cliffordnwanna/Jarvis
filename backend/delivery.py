"""The delivery job (docs/PROACTIVE_PLAN.md, Stage 1): POST /internal/jobs/deliver sends due notification_deliveries.

Called by migration 011's pg_net trigger (on insert) and its 1-minute pg_cron sweep, which only fires when something is due. Per row:
  1. claim:   UPDATE ... SET status='sending', attempts=n+1, claimed_at=now WHERE id=$id AND status='pending' AND attempts=n
              (two runs never send one row; send_after keeps the due time, claimed_at says when this attempt started)
  2. rules:   the same quiet hours, daily cap and bypass kinds as notify(): a non-bypass row that comes due inside quiet hours goes back
              to pending until 06:30 local; one over the day's cap (counted on rows already sent that local day) is suppressed
  3. send:    to the owner's linked address; text about other people or money goes out as a one-line pointer into the app, never the detail
              (bot messages are not end-to-end encrypted)
  4. result:  sent (sent_at) / pending again after a backoff (1 min, then 5) / failed after MAX_ATTEMPTS; only the error CODE is stored
Stuck = status 'sending' and claimed_at older than STUCK_AFTER (the process died mid-send); never judged by send_after, which is only the
due time. One run reclaims it, with a conditional update on the old claimed_at, and marks it failed 'unknown_outcome', never re-sent:
the message may already have arrived. Off unless NOTIFY_DB_KEYS=1 (migration 010). With the channel off (TELEGRAM_ENABLED != 1 or no
token) due pending rows are marked suppressed 'channel_off', so migration 011's sweep stops calling the job.
"""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone

from backend import notify

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
BACKOFF = (timedelta(minutes=1), timedelta(minutes=5))       # after the 1st and 2nd failure
STUCK_AFTER = timedelta(minutes=10)
BATCH = 20
DEFAULT_APP_URL = "https://jarvis-eta-self.vercel.app"

# Kinds whose text may be sent as written (still checked for money words). Everything else, and anything tied to a person, is a pointer.
PLAIN_KINDS = {"owner_reminder", "system_failure", "goal", "weather"}
_MONEY = re.compile(r"[₦$£€]|\b(ngn|usd|naira|dollars?|pounds?|bank|account|payment|pay|paid|transfer|salary|invoice|loan|debt|rent|card|"
                    r"balance|budget|price|cost|fee|refund)\b", re.I)


def app_url() -> str:
    return (os.getenv("JARVIS_APP_URL") or DEFAULT_APP_URL).rstrip("/")


def outbound_text(kind: str, nudge: dict) -> str:
    message = (nudge.get("message") or "").strip()
    about_a_person = bool(nudge.get("person_id")) or (nudge.get("nudge_type") or "").startswith("relationship_") and kind != "owner_reminder"
    if kind in PLAIN_KINDS and not about_a_person and not _MONEY.search(message):
        return message
    label = "A reminder" if kind == "owner_reminder" else "Your morning briefing" if kind == "morning_briefing" else "Something"
    return f"{label} from JARVIS is waiting in the app: {app_url()}"


def _parse(ts) -> datetime:
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))


def _address(db, channel, user_id) -> str | None:
    rows = db.table(channel.link_table).select("chat_id").eq("user_id", user_id).limit(1).execute().data or []
    chat = rows[0].get("chat_id") if rows else None
    return str(chat) if chat not in (None, "") else None


def _sent_today(db, user_id, local_date: str) -> int:
    rows = db.table("notification_deliveries").select("id, bypass").eq("user_id", user_id).eq("local_date", local_date).eq("status", "sent").execute().data or []
    return sum(1 for r in rows if not r.get("bypass"))


def _finish(db, row_id: str, attempts: int, change: dict) -> None:
    db.table("notification_deliveries").update(change).eq("id", row_id).eq("status", "sending").eq("attempts", attempts).execute()


def _fail_stuck(db, now: datetime) -> int:
    """UPDATE ... SET status='failed', last_error_code='unknown_outcome' WHERE id=$id AND status='sending' AND claimed_at=$old:
    of two runs that both see the stuck row, only one update matches."""
    cutoff = (now - STUCK_AFTER).isoformat()
    rows = db.table("notification_deliveries").select("id, claimed_at").eq("status", "sending").lt("claimed_at", cutoff).execute().data or []
    count = 0
    for r in rows:
        done = db.table("notification_deliveries").update({"status": "failed", "last_error_code": "unknown_outcome"}) \
            .eq("id", r["id"]).eq("status", "sending").eq("claimed_at", r["claimed_at"]).execute().data
        count += 1 if done else 0
    return count


def _suppress_channel_off(db, now: datetime) -> int:
    due = db.table("notification_deliveries").select("id").eq("status", "pending").lte("send_after", now.isoformat()).execute().data or []
    count = 0
    for r in due:
        done = db.table("notification_deliveries").update({"status": "suppressed", "last_error_code": "channel_off"}) \
            .eq("id", r["id"]).eq("status", "pending").execute().data
        count += 1 if done else 0
    return count


async def deliver_due(db=None, channel=None, now: datetime | None = None) -> dict:
    if db is None:
        from backend.db.postgres import get_supabase
        db = get_supabase()
    if channel is None:
        from backend.channels import get_channel
        channel = get_channel()
    if not notify.db_keys_enabled():                      # migration 010's table may not exist: touch nothing
        return {"skipped": "off"}
    now = now or datetime.now(timezone.utc)
    out = {"sent": 0, "retry": 0, "failed": 0, "held": 0, "suppressed": 0, "claimed_elsewhere": 0, "stuck": 0, "errors": 0}
    if not notify.delivery_enabled() or channel is None:   # channel off: settle what is due so the sweep goes quiet
        out["suppressed"] = _suppress_channel_off(db, now)
        logger.info("[delivery] channel off: %s due rows suppressed", out["suppressed"])
        return out
    out["stuck"] = _fail_stuck(db, now)
    due = db.table("notification_deliveries").select("*").eq("status", "pending").lte("send_after", now.isoformat()) \
        .order("send_after").limit(BATCH).execute().data or []
    for row in due:
        try:
            await _deliver_one(db, channel, row, now, out)
        except Exception as exc:
            out["errors"] += 1
            logger.error("[delivery] row not processed (%s)", type(exc).__name__)
    logger.info("[delivery] %s", {k: v for k, v in out.items() if v})
    return out


async def _deliver_one(db, channel, row: dict, now: datetime, out: dict) -> None:
    n = int(row.get("attempts") or 0)
    if n >= MAX_ATTEMPTS:
        return
    claimed = db.table("notification_deliveries").update({"status": "sending", "attempts": n + 1, "claimed_at": now.isoformat()}) \
        .eq("id", row["id"]).eq("status", "pending").eq("attempts", n).execute().data
    if not claimed:
        out["claimed_elsewhere"] += 1
        return
    attempts = n + 1
    user_id, kind = row["user_id"], row.get("kind") or ""

    tz_name = notify._user_tz(db, user_id)
    plan = notify.plan_delivery(kind, now, tz_name, lambda day: _sent_today(db, user_id, day.isoformat()))
    if plan.reason == "quiet_hours":                       # came due inside quiet hours: back to pending, attempt not spent
        _finish(db, row["id"], attempts, {"status": "pending", "attempts": n, "send_after": plan.send_after.isoformat(),
                                          "local_date": plan.local_date.isoformat(), "claimed_at": None})
        out["held"] += 1
        return
    if plan.status == "suppressed":
        _finish(db, row["id"], attempts, {"status": "suppressed", "last_error_code": plan.reason})
        out["suppressed"] += 1
        return

    nudges = db.table("nudge_history").select("id, message, nudge_type, person_id").eq("id", row["nudge_id"]).eq("user_id", user_id).limit(1).execute().data or []
    if not nudges:
        _finish(db, row["id"], attempts, {"status": "failed", "last_error_code": "nudge_missing"})
        out["failed"] += 1
        return
    address = _address(db, channel, user_id)
    if not address:
        _finish(db, row["id"], attempts, {"status": "failed", "last_error_code": "not_linked"})
        out["failed"] += 1
        return

    result = await channel.send(address, outbound_text(kind, nudges[0]))
    if result.ok:
        _finish(db, row["id"], attempts, {"status": "sent", "sent_at": now.isoformat(), "last_error_code": None})
        out["sent"] += 1
    elif attempts >= MAX_ATTEMPTS:
        _finish(db, row["id"], attempts, {"status": "failed", "last_error_code": (result.error_code or "error")[:40]})
        out["failed"] += 1
    else:
        _finish(db, row["id"], attempts, {"status": "pending", "last_error_code": (result.error_code or "error")[:40],
                                          "send_after": (now + BACKOFF[attempts - 1]).isoformat(), "claimed_at": None})
        out["retry"] += 1


async def run() -> None:
    """Entry point for POST /internal/jobs/deliver."""
    await deliver_due()
