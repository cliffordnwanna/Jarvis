from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import get_current_user
from backend.db.postgres import get_supabase
from backend.ownership import ensure_conversation
from uuid import UUID
from livekit.api import AccessToken, VideoGrants
import asyncio
import json
import os
import logging
import uuid

logger = logging.getLogger(__name__)
router = APIRouter()


class VoiceEvent(BaseModel):
    """What the app reports about one voice attempt. Fire and forget: the app ignores the answer."""
    outcome: Literal["listening", "waking_shown", "retry_shown", "failed", "ended"]
    seconds_to_listening: Optional[float] = Field(default=None, ge=0, le=3600)
    reason: Optional[str] = Field(default=None, max_length=120)
    build: Optional[str] = Field(default=None, max_length=40)
    room: Optional[str] = Field(default=None, max_length=120)


@router.post("/event", status_code=202)
async def voice_event(event: VoiceEvent, user_id: str = Depends(get_current_user)):
    from backend.voice import events
    detail = {k: v for k, v in event.model_dump().items() if k not in ("outcome", "room") and v is not None}
    await asyncio.to_thread(events.record, "app", event.outcome, user_id, event.room, detail)
    logger.info("[voice] app event outcome=%s seconds=%s reason=%s build=%s", event.outcome, event.seconds_to_listening, event.reason, event.build)
    return {"status": "accepted"}


@router.post("/webhook")
async def livekit_webhook(request: Request, authorization: Optional[str] = Header(default=None)):
    """LiveKit Cloud webhook (Settings > Webhooks). Public URL: the only credential is the signature, so an unsigned or wrongly signed
    request is refused before anything is read from it."""
    from backend.voice import events
    body = await request.body()
    try:
        parsed = await asyncio.to_thread(events.parse_webhook, body, authorization or "")
    except ValueError:
        raise HTTPException(401, "Invalid webhook signature") from None
    room = parsed.pop("room", None)
    event = parsed.pop("event", "unknown")
    ident = parsed.get("identity") or ""
    try:
        user_id = str(uuid.UUID(ident)) if ident else None      # a user's identity is their id; an agent's is not
    except ValueError:
        user_id = None
    await asyncio.to_thread(events.record, "webhook", event, user_id, room, parsed)
    logger.info("[voice] webhook %s room=%s kind=%s", event, room, parsed.get("kind"))
    return {"status": "ok"}


@router.get("/token")
async def get_livekit_token(
    conversation_id: UUID | None = None,
    noise: Literal["solo", "shared"] | None = None,
    user_id: str = Depends(get_current_user),
):
    """
    Generate a LiveKit room token for the authenticated user.
    Room name is jarvis-{user_id} — unique per user (pre-existing convention,
    unchanged here; LIVEKIT_API_SECRET never leaves the server and token
    minting is auth-gated, so the room name itself is not a secret).

    conversation_id, when supplied by the frontend (its existing
    jarvis_thread_id from Phase 0), is carried in the room metadata so the
    voice worker can persist turns to the SAME conversations/messages rows
    text chat uses -- voice does not get a separate conversation. A
    reconnect that sends the same conversation_id continues that
    conversation rather than starting a new one (per explicit requirement:
    a dropped WebRTC connection is not a new JARVIS conversation).
    When omitted, a fresh conversation_id is generated.
    """
    livekit_api_key = os.getenv("LIVEKIT_API_KEY")
    livekit_api_secret = os.getenv("LIVEKIT_API_SECRET")

    if not livekit_api_key or not livekit_api_secret:
        raise HTTPException(500, "LiveKit not configured")

    from backend.voice import usage
    limit_message = await asyncio.to_thread(usage.check, user_id)
    if limit_message:
        raise HTTPException(429, limit_message)

    db = get_supabase()
    resolved_conversation_id = str(conversation_id or uuid.uuid4())
    ensure_conversation(resolved_conversation_id, user_id, "Voice conversation")
    profile = db.table("users").select("display_name").eq("id", user_id).maybe_single().execute()
    user_name = ((profile.data if profile else None) or {}).get("display_name") or user_id[:8]

    room_name = f"jarvis-{user_id}"

    token = (
        AccessToken(livekit_api_key, livekit_api_secret)
        .with_identity(user_id)
        .with_name(user_name)
        .with_metadata(json.dumps({
            "user_id": user_id,
            "conversation_id": resolved_conversation_id,
            # solo/shared noise preference for this session only; ignored by the worker unless VOICE_NOISE_MODE is on (backend/voice/noise.py)
            **({"noise": noise} if noise else {}),
        }))
        .with_grants(VideoGrants(
            room_join=True,
            room=room_name,
            can_publish=True,
            can_subscribe=True,
        ))
        .to_jwt()
    )

    # Next to the worker's "[voice-boot] job received" line: a token minted with no job received soon after means the worker did not take the dispatch.
    logger.info("[voice] token minted room=%s conversation=%s (a dispatch is created when the user joins)", room_name, resolved_conversation_id)

    return {
        "token": token,
        "room": room_name,
        "url": os.getenv("LIVEKIT_URL"),
        "conversation_id": resolved_conversation_id,
    }
