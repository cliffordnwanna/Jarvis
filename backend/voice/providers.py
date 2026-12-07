"""Speech-to-text and model providers for the voice worker, each with an automatic backup.

STT   Deepgram (nova-3, English, interim results) first; OpenAI streaming transcription takes over if Deepgram fails mid-call.
      The adapter reports only the capabilities ALL its members share: interim results stay on (OpenAI's realtime mode streams them); the only
      thing lost is the speaker label, which is logged and never acted on.
LLM   OpenAI (CHAT_MODEL) alone, unless BOTH GEMINI_API_KEY and GEMINI_MODEL are set as worker secrets, in which case a paid-tier Gemini model
      (through Google's OpenAI-compatible endpoint, no extra package) is the backup. Off by default: a backup model that answers without calling
      its tools brings back the "I checked" bug, so it must pass the frozen eval and the voice honesty checks BEFORE its secrets are added.
TTS   No backup yet: OpenAI's TTS models are listed for shutdown on 2027-01-06 and a lasting backup needs a second provider's key.
"""
from __future__ import annotations

import logging
import os

from livekit.agents import llm as lk_llm
from livekit.agents import stt as lk_stt
from livekit.plugins import deepgram, openai

from backend.models import CHAT_MODEL

logger = logging.getLogger(__name__)

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


def build_stt(vad=None):
    primary = deepgram.STT(
        model="nova-3",
        # "multi" (code-switching) misdetected a short first utterance as Turkish and the agent answered in Turkish (2026-11-30 session). Pin English.
        language="en",
        interim_results=True,
        enable_diarization=True,
        api_key=os.getenv("DEEPGRAM_API_KEY"),
    )
    if not os.getenv("OPENAI_API_KEY"):
        return primary
    backup = openai.STT(model="gpt-4o-mini-transcribe", language="en", use_realtime=True)
    return lk_stt.FallbackAdapter([primary, backup], vad=vad)


def gemini_fallback_configured() -> bool:
    return bool(os.getenv("GEMINI_API_KEY", "").strip() and os.getenv("GEMINI_MODEL", "").strip())


def build_llm():
    primary = openai.LLM(model=CHAT_MODEL)
    if not gemini_fallback_configured():
        return primary
    backup = openai.LLM(model=os.environ["GEMINI_MODEL"].strip(), api_key=os.environ["GEMINI_API_KEY"].strip(), base_url=GEMINI_OPENAI_BASE_URL)
    logger.info("[voice] model fallback is on")
    return lk_llm.FallbackAdapter([primary, backup])
