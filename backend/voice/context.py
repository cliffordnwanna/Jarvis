"""
Builds the system prompt for voice interactions.

Reuses BASE_SYSTEM_PROMPT and the real memory/relationship rules from
backend/agent.py rather than recreating them -- per explicit instruction,
voice must not get a separate interpretation of the memory rules.

Does not call build_context() from backend/context/builder.py directly:
that function is written for the request-scoped text /agent endpoint (it
takes conversation_id, world_state, profile_text, world_state_text as
pre-formatted strings assembled by main.py's per-request logic) and would
need that same request-shaped data reconstructed here for no benefit --
the memory CONTENT it assembles (Mem0 recall + memory index) is pulled in
directly below instead, via the same underlying functions build_context()
itself calls, so the memory rules and content are identical either way.
This is documented here as a deliberate difference, not a silent gap,
per Correction 9.
"""
from __future__ import annotations

import asyncio

from backend.agent import BASE_SYSTEM_PROMPT
from backend.memory.mem0_client import recall as mem0_recall
from backend.memory.memory_files import get_memory_index
from backend.db.postgres import get_supabase


async def shared_context_texts(user_id: str) -> tuple[str, str] | None:
    """Name / home / work / date / time / location / weather, from the same formatter text uses.
    None when VOICE_SHARED_CONTEXT=0 (rollback) or on failure; the caller then keeps the old minimal header."""
    import os
    if os.getenv("VOICE_SHARED_CONTEXT", "1").strip() == "0":
        return None
    try:
        from backend.context.turn_prompt import fetch_profile, fetch_world_state, format_turn_texts
        profile, world_state = await asyncio.gather(fetch_profile(user_id), fetch_world_state(user_id))
        profile_text, world_text = format_turn_texts(user_id, world_state, profile, None)
        return profile_text or "", world_text or ""
    except Exception as e:
        print(f"[voice context] shared context error (non-fatal): {e}")
        return None


async def build_voice_system_prompt(user_id: str, current_message: str = "", shared: tuple[str, str] | None = None,
                                    tool_names=None) -> str:
    """
    Assemble the system prompt for voice. Same base instructions and memory
    rules as text, plus a voice-specific response-style addendum appended
    (never replacing) the base prompt. `shared` = shared_context_texts() output.
    `tool_names` = the tools this session registered (voice_tool_names()): the "what you can do" section is generated from them, and the
    base prompt's fixed capability paragraph is dropped. None keeps the base prompt as it was.
    """
    if shared:
        prompt = shared[0] + "\n" + shared[1] + "\n"
    else:
        prompt = f"USER ID (use this exact UUID for ALL tool calls that need user_id): {user_id}\n\n"
    if tool_names is None:
        prompt += BASE_SYSTEM_PROMPT
    else:
        from backend.voice.honesty import with_session_capabilities
        prompt += with_session_capabilities(BASE_SYSTEM_PROMPT, tool_names)

    # Same memory content as text's Layer 5: Mem0 semantic recall + the
    # structured memory file index. The agent decides whether to call
    # read_memory_file_tool from the index, exactly as in text.
    try:
        memory_index = await asyncio.to_thread(get_memory_index, user_id)  # sync Supabase call: off the audio loop
    except Exception as e:
        print(f"[voice context] memory index error (non-fatal): {e}")
        memory_index = ""
    if memory_index:
        prompt += f"\n\n{memory_index}"

    if current_message:
        try:
            mem0_text = await mem0_recall(current_message, user_id=user_id)
        except Exception as e:
            print(f"[voice context] mem0 recall error (non-fatal): {e}")
            mem0_text = ""
        if mem0_text:
            prompt += f"\n\n## SUPPORTING SEMANTIC MEMORY\n{mem0_text}"

    # Voice-specific style guidance -- appended, not replacing base prompt.
    prompt += """

## Voice response style
You are responding via voice. Adjust accordingly:
- Be concise. Long responses are hard to listen to.
- Never read markdown. No headers, bullets, or code blocks aloud.
- Instead of "## Employment:" say "You work at..."
- Natural spoken language only.
- If you need to use a memory tool, do so silently and speak the result.
"""
    return prompt
