"""Durable record of voice sessions, because neither the worker (asleep = no logs) nor Vercel (hours of retention) keeps history.

Two writers, one table (`voice_events`, migration 009):
  * the app reports how a session went (listening reached, "Waking up" shown, retry shown, seconds to listening, failure reason, build id);
  * LiveKit Cloud sends signed webhooks (room_started, participant_joined / left, participant_connection_aborted): a user joined and no
    agent ever did is visible there. Webhooks carry no agent or dispatch events, and delivery is retried a few times then dropped: strong
    evidence, not a perfect record. Never store transcripts, tokens or room metadata here.
Writes never raise into the caller: a missing table or a database error is logged by class name only.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)

APP_OUTCOMES = ("listening", "waking_shown", "retry_shown", "failed", "ended")
_KIND_NAMES = {0: "standard", 1: "ingress", 2: "egress", 3: "sip", 4: "agent", 7: "connector", 8: "bridge"}


def _clip(value: Any, n: int) -> Optional[str]:
    return None if value is None else str(value)[:n]


def record(source: str, event: str, user_id: Optional[str] = None, room: Optional[str] = None, detail: Optional[dict] = None) -> bool:
    """Insert one row. Returns False (and logs the exception class) if it could not be written."""
    try:
        from backend.db.postgres import get_supabase
        get_supabase().table("voice_events").insert({
            "source": source, "event": event, "user_id": user_id, "room": _clip(room, 120), "detail": detail or {},
        }).execute()
        return True
    except Exception as exc:
        logger.warning("[voice-events] not recorded (%s)", type(exc).__name__)
        return False


def participant_kind_name(kind: int) -> str:
    return _KIND_NAMES.get(int(kind), f"kind_{int(kind)}")


def parse_webhook(body: bytes, authorization: str) -> dict:
    """Verify the signature (JWT in Authorization with the SHA-256 of the body) and return the fields worth keeping.
    Raises ValueError if the request is not from LiveKit Cloud with our API key."""
    from livekit import api
    key, secret = os.getenv("LIVEKIT_API_KEY"), os.getenv("LIVEKIT_API_SECRET")
    if not key or not secret:
        raise ValueError("LiveKit is not configured")
    try:
        event = api.WebhookReceiver(api.TokenVerifier(key, secret)).receive(body.decode("utf-8"), authorization or "")
    except Exception as exc:
        raise ValueError(f"invalid webhook ({type(exc).__name__})") from None
    out: dict[str, Any] = {"event": event.event, "event_id": event.id, "created_at": event.created_at,
                           "room": event.room.name if event.HasField("room") else None}
    if event.HasField("participant"):
        p = event.participant
        out.update({"identity": _clip(p.identity, 80), "kind": participant_kind_name(p.kind), "joined_at": p.joined_at,
                    "disconnect_reason": int(p.disconnect_reason) if p.disconnect_reason else None})
    return out
