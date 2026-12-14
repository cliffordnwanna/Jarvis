"""The Telegram inbox job (docs/PROACTIVE_PLAN.md, Stage 2): POST /internal/jobs/telegram answers what the owner sent the bot.

The webhook only stores each message from the LINKED chat in telegram_inbox (migration 012) and returns 200; this job does the work. It
is called by migration 012's pg_net trigger on insert and by its 1-minute sweep. Off unless TELEGRAM_INBOUND=1 (and the channel is on).
Per row:
  1. claim:   UPDATE ... SET status='processing', attempts=1, claimed_at=now WHERE update_id=$id AND status='pending' AND attempts=0
              (two runs never take one row; attempts is capped at 1 in the database, so a row is never processed twice)
  2. typing:  "typing…" right away and every few seconds while the agent works
  3. turn:    the SAME turn as the app: first the Deep-research auto-router (main.routes_to_deep, same flags as /agent); a research
              question goes to the shared Deep turn (routers.research.deep_events), everything else to the shared text turn
              (main.prepare_text_turn + main.text_turn_events): same graph, tools, tool selection, memory write policy, honesty gate.
              The exchange is saved to the owner's conversation for that local day ("Telegram · Mon 14 Dec"), so the app shows it.
  4. reply:   the agent's answer in full, exactly as the app gets it (the owner chose no privacy filtering on Telegram, 2026-12-14),
              converted to plain text: app-only markers (timers, maps) and markdown are removed. Each reply is recorded as reply_kind
              'full' and the count since 00:00 UTC is logged after every reply (counts only).
  5. finish:  done / failed with an error CODE only; the stored text is cleared (the database requires it once a row is finished).
Stuck = 'processing' with claimed_at older than STUCK_AFTER (the run died). It is marked failed 'unknown_outcome', never re-run (it may
have replied already), and the owner is asked once to send it again. With inbound off, open rows are closed as 'inbound_off' so the
sweep goes quiet. Nothing here logs message text or chat ids.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import date, datetime, timedelta, timezone

from backend import delivery, notify
from backend.channels import env_value, get_channel
from backend.notify import zone

logger = logging.getLogger(__name__)

TABLE = "telegram_inbox"
STUCK_AFTER = timedelta(minutes=10)            # matches migration 012's sweep
BATCH = 5
BUDGET_SECONDS = 180                           # stop taking new rows after this; the sweep picks up the rest (job timeout is 240 s)
TYPING_EVERY_SECONDS = 4                       # Telegram shows "typing…" for about 5 s
FAILED_TEXT = "Sorry, I couldn't answer that one. Please try again in a moment."
LOST_TEXT = "I couldn't finish replying to your last message. Please send it again."
TIMER_NOTE = "(Timers run in the app.)"
MEDIA_TEXT = "I can't read voice notes or photos on Telegram yet; that's coming soon. Type it, or use the app."
NAMESPACE = uuid.UUID("6f0f3c1e-6d43-4f0e-9a51-6a7e1b1f2c90")     # fixed: the same owner and day always map to the same conversation

class TurnFailed(Exception):
    pass


def inbound_enabled() -> bool:
    return env_value("TELEGRAM_INBOUND", "0") == "1"


def conversation_for(user_id: str, local_day: date) -> str:
    return str(uuid.uuid5(NAMESPACE, f"telegram:{user_id}:{local_day.isoformat()}"))


def _title(local_day: date) -> str:
    return f"Telegram · {local_day:%a} {local_day.day} {local_day:%b}"


async def ensure_telegram_conversation(thread_id: str, user_id: str, local_day: date) -> None:
    from backend.ownership import ensure_conversation
    await asyncio.to_thread(ensure_conversation, thread_id, user_id, _title(local_day))


DEEP_TOOL = "deep_research"                    # reported in place of tool names when the Deep turn answered


async def run_shared_turn(user_id: str, thread_id: str, text: str) -> tuple[str, list[str]]:
    """The app's own turn, collected instead of streamed: the Deep auto-router first, exactly as /agent, then the Deep turn or the text
    turn. Raises TurnFailed when the turn reports an error (nothing half-sent)."""
    from backend import main
    if await main.routes_to_deep(user_id, text):
        return await run_deep_turn(user_id, thread_id, text)
    turn = await main.prepare_text_turn(user_id, thread_id, text, False, source="telegram")
    async for kind, value in main.text_turn_events(turn):
        if kind == "error":
            raise TurnFailed("persist" if value == main.TURN_NOT_SAVED else "agent")
    return turn.content, list(turn.tools_used)


async def run_deep_turn(user_id: str, thread_id: str, text: str) -> tuple[str, list[str]]:
    from backend import main
    from backend.routers.research import deep_events
    answer = ""
    async for kind, value in deep_events(main.app, user_id, thread_id, text, source="telegram"):
        if kind == "limit":
            return value, []                       # the daily research cap message, as the app shows it
        if kind == "fatal":
            raise TurnFailed("deep")
        if kind == "content":
            answer = value
    return answer, [DEEP_TOOL]


def telegram_text(reply: str) -> str:
    """The reply as plain text for Telegram: no app-only markers (the app renders timers and maps itself), no markdown emphasis or headings."""
    timer = "__TIMER__:" in reply
    text = re.sub(r"\s*__TIMER__:\d+(?:\.\d+)?:[^\n]+", "", reply)
    text = re.sub(r"\s*__MAP_PLACES__:\[[\s\S]+?\](?:\n|$)", "\n", text)
    text = re.sub(r"\s*__MAP_ROUTE__:\{[\s\S]+?\}(?:\n|$)", "\n", text)
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = text.strip()
    if text and timer:
        text += f"\n\n{TIMER_NOTE}"
    return text


def _close(db, update_id, claimed_at: str, now: datetime | None, status: str, code: str | None = None, conversation_id: str | None = None,
           reply_kind: str | None = None):
    change = {"status": status, "error_code": code, "processed_at": (now or datetime.now(timezone.utc)).isoformat(), "text": None}
    if conversation_id:
        change["conversation_id"] = conversation_id
    if reply_kind:
        change["reply_kind"] = reply_kind
    db.table(TABLE).update(change).eq("update_id", update_id).eq("status", "processing").eq("claimed_at", claimed_at).execute()


def _close_open(db, now: datetime, code: str) -> int:
    """Inbound off: close pending rows, and processing rows whose claim is stale, so the sweep stops calling the job."""
    closed = 0
    change = {"status": "failed", "error_code": code, "processed_at": now.isoformat(), "text": None}
    closed += len(db.table(TABLE).update(change).eq("status", "pending").execute().data or [])
    closed += len(db.table(TABLE).update(change).eq("status", "processing").lt("claimed_at", (now - STUCK_AFTER).isoformat()).execute().data or [])
    return closed


async def _settle_stuck(db, channel, now: datetime, out: dict) -> None:
    cutoff = (now - STUCK_AFTER).isoformat()
    rows = db.table(TABLE).select("update_id, user_id, claimed_at").eq("status", "processing").lt("claimed_at", cutoff).execute().data or []
    for r in rows:
        won = db.table(TABLE).update({"status": "failed", "error_code": "unknown_outcome", "processed_at": now.isoformat(), "text": None}) \
            .eq("update_id", r["update_id"]).eq("status", "processing").eq("claimed_at", r["claimed_at"]).execute().data
        if not won:
            continue
        out["stuck"] += 1
        address = delivery._address(db, channel, r["user_id"])
        if address:
            await channel.send(address, LOST_TEXT)


async def _keep_typing(channel, address: str) -> None:
    while True:
        await asyncio.sleep(TYPING_EVERY_SECONDS)
        await channel.show_typing(address)


async def _process_one(db, channel, row: dict, fixed: datetime | None, runner, out: dict) -> None:
    """fixed = the time tests pass in; a real run stamps the claim and the finish with the clock at that moment."""
    update_id, user_id = row["update_id"], row["user_id"]
    now = fixed or datetime.now(timezone.utc)
    claimed_at = now.isoformat()
    claimed = db.table(TABLE).update({"status": "processing", "attempts": 1, "claimed_at": claimed_at}) \
        .eq("update_id", update_id).eq("status", "pending").eq("attempts", 0).execute().data
    if not claimed:
        out["claimed_elsewhere"] += 1
        return
    text = claimed[0].get("text") or row.get("text") or ""

    address = delivery._address(db, channel, user_id)
    if not address:
        _close(db, update_id, claimed_at, fixed, "failed", "unlinked")
        out["failed"] += 1
        return

    local_day = now.astimezone(zone(notify._user_tz(db, user_id))).date()
    thread_id = conversation_for(user_id, local_day)
    await channel.show_typing(address)
    typing = asyncio.create_task(_keep_typing(channel, address))
    started = time.perf_counter()
    try:
        await ensure_telegram_conversation(thread_id, user_id, local_day)
        reply, tools = await runner(user_id, thread_id, text)
    except Exception as exc:
        logger.error("[telegram] turn failed (%s)", type(exc).__name__)
        _close(db, update_id, claimed_at, fixed, "failed", "agent_failed", thread_id)
        await channel.send(address, FAILED_TEXT)
        out["failed"] += 1
        return
    finally:
        typing.cancel()

    outgoing = telegram_text(reply or "")
    if not outgoing:
        _close(db, update_id, claimed_at, fixed, "failed", "empty_reply", thread_id)
        await channel.send(address, FAILED_TEXT)
        out["failed"] += 1
        return
    result = await channel.send(address, outgoing)
    if result.ok:
        _close(db, update_id, claimed_at, fixed, "done", None, thread_id, "full")
        out["done"] += 1
    else:
        _close(db, update_id, claimed_at, fixed, "failed", f"send_{result.error_code}"[:40], thread_id)
        out["failed"] += 1
    logger.info("[telegram] reply %s tools=%d ms=%d", "sent" if result.ok else "failed", len(tools), int((time.perf_counter() - started) * 1000))
    if result.ok:
        _log_daily_counts(db, now)


def daily_counts(db, now: datetime) -> dict:
    """Replies sent since 00:00 UTC, by kind. Counts only: no text, no ids. New replies are always 'full'; 'pointer' rows come only from
    before the privacy filter was removed (2026-12-14)."""
    start = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    rows = db.table(TABLE).select("reply_kind").eq("status", "done").gte("processed_at", start).execute().data or []
    counts = {"full": 0, "pointer": 0}
    for r in rows:
        if r.get("reply_kind") in counts:
            counts[r["reply_kind"]] += 1
    return counts


def _log_daily_counts(db, now: datetime) -> None:
    try:
        c = daily_counts(db, now)
    except Exception as exc:
        logger.warning("[telegram] daily count failed (%s)", type(exc).__name__)
        return
    logger.info("[telegram] replies today full=%d pointer=%d", c["full"], c["pointer"])


async def process_inbox(db=None, channel=None, now: datetime | None = None, runner=None) -> dict:
    if db is None:
        from backend.db.postgres import get_supabase
        db = get_supabase()
    fixed, now = now, now or datetime.now(timezone.utc)
    channel = channel if channel is not None else get_channel()
    out = {"done": 0, "failed": 0, "stuck": 0, "claimed_elsewhere": 0, "off": 0}
    if channel is None or not inbound_enabled():
        out["off"] = _close_open(db, now, "inbound_off")
        return out
    await _settle_stuck(db, channel, now, out)
    runner = runner or run_shared_turn
    deadline = time.monotonic() + BUDGET_SECONDS
    rows = db.table(TABLE).select("update_id, user_id, text, attempts").eq("status", "pending").order("received_at").limit(BATCH).execute().data or []
    for row in rows:
        if time.monotonic() > deadline:
            break
        await _process_one(db, channel, row, fixed, runner, out)
    logger.info("[telegram] inbox run %s", " ".join(f"{k}={v}" for k, v in sorted(out.items())))
    return out


async def run() -> None:
    """Entry point for POST /internal/jobs/telegram."""
    await process_inbox()
