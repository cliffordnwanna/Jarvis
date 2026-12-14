"""Telegram Bot API implementation of the channel interface. Off unless TELEGRAM_ENABLED=1 and TELEGRAM_BOT_TOKEN is set (backend/channels/__init__).

Bot messages pass through Telegram's servers and are not end-to-end encrypted; the owner chose to receive full answers anyway
(docs/PROACTIVE_PLAN.md, 2026-12-14). The bot token is part of every API URL, so a log filter removes it from
httpx's request lines; failures are reported as Telegram's numeric error_code (or the exception class), never the response text.
"""
from __future__ import annotations

import logging
import os

import httpx

from backend.channels.base import Channel, Inbound, SendResult

logger = logging.getLogger(__name__)

API = "https://api.telegram.org"
MAX_TEXT = 4096          # Telegram's limit for one message
TIMEOUT_S = 10.0


class _HideBotToken(logging.Filter):
    """httpx logs 'HTTP Request: POST https://api.telegram.org/bot<token>/sendMessage ...' at INFO. Drop the token, keep the line."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        if "api.telegram.org/bot" in message:
            import re
            record.msg = re.sub(r"(api\.telegram\.org/bot)[^/\s\"]+", r"\1<hidden>", message)
            record.args = None
        return True


_filter = _HideBotToken()
for _name in ("httpx", "httpcore"):
    if not any(isinstance(f, _HideBotToken) for f in logging.getLogger(_name).filters):
        logging.getLogger(_name).addFilter(_filter)


class TelegramChannel(Channel):
    name = "telegram"
    link_table = "telegram_links"
    start_hint_text = "Send the code shown in JARVIS Settings → Notifications → Telegram."

    def __init__(self, token: str | None = None, client: httpx.AsyncClient | None = None):
        from backend.channels import env_value
        self._token = token.strip().lstrip("﻿").strip() if token is not None else env_value("TELEGRAM_BOT_TOKEN")
        self._client = client

    async def send(self, address: str, text: str) -> SendResult:
        try:
            chat_id = int(address)
        except (TypeError, ValueError):
            return SendResult(False, "bad_address")
        body = {"chat_id": chat_id, "text": (text or "")[:MAX_TEXT], "disable_web_page_preview": True}
        try:
            if self._client is not None:
                r = await self._client.post(f"{API}/bot{self._token}/sendMessage", json=body, timeout=TIMEOUT_S)
            else:
                async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
                    r = await client.post(f"{API}/bot{self._token}/sendMessage", json=body)
        except Exception as exc:
            logger.warning("[telegram] send failed (%s)", type(exc).__name__)
            return SendResult(False, type(exc).__name__)
        try:
            data = r.json()
        except ValueError:
            data = {}
        if r.status_code == 200 and data.get("ok") is True:
            return SendResult(True)
        code = str(data.get("error_code") or r.status_code)
        logger.warning("[telegram] send refused (%s)", code)
        return SendResult(False, code)

    async def show_typing(self, address: str) -> None:
        """sendChatAction "typing" (Telegram shows it for about 5 seconds). Best effort: any failure is logged by class and ignored."""
        try:
            body = {"chat_id": int(address), "action": "typing"}
            if self._client is not None:
                await self._client.post(f"{API}/bot{self._token}/sendChatAction", json=body, timeout=TIMEOUT_S)
            else:
                async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
                    await client.post(f"{API}/bot{self._token}/sendChatAction", json=body)
        except Exception as exc:
            logger.info("[telegram] typing not shown (%s)", type(exc).__name__)

    def receive(self, payload: dict) -> Inbound | None:
        if not isinstance(payload, dict) or not isinstance(payload.get("update_id"), int):
            return None
        message = payload.get("message")
        if not isinstance(message, dict):
            return None                                    # edits, channel posts, callbacks: not handled in Stage 1
        chat = message.get("chat") or {}
        if chat.get("type") != "private" or not isinstance(chat.get("id"), int):
            return None                                    # groups and channels never
        address = str(chat["id"])
        text = message.get("text")
        if isinstance(text, str):
            return Inbound(payload["update_id"], address, text)
        if any(isinstance(message.get(k), dict) for k in ("voice", "audio", "video_note")):
            return Inbound(payload["update_id"], address, "", "voice")
        document = message.get("document")
        if isinstance(message.get("photo"), list) or (isinstance(document, dict) and str(document.get("mime_type") or "").startswith("image/")):
            return Inbound(payload["update_id"], address, "", "photo")
        return None                                        # stickers, files, contacts...: not handled
