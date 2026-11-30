"""Per-turn memory retrieval for voice, run after the user's turn ends and before the model answers.

The voice system prompt is built when the session starts, before anyone has spoken, so retrieval cannot live there.
`retrieve_for_turn` is called from Agent.on_user_turn_completed with the finished utterance.

Config (environment, nothing hardcoded in logic):
  VOICE_PERTURN_RETRIEVAL      default 1; 0 turns the whole step off
  VOICE_RETRIEVAL_BUDGET_MS    default 300; on timeout the turn proceeds WITHOUT facts (the model still has its memory tools)
  VOICE_RETRIEVAL_MIN_WORDS    default 3; shorter utterances ("yes", "thanks", "hello there") are skipped. Shape only: no phrase list
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def enabled() -> bool:
    return os.getenv("VOICE_PERTURN_RETRIEVAL", "1").strip() != "0"


def budget_ms() -> int:
    return int(os.getenv("VOICE_RETRIEVAL_BUDGET_MS", "300") or 300)


def should_skip(text: str) -> bool:
    words = _WORD.findall(text or "")
    return len(words) < int(os.getenv("VOICE_RETRIEVAL_MIN_WORDS", "3") or 3)


async def retrieve_for_turn(text: str, user_id: str,
                            builder: Callable[[str, str], Awaitable[str]] | None = None) -> tuple[str, str, int]:
    """Returns (block, status, ms). status is one of: off, skipped, used, empty, timeout, error.
    Never raises and never waits longer than the budget."""
    if not enabled():
        return "", "off", 0
    if should_skip(text):
        return "", "skipped", 0
    if builder is None:
        from backend.memory.preretrieve import build_block
        builder = build_block
    started = time.perf_counter()
    try:
        block = await asyncio.wait_for(builder(text, user_id), timeout=budget_ms() / 1000)
        status = "used" if block else "empty"
    except asyncio.TimeoutError:
        block, status = "", "timeout"
    except Exception as exc:
        logger.error("[voice-metrics] retrieval failed (%s)", type(exc).__name__)
        block, status = "", "error"
    ms = int((time.perf_counter() - started) * 1000)
    logger.info("[voice-metrics] retrieval status=%s ms=%d budget_ms=%d chars=%d", status, ms, budget_ms(), len(block))
    return block, status, ms
