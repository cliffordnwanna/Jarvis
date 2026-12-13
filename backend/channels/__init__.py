"""Messaging channels (docs/PROACTIVE_PLAN.md, Stage 1). TELEGRAM_ENABLED=0 by default; =1 needs TELEGRAM_BOT_TOKEN, and NOTIFY_DB_KEYS=1 (migration 010) for anything to be queued."""
from __future__ import annotations

import os

from backend.channels.base import Channel


def get_channel() -> Channel | None:
    """The enabled channel, or None (the default): nothing is sent anywhere and notify() writes the app nudge only."""
    if os.getenv("TELEGRAM_ENABLED", "0").strip() != "1":
        return None
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return None
    from backend.channels.telegram import TelegramChannel
    return TelegramChannel(token=token)
