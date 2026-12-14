"""
Adapts existing LangChain tools for use in the LiveKit Agents SDK voice
agent. Imports the SAME underlying tool objects as backend/agent.py -- no
duplication, no reimplementation. Only the calling convention differs:
LangGraph invokes LangChain @tool objects directly; the LiveKit Agents SDK
wants plain async functions wrapped with @function_tool.

Identity safety: several of these LangChain tools declare `user_id` as a
field in their own args_schema. For voice, every wrapped tool here
OVERRIDES whatever user_id argument the LLM supplies with the real
authenticated user_id captured from the LiveKit room's token at session
start -- the LLM never controls which user's data a tool call touches.

Text now has an equivalent (but differently-mechanized) guarantee: the
same tools' user_id parameters are annotated
Annotated[str, InjectedState("user_id")] (backend/agent.py's JarvisState
carries user_id, set from main.py's authenticated get_current_user()), so
LangGraph's ToolNode fills the value from graph state rather than the
LLM's tool-call arguments -- confirmed via a live test where the LLM's
tool call had args={} and the tool still received the real injected
value. Both paths now enforce this server-side; neither trusts an
LLM-supplied user_id. (Fixed during the UUID/isolation audit -- previously
only voice had this guarantee.)
"""
from __future__ import annotations
import asyncio
import logging
import time
from typing import Callable

from livekit.agents.llm import function_tool

logger = logging.getLogger(__name__)

# Single source of truth: the exact same list object backend/agent.py's
# build_graph() uses. Importing it directly (rather than re-listing every
# tool here) means a tool added to ALL_TOOLS in agent.py is automatically
# available in voice too -- no second place to remember to update, and no
# way for the two tool sets to silently drift apart. See TOOLS.md.
from backend.agent import ALL_TOOLS


def _is_destructive_goal_action(tool_name: str, args: dict) -> bool:
    """
    The one write excluded from voice: manage_goal's delete action. A
    delete has no undo and no visual confirmation step in voice-only
    interaction, unlike every other tool here (additive, or in-place
    updates that preserve history in text, like update_memory_file_tool).
    """
    return tool_name == "manage_goal" and args.get("action") == "delete"


# No voice tool may keep the caller waiting longer than this, whatever the tool or the network does.
TOOL_TIMEOUT_S = 20.0
# After this long a running tool triggers one short spoken line ("One moment.").
FILLER_AFTER_S = 1.5


def _build_voice_tool(tool, authenticated_user_id: str, observer=None) -> Callable:
    """
    Wrap one LangChain tool as a LiveKit @function_tool. The wrapper's own
    signature is built from the tool's real args_schema (Pydantic v2
    model_json_schema()), minus user_id -- removed from what the LLM sees
    entirely, since user_id is never a value the model should be choosing.
    The real, authenticated user_id is injected server-side on every call.
    """
    fields = getattr(tool.args_schema, "model_fields", {}) if tool.args_schema is not None else {}
    has_user_id_field = "user_id" in fields
    has_state_field = "state" in fields          # InjectedState (whole state): voice supplies only its channel

    # Confirmed via direct source inspection (livekit.agents.beta.toolsets
    # .tool_search's real _handle_search method) that a @function_tool(
    # raw_schema=...) handler takes ONE positional dict argument
    # (raw_arguments), not **kwargs -- an earlier draft of this file
    # assumed **kwargs, which is wrong for this calling convention.
    async def handler(raw_arguments: dict):
        kwargs = dict(raw_arguments)
        if has_user_id_field:
            kwargs["user_id"] = authenticated_user_id
        if has_state_field:
            kwargs["state"] = {"channel": "voice"}

        if _is_destructive_goal_action(tool.name, kwargs):
            return (
                "I can't delete goals through voice yet -- "
                "please do that from the app for now."
            )

        started = time.perf_counter()

        def elapsed_ms() -> int:
            return int((time.perf_counter() - started) * 1000)

        def report(outcome: str) -> None:
            if observer is not None:
                try:
                    observer.tool_done(tool.name, elapsed_ms(), outcome)
                except Exception:
                    logger.exception("[voice-metrics] tool observer failed")

        call = asyncio.ensure_future(tool.ainvoke(kwargs))
        try:
            # A tool that is still running after FILLER_AFTER_S gets a short spoken line, so silence never reads as failure; fast tools stay silent.
            done, _pending = await asyncio.wait({call}, timeout=FILLER_AFTER_S)
            if not done and observer is not None:
                try:
                    observer.tool_slow(tool.name)
                except Exception:
                    logger.exception("[voice-metrics] tool filler failed")
            result = await asyncio.wait_for(call, timeout=max(0.1, TOOL_TIMEOUT_S - FILLER_AFTER_S))
            # Name and timing only: arguments and results are never logged (Phase 1).
            logger.info("[voice-metrics] tool=%s ok ms=%d", tool.name, elapsed_ms())
            report("ok")
            return result
        except asyncio.CancelledError:
            call.cancel()                       # the caller interrupted: do not leave the tool running unseen
            raise
        except asyncio.TimeoutError:
            logger.error("Voice tool %s timed out after %d ms", tool.name, elapsed_ms())
            report("timeout")
            return "That took too long and was not completed. Tell the user it timed out. Do not report success."
        except Exception as e:
            logger.error("Voice tool %s failed (%s) after %d ms", tool.name, type(e).__name__, elapsed_ms())
            report("error")
            return "Tool operation failed. Do not report success."

    handler.__name__ = tool.name
    handler.__doc__ = tool.description

    # Build the raw JSON schema the LLM is actually shown, with user_id
    # stripped -- the LLM is never given the option to supply it.
    if tool.args_schema:
        full_schema = tool.args_schema.model_json_schema() if hasattr(tool.args_schema, "model_json_schema") else dict(tool.args_schema)
        # Graph-injected state (user_id, the turn's messages, the whole state) is never something the voice model should be offered.
        hidden = {"user_id", "messages", "state"}
        properties = {k: v for k, v in full_schema.get("properties", {}).items() if k not in hidden}
        required = [r for r in full_schema.get("required", []) if r not in hidden]
    else:
        properties, required = {}, []

    raw_schema = {
        "name": tool.name,
        "description": tool.description,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
    }

    return function_tool(handler, raw_schema=raw_schema)


def get_voice_tools(authenticated_user_id: str, observer=None) -> list:
    """
    Return every tool as a LiveKit function_tool, bound to one session's
    authenticated user_id. Called once per voice session (not shared
    across sessions/users), so each session's tools are scoped to exactly
    the user who authenticated for that LiveKit room token.
    `observer` (optional) has tool_slow(name) and tool_done(name, ms, outcome); the worker uses it for the spoken filler and the per-turn record.
    """
    return [_build_voice_tool(t, authenticated_user_id, observer) for t in ALL_TOOLS if t.name not in VOICE_EXCLUDED]


def voice_tool_names() -> list[str]:
    """The names of the tools a voice session registers, in registry order. The session prompt's "what you can do" text is generated from
    exactly this list, so what the agent says it can do can never differ from what it can call."""
    return [t.name for t in ALL_TOOLS if t.name not in VOICE_EXCLUDED]


# Voice gets every chat tool except these: calendar writes need a confirmation step that a voice-only conversation cannot show yet
# (Batch 6 adds a spoken read-back), an email compose link is useless without a screen, and Drive v2's file-creating tools need a preview
# the owner can read. portfolio_read and the Google READ tools (gmail_search, gmail_read, calendar_list, drive_search, drive_read and
# Drive v2's drive_list_folder, drive_recent) are in voice. A test fails if this set changes.
VOICE_EXCLUDED = {"calendar_create_event", "calendar_update_event", "gmail_compose_link",
                  "drive_create_doc", "drive_create_sheet", "drive_append_sheet",
                  # Notion writes join voice with the spoken read-back (Batch 6); the notes READ tools are in voice now.
                  "notes_add", "notes_append", "notion-create-pages", "notion-update-page", "notion-create-comment"}
