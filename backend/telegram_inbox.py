"""The Telegram inbox job (docs/PROACTIVE_PLAN.md, Stage 2): POST /internal/jobs/telegram answers what the owner sent the bot.

The webhook only stores each message from the LINKED chat in telegram_inbox (migration 012) and returns 200; this job does the work. It
is called by migration 012's pg_net trigger on insert and by its 1-minute sweep. Off unless TELEGRAM_INBOUND=1 (and the channel is on).
Per row:
  1. claim:   UPDATE ... SET status='processing', attempts=1, claimed_at=now WHERE update_id=$id AND status='pending' AND attempts=0
              (two runs never take one row; attempts is capped at 1 in the database, so a row is never processed twice)
  2. typing:  "typing…" right away and every few seconds while the agent works
  3. turn:    the SAME text turn as the app (main.prepare_text_turn + main.text_turn_events): same graph, tools, tool selection, memory
              write policy, honesty gate. The exchange is saved to the owner's conversation for that local day ("Telegram · Mon 14 Dec"),
              so the app shows it. The Deep-research router is not used here (the app's /agent routes before the turn; unverified gap).
  4. reply:   app-only markers (timers, maps) and markdown are removed. Anything about other people or money goes out as a one-line
              pointer plus the app link, never the detail (Stage 1 privacy rule; bot messages are not end-to-end encrypted). Decided in
              order: a people or email tool was used; money words (delivery._MONEY); a name from the owner's people store; then a small
              model check. Any failure of a check counts as sensitive (fail closed).
  5. finish:  done / failed with an error CODE only; the stored text is cleared (the database requires it once a row is finished).
Stuck = 'processing' with claimed_at older than STUCK_AFTER (the run died). It is marked failed 'unknown_outcome', never re-run (it may
have replied already), and the owner is asked once to send it again. With inbound off, open rows are closed as 'inbound_off' so the
sweep goes quiet. Nothing here logs message text or chat ids.
"""
from __future__ import annotations

import asyncio
import logging
import os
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
NAMESPACE = uuid.UUID("6f0f3c1e-6d43-4f0e-9a51-6a7e1b1f2c90")     # fixed: the same owner and day always map to the same conversation

# Tools whose results are about other people or money: a reply after any of them is always a pointer.
PERSONAL_TOOLS = {"gmail_search", "gmail_read", "gmail_compose_link", "add_person", "add_note_for_person", "update_person_tool",
                  "get_exchange_rate"}

CHECK_PROMPT = (
    "You check a reply before it is sent over a messenger that is not end-to-end encrypted. Answer with one word, YES or NO.\n"
    "YES if the reply names or describes any specific person other than the reader (a name, an email sender, a meeting attendee, a "
    "relative or colleague such as 'your mum' or 'your manager'), or mentions money in any way (amounts, prices, payments, balances, "
    "salaries, debts, costs).\n"
    "NO only if it does neither."
)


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


async def run_shared_turn(user_id: str, thread_id: str, text: str) -> tuple[str, list[str]]:
    """The app's own text turn, collected instead of streamed. Raises TurnFailed when the turn reports an error (nothing half-sent)."""
    from backend import main
    turn = await main.prepare_text_turn(user_id, thread_id, text, False, source="telegram")
    async for kind, value in main.text_turn_events(turn):
        if kind == "error":
            raise TurnFailed("persist" if value == main.TURN_NOT_SAVED else "agent")
    return turn.content, list(turn.tools_used)


def parse_verdict(answer: str | None) -> bool:
    """True = sensitive. Only a plain NO lets the reply through."""
    return (answer or "").strip().strip(".").upper() != "NO"


async def classify_with_model(text: str) -> bool:
    from openai import AsyncOpenAI
    from backend.models import BACKGROUND_MODEL, out_limit
    client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    res = await client.chat.completions.create(
        model=BACKGROUND_MODEL,
        messages=[{"role": "system", "content": CHECK_PROMPT}, {"role": "user", "content": text[:4000]}],
        **out_limit(BACKGROUND_MODEL, 16),
    )
    return parse_verdict(res.choices[0].message.content)


def pointer_text() -> str:
    return f"That answer involves other people or money, so it's in the app: {delivery.app_url()}"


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


def _names_in(db, user_id: str, text: str) -> bool:
    rows = db.table("people").select("name").eq("user_id", user_id).execute().data or []
    for row in rows:
        name = (row.get("name") or "").strip()
        for token in {name, *name.split()[:1]}:
            if len(token) >= 3 and re.search(rf"(?<!\w){re.escape(token)}(?!\w)", text, re.I):
                return True
    return False


async def is_sensitive(db, user_id: str, text: str, tools: list[str], classify) -> bool:
    if PERSONAL_TOOLS.intersection(tools):
        return True
    if delivery._MONEY.search(text):
        return True
    try:
        if await asyncio.to_thread(_names_in, db, user_id, text):
            return True
        return bool(await classify(text))
    except Exception as exc:
        logger.warning("[telegram] privacy check failed, sending a pointer (%s)", type(exc).__name__)
        return True


def _close(db, update_id, claimed_at: str, now: datetime | None, status: str, code: str | None = None, conversation_id: str | None = None):
    change = {"status": status, "error_code": code, "processed_at": (now or datetime.now(timezone.utc)).isoformat(), "text": None}
    if conversation_id:
        change["conversation_id"] = conversation_id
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


async def _process_one(db, channel, row: dict, fixed: datetime | None, runner, classify, out: dict) -> None:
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
    pointer = await is_sensitive(db, user_id, outgoing, tools, classify)
    if pointer:
        outgoing = pointer_text()
    result = await channel.send(address, outgoing)
    if result.ok:
        _close(db, update_id, claimed_at, fixed, "done", None, thread_id)
        out["done"] += 1
    else:
        _close(db, update_id, claimed_at, fixed, "failed", f"send_{result.error_code}"[:40], thread_id)
        out["failed"] += 1
    logger.info("[telegram] reply %s pointer=%s tools=%d ms=%d", "sent" if result.ok else "failed", int(pointer), len(tools),
                int((time.perf_counter() - started) * 1000))


async def process_inbox(db=None, channel=None, now: datetime | None = None, runner=None, classify=None) -> dict:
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
    classify = classify or classify_with_model
    deadline = time.monotonic() + BUDGET_SECONDS
    rows = db.table(TABLE).select("update_id, user_id, text, attempts").eq("status", "pending").order("received_at").limit(BATCH).execute().data or []
    for row in rows:
        if time.monotonic() > deadline:
            break
        await _process_one(db, channel, row, fixed, runner, classify, out)
    logger.info("[telegram] inbox run %s", " ".join(f"{k}={v}" for k, v in sorted(out.items())))
    return out


async def run() -> None:
    """Entry point for POST /internal/jobs/telegram."""
    await process_inbox()
