"""Flag, budgets, models and prices for deep research. Every limit is an env var so a run can be tightened without a deploy of code."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass

from backend.models import BACKGROUND_MODEL, CHAT_MODEL


def enabled() -> bool:
    return os.getenv("JARVIS_RESEARCH", "").strip().lower() in ("1", "true", "on", "yes")


def _int(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, "") or default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(name, "") or default))
    except ValueError:
        return default


# Models: planning and the memory gate are small; extraction, verification and the final answer use the chat model by default.
# JARVIS_RESEARCH_MODEL can point synthesis at a stronger model (the account's API lists gpt-5.4 / gpt-5.5; see docs/RESEARCH_PHASE1.md).
PLAN_MODEL = os.getenv("JARVIS_RESEARCH_PLAN_MODEL") or BACKGROUND_MODEL
READ_MODEL = os.getenv("JARVIS_RESEARCH_READ_MODEL") or CHAT_MODEL        # extract + verify
ANSWER_MODEL = os.getenv("JARVIS_RESEARCH_MODEL") or CHAT_MODEL

# USD per 1M tokens: (input, cached input, output). Published OpenAI prices as found on 2026-12-02 (docs/RESEARCH_PHASE1.md).
PRICES = {
    "gpt-5.4-nano": (0.20, 0.02, 1.25),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
    "gpt-5.4": (2.50, 0.25, 15.00),
    "gpt-5.5": (5.00, 0.50, 30.00),
}
TAVILY_USD_PER_SEARCH = 0.008     # basic search = 1 credit at pay-as-you-go $0.008; the free tier makes it $0 until 1,000 a month


# Hard limits for ONE outside call, so a slow site or a stalled API cannot hold the whole run past its time budget.
CALL_TIMEOUT = {"search": _float("RESEARCH_SEARCH_TIMEOUT", 15.0), "fetch": _float("RESEARCH_FETCH_TIMEOUT", 15.0), "llm": _float("RESEARCH_LLM_TIMEOUT", 40.0)}


@dataclass(frozen=True)
class Budget:
    max_searches: int
    max_fetches: int
    max_llm_calls: int
    max_usd: float
    max_seconds: float
    max_rounds: int       # plan -> search -> fetch -> extract -> verify passes


def budget() -> Budget:
    return Budget(
        max_searches=_int("RESEARCH_MAX_SEARCHES", 3),
        max_fetches=_int("RESEARCH_MAX_FETCHES", 6),
        max_llm_calls=_int("RESEARCH_MAX_LLM_CALLS", 10),
        max_usd=_float("RESEARCH_MAX_USD", 0.05),
        max_seconds=_float("RESEARCH_MAX_SECONDS", 45.0),
        max_rounds=_int("RESEARCH_MAX_ROUNDS", 2),
    )


def price_of(model: str, usage) -> float:
    """Dollar cost of one chat-completions usage object."""
    pi, pc, po = PRICES.get(model) or PRICES.get(CHAT_MODEL) or PRICES["gpt-5.4-mini"]
    prompt = getattr(usage, "prompt_tokens", 0) or 0
    cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0
    out = getattr(usage, "completion_tokens", 0) or 0
    return ((prompt - cached) * pi + cached * pc + out * po) / 1e6


def now() -> float:
    return time.monotonic()
