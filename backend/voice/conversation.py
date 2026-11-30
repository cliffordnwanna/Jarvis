"""Voice uses the same owned conversation and turn-write boundaries as text."""
import asyncio
import json

from fastapi import HTTPException
from backend.ownership import ensure_conversation, persist_turn, recent_turns, record_uuid, require_owned_record


def validate_voice_identity(room_name: str, participant_identity: str, metadata_text: str) -> tuple[str, str]:
    user_id = record_uuid(participant_identity)
    try:
        metadata = json.loads(metadata_text)
    except (TypeError, ValueError):
        raise HTTPException(403, "Invalid voice session") from None
    if not isinstance(metadata, dict) or metadata.get("user_id") != user_id or room_name != f"jarvis-{user_id}":
        raise HTTPException(403, "Invalid voice session")
    conversation_id = record_uuid(metadata.get("conversation_id"))
    require_owned_record("conversations", conversation_id, user_id)
    return user_id, conversation_id


async def get_or_create_voice_conversation(conversation_id: str, user_id: str) -> bool:
    return ensure_conversation(conversation_id, user_id, "Voice conversation")


async def persist_voice_turn(conversation_id: str, user_id: str, role: str, content: str) -> None:
    # persist_turn uses the synchronous Supabase client: keep it off the audio event loop.
    await asyncio.to_thread(persist_turn, conversation_id, user_id, role, content, "voice")


async def load_voice_history(conversation_id: str, user_id: str, limit: int | None = None) -> list[dict]:
    """Earlier turns of this conversation (text and voice), oldest first, so a voice session continues a text chat
    instead of starting blind. VOICE_HISTORY_TURNS (default 12; 0 = off) sets how many."""
    import os
    n = limit if limit is not None else int(os.getenv("VOICE_HISTORY_TURNS", "12") or 0)
    if n <= 0:
        return []
    return await asyncio.to_thread(recent_turns, conversation_id, user_id, n)
