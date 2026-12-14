"""Messaging channels (docs/PROACTIVE_PLAN.md, Stage 1). TELEGRAM_ENABLED=0 by default; =1 needs TELEGRAM_BOT_TOKEN, and NOTIFY_DB_KEYS=1 (migration 010) for anything to be queued."""
from __future__ import annotations

import os

from backend.channels.base import Channel


def env_value(name: str, default: str = "") -> str:
    """An environment value without surrounding whitespace or a leading UTF-8 byte-order mark (U+FEFF). Windows PowerShell 5.1 put a BOM in
    front of every value deploy/telegram/setup-telegram.ps1 piped into `vercel env add`, which silently broke the webhook-secret compare;
    Python's str.strip() does not remove U+FEFF."""
    return (os.getenv(name) or default).strip().lstrip("﻿").strip()


def get_channel() -> Channel | None:
    """The enabled channel, or None (the default): nothing is sent anywhere and notify() writes the app nudge only."""
    if env_value("TELEGRAM_ENABLED", "0") != "1":
        return None
    token = env_value("TELEGRAM_BOT_TOKEN")
    if not token:
        return None
    from backend.channels.telegram import TelegramChannel
    return TelegramChannel(token=token)
