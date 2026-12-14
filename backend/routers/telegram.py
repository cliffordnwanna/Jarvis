"""/telegram (docs/PROACTIVE_PLAN.md, Stage 1). All 404 / inert unless TELEGRAM_ENABLED=1 with a bot token (which needs migration 010).

  GET    /telegram/link      Settings: {linked, linked_at, bot_username}; the chat id never leaves the server
  POST   /telegram/link      Settings: a one-time code (10 minutes) and the t.me deep link that sends "/start <code>"; 429 when rate-limited
  DELETE /telegram/link      Settings: unlink
  POST   /telegram/webhook   Telegram only. Public by necessity (Telegram sends no user JWT): accepted only with the
                             X-Telegram-Bot-Api-Secret-Token header matching TELEGRAM_WEBHOOK_SECRET (>= 24 chars, constant-time compare).
                             Every text message goes to linking: the code (bare or "/start <code>") links, a bare "/start" gets one
                             hint per chat per hour; everything else, and every error, is ignored. No message text is logged. Always 200, so
                             Telegram never retries into a loop. Stage 2 replaces the in-request handling with the durable inbox.
"""
from __future__ import annotations

import hmac
import logging
import os

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from backend.auth import get_current_user
from backend.channels import get_channel, linking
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
    name = (os.getenv("TELEGRAM_BOT_USERNAME") or "").strip().lstrip("@")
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
    expected = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    if len(expected) < 24:
        return False
    return hmac.compare_digest((supplied or "").encode(), expected.encode())


@router.post("/webhook")
async def webhook(request: Request, x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    try:
        channel = get_channel()
        if channel is None or not _secret_ok(x_telegram_bot_api_secret_token):
            return OK
        try:
            payload = await request.json()
        except Exception:
            return OK
        if not isinstance(payload, dict):
            return OK
        # Every text message goes to linking, which decides: a code (bare or after /start) links, a bare /start gets one hint,
        # anything else is ignored. Settings tells people to send the code, so a bare code must reach it. Stage 2 handles conversation.
        result = await linking.handle_inbound(channel, payload, db=get_supabase())
        if result.outcome == "linked":
            logger.info("[telegram] chat linked")
    except Exception as exc:
        logger.error("[telegram] webhook update ignored (%s)", type(exc).__name__)
    return OK
