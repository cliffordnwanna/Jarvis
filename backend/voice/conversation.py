"""Voice uses the same owned conversation and turn-write boundaries as text."""
import asyncio
import json
import re

from fastapi import HTTPException
from backend.ownership import ensure_conversation, persist_turn, recent_turns, record_uuid, require_owned_record


def room_belongs_to(room_name: str, user_id: str) -> bool:
    """A user's room is `jarvis-<user id>` (older tokens) or `jarvis-<user id>-<8 hex>` (one room per attempt, so a retry gets a fresh
    dispatch instead of landing in a room whose dispatch already found no worker). Nothing else is accepted."""
    return bool(re.fullmatch(rf"jarvis-{re.escape(user_id)}(?:-[0-9a-f]{{8}})?", room_name or ""))


def validate_voice_identity(room_name: str, participant_identity: str, metadata_text: str) -> tuple[str, str]:
    user_id = record_uuid(participant_identity)
    try:
        metadata = json.loads(metadata_text)
    except (TypeError, ValueError):
        raise HTTPException(403, "Invalid voice session") from None
    if not isinstance(metadata, dict) or metadata.get("user_id") != user_id or not room_belongs_to(room_name, user_id):
        raise HTTPException(403, "Invalid voice session")
    conversation_id = record_uuid(metadata.get("conversation_id"))
    require_owned_record("conversations", conversation_id, user_id)
    return user_id, conversation_id


async def get_or_create_voice_conversation(conversation_id: str, user_id: str) -> bool:
    return ensure_conversation(conversation_id, user_id, "Voice conversation")


async def persist_voice_turn(conversation_id: str, user_id: str, role: str, content: str, session: str | None = None, elapsed_s: float | None = None) -> None:
    # persist_turn uses the synchronous Supabase client: keep it off the audio event loop.
    # session/elapsed_s feed the daily voice-minute cap (backend/voice/usage.py).
    extra = {"voice": {"session": session, "s": round(elapsed_s or 0, 1)}} if session else None
    await asyncio.to_thread(persist_turn, conversation_id, user_id, role, content, "voice", extra_meta=extra)


def _est_tokens(text: str) -> int:
    return max(1, len(text) // 4)  # rough (about 4 characters per token); this is a guard rail, not billing


def trim_to_token_budget(turns: list[dict], max_tokens: int) -> list[dict]:
    """Keep the NEWEST turns that fit max_tokens (a single over-long turn is shortened, never dropped silently
    to nothing). Returns oldest-first. max_tokens <= 0 means no history."""
    if max_tokens <= 0:
        return []
    kept, used = [], 0
    for turn in reversed(turns):
        cost = _est_tokens(turn["content"])
        if used + cost > max_tokens:
            room = max_tokens - used
            if not kept and room > 20:        # even the newest turn is too long: keep its tail end that fits
                kept.append({**turn, "content": turn["content"][-room * 4:]})
            break
        kept.append(turn)
        used += cost
    return list(reversed(kept))


async def load_voice_history(conversation_id: str, user_id: str, limit: int | None = None) -> list[dict]:
    """Earlier turns of this conversation (text and voice), oldest first, so a voice session continues a text chat
    instead of starting blind. Bounded two ways: VOICE_HISTORY_TURNS (default 12; 0 = off) and
    VOICE_HISTORY_MAX_TOKENS (default 1500), so long replies cannot quietly grow every later model call."""
    import os
    n = limit if limit is not None else int(os.getenv("VOICE_HISTORY_TURNS", "12") or 0)
    if n <= 0:
        return []
    turns = await asyncio.to_thread(recent_turns, conversation_id, user_id, n)
    return trim_to_token_budget(turns, int(os.getenv("VOICE_HISTORY_MAX_TOKENS", "1500") or 0))
