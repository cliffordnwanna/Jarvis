"""Per-turn tool selection for voice: send the model only the tool descriptions this turn can plausibly need.

Voice sent about 10,000 prompt tokens every turn, about 7,000 of them the descriptions of all 26-32 tools; a question like "what is 240 times 17"
needs two. Chat already avoids this with backend/tools/registry.py (the same chooser, behind the same switch JARVIS_TOOL_REGISTRY=1). Voice reuses it.

Safe by construction, the same way as chat:
  * Every tool stays REGISTERED; only the schemas shown to the model on a turn change, so a call is always executable.
  * Off unless registry.enabled(); any failure or a very short message means "show everything".
  * A rescue tool, request_more_tools, is shown with a subset: if the model finds nothing suitable it calls it and sees every tool for the rest of the turn.
"""
from __future__ import annotations

import logging
from typing import Optional

from livekit.agents.llm import function_tool

logger = logging.getLogger(__name__)

RESCUE_NAME = "request_more_tools"


class ToolSelection:
    """Which tool names the model is shown on the current turn. shown=None means all of them."""

    def __init__(self, registered: frozenset[str]):
        self.registered = registered
        self.shown: Optional[frozenset[str]] = None
        self.rescued = False

    def new_turn(self, names: list[str]) -> None:
        """names = the chooser's answer ([] = no opinion = show all). Names that voice does not register are ignored."""
        self.rescued = False
        chosen = frozenset(n for n in names if n in self.registered)
        self.shown = chosen or None

    def rescue(self) -> None:
        self.rescued = True

    def visible(self, tools: list) -> list:
        """The tools to send the model now, in their original order. The rescue tool is offered only while a subset is shown."""
        if self.shown is None or self.rescued:
            return [t for t in tools if _name(t) != RESCUE_NAME]
        return [t for t in tools if _name(t) in self.shown or _name(t) == RESCUE_NAME]


def _name(tool) -> str:
    return getattr(tool, "id", None) or getattr(getattr(tool, "info", None), "name", "") or getattr(tool, "name", "")


def rescue_tool(selection: ToolSelection):
    async def handler(raw_arguments: dict):
        selection.rescue()
        logger.info("[registry] voice rescue: the model asked for the full tool set")
        return "All tools are now available. Continue with the request."

    return function_tool(handler, raw_schema={
        "name": RESCUE_NAME,
        "description": "Call this only if none of the tools you can see can do what the user asked. All tools are then available on your next step.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": []},
    })


async def choose(text: str) -> list[str]:
    """The chooser's tool names for this message ([] on any problem or when the switch is off)."""
    from backend.tools import registry
    if not registry.enabled():
        return []
    try:
        return await registry.select_tool_names(text)
    except Exception:
        logger.exception("[registry] voice selection failed; showing every tool")
        return []
