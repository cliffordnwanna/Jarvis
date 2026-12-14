"""/telegram (docs/PROACTIVE_PLAN.md, Stage 1). All 404 / inert unless TELEGRAM_ENABLED=1 with a bot token (which needs migration 010).

  GET    /telegram/link      Settings: {linked, linked_at, bot_username}; the chat id never leaves the server
  POST   /telegram/link      Settings: a one-time code (10 minutes) and the t.me deep link that sends "/start <code>"; 429 when rate-limited
  DELETE /telegram/link      Settings: unlink
  POST   /telegram/webhook   Telegram only. Public by necessity (Telegram sends no user JWT): accepted only with the
                             X-Telegram-Bot-Api-Secret-Token header matching TELEGRAM_WEBHOOK_SECRET (>= 24 chars, constant-time compare).
                             Every text message goes to linking: the code (bare or "/start <code>") links, a bare "/start" gets one
                             hint per chat per hour. With TELEGRAM_INBOUND=1 (Stage 2, migration 012) a message from the LINKED chat is
                             stored in telegram_inbox and answered by the job, never in this request; a voice note or photo from it gets
                             one "not yet" reply (telegram_inbox.MEDIA_TEXT). Everything else is dropped with a
                             logged reason code. No message text or chat id is logged. Always 200 (so Telegram never retries into a loop),
                             except 503 when the inbox insert itself fails, so that message is retried rather than lost.
"""
from __future__ import annotations

import hmac
import logging
import os

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from postgrest.exceptions import APIError

from backend.auth import get_current_user
from backend.channels import env_value, get_channel, linking
from backend.db.postgres import get_supabase

logger = logging.getLogger(__name__)
router = APIRouter()
OK = {"ok": True}


def _channel_or_404():
    channel = get_channel()
    if channel is None:
        raise HTTPException(404, "Not found")
    return channel


def _bot_username() -> str | None:
    name = env_value("TELEGRAM_BOT_USERNAME").lstrip("@")
    return name or None


def _client_ip(request: Request) -> str:
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "unknown")


@router.get("/link")
async def link_status(user_id: str = Depends(get_current_user)):
    channel = _channel_or_404()
    rows = get_supabase().table(channel.link_table).select("chat_id, linked_at").eq("user_id", user_id).limit(1).execute().data or []
    linked = bool(rows and rows[0].get("chat_id"))
    return {"linked": linked, "linked_at": rows[0].get("linked_at") if linked else None, "bot_username": _bot_username()}


@router.post("/link")
async def create_link_code(request: Request, user_id: str = Depends(get_current_user)):
    channel = _channel_or_404()
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    try:
        code = linking.issue_code(user_id, _client_ip(request), db=get_supabase(), table=channel.link_table, now=now)
    except linking.RateLimited:
        raise HTTPException(429, "Too many codes. Wait a few minutes and try again.")
    bot = _bot_username()
    return {"code": code, "expires_at": (now + linking.CODE_TTL).isoformat(), "bot_username": bot,
            "deep_link": f"https://t.me/{bot}?start={code}" if bot else None}


@router.delete("/link")
async def unlink(user_id: str = Depends(get_current_user)):
    channel = _channel_or_404()
    linking.unlink(user_id, db=get_supabase(), table=channel.link_table)
    return {"status": "unlinked"}


def _secret_ok(supplied: str | None) -> bool:
    expected = env_value("TELEGRAM_WEBHOOK_SECRET")
    if len(expected) < 24:
        return False
    return hmac.compare_digest((supplied or "").encode(), expected.encode())


def _drop(reason: str) -> dict:
    """Every update the webhook does not act on is logged with a reason code (never the text or the chat id)."""
    (logger.warning if reason == "bad_secret" else logger.info)("[telegram] webhook drop reason=%s", reason)
    return OK


@router.post("/webhook")
async def webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    try:
        channel = get_channel()
        if channel is None:
            return _drop("channel_off")
        if not _secret_ok(x_telegram_bot_api_secret_token):
            return _drop("bad_secret")
        try:
            payload = await request.json()
        except Exception:
            return _drop("bad_json")
        if not isinstance(payload, dict):
            return _drop("bad_json")
        # Every text message goes to linking, which decides: a code (bare or after /start) links, a bare /start gets one hint,
        # a message from the linked chat comes back as "message", anything else is ignored.
        result = await linking.handle_inbound(channel, payload, db=get_supabase())
    except Exception as exc:
        logger.error("[telegram] webhook update ignored (%s)", type(exc).__name__)
        return OK
    if result.outcome == "linked":
        logger.info("[telegram] chat linked")
        return OK
    if result.outcome == "start_hint":
        logger.info("[telegram] start hint sent")
        return OK
    if result.outcome == "media":
        return await _media_reply(channel, result)
    if result.outcome != "message":
        return _drop(result.reason or "ignored")
    return _store_inbound(result)


async def _media_reply(channel, result) -> dict:
    """A voice note or photo from the linked chat: one reply saying it isn't supported yet (Telegram does not resend an update we answered
    200, so this is sent once per message). Nothing is stored; the file is never fetched."""
    from backend.telegram_inbox import MEDIA_TEXT, inbound_enabled
    if not inbound_enabled():
        return _drop("inbound_off")
    sent = await channel.send(result.inbound.address, MEDIA_TEXT)
    logger.info("[telegram] media reply kind=%s sent=%s", result.inbound.kind, int(sent.ok))
    return OK


def _store_inbound(result) -> dict | JSONResponse:
    """Stage 2 (TELEGRAM_INBOUND=1, needs migration 012): the linked chat's message goes into telegram_inbox and nothing else happens in this
    request; the job behind migration 012's trigger answers it. Telegram's retries of one update hit the update_id key. A storage failure is
    the one case that answers 503, so Telegram retries instead of the message being lost."""
    from backend.telegram_inbox import TABLE, inbound_enabled
    if not inbound_enabled():
        return _drop("inbound_off")
    try:
        get_supabase().table(TABLE).insert({"update_id": result.inbound.update_id, "user_id": result.user_id,
                                            "text": result.inbound.text, "status": "pending"}).execute()
    except APIError as exc:
        if exc.code == "23505":
            return _drop("duplicate")
        logger.error("[telegram] inbox store failed (%s)", exc.code or type(exc).__name__)
        return JSONResponse({"ok": False}, status_code=503)
    except Exception as exc:
        logger.error("[telegram] inbox store failed (%s)", type(exc).__name__)
        return JSONResponse({"ok": False}, status_code=503)
    logger.info("[telegram] inbox stored")
    return OK
