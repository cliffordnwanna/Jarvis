"""Text-to-speech provider for the voice worker, switchable by environment variable (no code change).

    VOICE_TTS_PROVIDER=deepgram            (default)  streaming Aura TTS
        VOICE_TTS_DEEPGRAM_MODEL           default aura-2-orion-en    (chosen by the owner by listening)
    VOICE_TTS_PROVIDER=openai              ONE-VARIABLE ROLLBACK to the previous behaviour
        VOICE_TTS_OPENAI_MODEL             default gpt-4o-mini-tts
        VOICE_TTS_OPENAI_VOICE             default alloy

Provider-specific model variables mean rolling back needs only VOICE_TTS_PROVIDER=openai.
Why Deepgram: measured first-byte about 0.3 s against 1.6-2.8 s for OpenAI TTS, same vendor and key as speech-to-text, and
OpenAI's tts-1 / gpt-4o-mini-tts are listed for shutdown on 2027-01-06. The LiveKit plugin streams (capabilities.streaming) and
the SDK prewarms its connection when a session starts.
"""
import datetime
import os

from livekit.plugins import deepgram, openai

# OpenAI's tts-1 / gpt-4o-mini-tts are listed for shutdown on this date; after it the fallback provider would fail at call time, so
# it fails at startup with a clear message instead.
OPENAI_TTS_SHUTDOWN = datetime.date(2027, 1, 6)


def _today() -> datetime.date:
    return datetime.date.today()

DEFAULT_DEEPGRAM_MODEL = "aura-2-orion-en"


def build_tts():
    provider = os.getenv("VOICE_TTS_PROVIDER", "deepgram").strip().lower()
    if provider == "openai":
        if _today() >= OPENAI_TTS_SHUTDOWN:
            raise ValueError(f"VOICE_TTS_PROVIDER=openai is no longer available: OpenAI shut these TTS models down on {OPENAI_TTS_SHUTDOWN.isoformat()}. Use deepgram.")
        return openai.TTS(
            model=os.getenv("VOICE_TTS_OPENAI_MODEL", "gpt-4o-mini-tts"),
            voice=os.getenv("VOICE_TTS_OPENAI_VOICE", "alloy"),
            speed=1.0,
        )
    if provider == "deepgram":
        return deepgram.TTS(
            model=os.getenv("VOICE_TTS_DEEPGRAM_MODEL", DEFAULT_DEEPGRAM_MODEL),
            api_key=os.getenv("DEEPGRAM_API_KEY"),
        )
    raise ValueError(f"Unknown VOICE_TTS_PROVIDER {provider!r}: use 'deepgram' or 'openai'")
