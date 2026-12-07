"""Per-turn latency record for the voice worker, written to `voice_events` (the worker's own logs vanish when it sleeps).

One row per spoken reply ("worker_turn") and one per session start ("worker_boot"). NUMBERS AND TOOL NAMES ONLY: never a transcript, a tool
argument or a tool result. A failed write is logged by class name and never reaches the call.

Time to first audio (ttfa) is measured from the moment the user stopped speaking to the moment the agent started speaking, the same definition as the
existing `[voice-metrics] time_to_first_audio_ms` log line. The pieces (end-of-utterance wait, model first token, speech first byte) come from the SDK's
own metrics for the same turn; prompt_tokens is what the model was sent, which is what makes a reply slow or fast.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from backend.voice import events

logger = logging.getLogger(__name__)

# Written under source "app" because the table's check constraint allows only 'app' and 'webhook' (migration 009); the event names say who wrote them.
SOURCE = "app"
TURN_EVENT = "worker_turn"
BOOT_EVENT = "worker_boot"


class TurnRecorder:
    """Collects one turn's numbers. The worker feeds it from SDK events; take() returns the finished row's detail and resets for the next turn."""

    def __init__(self) -> None:
        self.user_stopped: Optional[float] = None
        self.turn = 0
        self._reset()

    def _reset(self) -> None:
        self.ttfa_ms: Optional[int] = None
        self.parts: dict = {}
        self.tools: list[dict] = []
        self.filler = False
        self.started = False

    # --- inputs ------------------------------------------------------------------------------------------------------
    def user_speaking(self) -> None:
        self.user_stopped = None

    def user_done(self, ts: float) -> None:
        self.user_stopped = ts

    def agent_speaking(self, ts: float) -> None:
        """First time the agent speaks after the user's turn: that gap is the time to first audio."""
        if self.started:
            return
        self.started = True
        if self.user_stopped is not None:
            self.ttfa_ms = max(0, int((ts - self.user_stopped) * 1000))

    def metric(self, kind: str, m) -> None:
        if kind == "llm_metrics":
            self.parts.update(llm_ttft_ms=int((getattr(m, "ttft", 0) or 0) * 1000), prompt_tokens=getattr(m, "prompt_tokens", None),
                              cached_tokens=getattr(m, "prompt_cached_tokens", None), completion_tokens=getattr(m, "completion_tokens", None))
        elif kind == "tts_metrics":
            self.parts["tts_ttfb_ms"] = int((getattr(m, "ttfb", 0) or 0) * 1000)
        elif kind == "eou_metrics":
            self.parts["eou_ms"] = int((getattr(m, "end_of_utterance_delay", 0) or 0) * 1000)

    def tool(self, name: str, ms: int, outcome: str) -> None:
        self.tools.append({"name": name, "ms": int(ms), "outcome": outcome})

    def used_filler(self) -> None:
        self.filler = True

    # --- output ------------------------------------------------------------------------------------------------------
    def take(self) -> Optional[dict]:
        """The row's detail, or None when nothing was measured (for example a spoken greeting with no user turn)."""
        if self.ttfa_ms is None and not self.parts and not self.tools:
            self._reset()
            return None
        self.turn += 1
        detail = {"turn": self.turn, "ttfa_ms": self.ttfa_ms, **self.parts, "tools": self.tools, "filler": self.filler}
        self._reset()
        return detail


async def write(event: str, user_id: str, room: str, detail: dict) -> None:
    """Off the audio loop (the database client is synchronous). Never raises."""
    try:
        await asyncio.to_thread(events.record, SOURCE, event, user_id, room, detail)
    except Exception as exc:
        logger.warning("[voice-events] worker row not written (%s)", type(exc).__name__)
