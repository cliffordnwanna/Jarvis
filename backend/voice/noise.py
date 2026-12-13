"""Inbound noise filtering for the voice worker. OFF unless VOICE_NOISE_MODE says otherwise (spike, not deployed).

VOICE_NOISE_MODE (worker secret, default "off"):
  off        no filter, whatever the app asks for (the master switch; today's behaviour)
  nc         Krisp noise cancellation, noise_cancellation.NC(): removes traffic, fans, music; keeps every voice. Included on the Build plan.
  isolation  background voice cancellation, noise_cancellation.BVC(): NC plus removing voices other than the main speaker.

Per session, the app may ask for "solo" (only the owner talking: isolation) or "shared" (several people in the room: nc). The request travels in
the server-signed room token metadata as "noise", so a client can choose a filter but never turn the switch on: with VOICE_NOISE_MODE=off it is
ignored. LiveKit's own advice matches the mapping: voice isolation suits a single speaker, noise suppression suits several speakers.

Facts (2026-12-13): livekit-plugins-noise-cancellation 0.3.3 exposes NC, BVC and BVCTelephony and requires only livekit>=0.21.3, so it installs
next to livekit-agents 1.8.5 (pip resolve checked). Filters run only for audio through LiveKit Cloud. Price list: background noise suppression
"Included" on Build; voice isolation 100 min/month then $0.0012/min. Whether BVC is billed as "voice isolation" is NOT stated: unverified.
The plugin is pinned in backend/requirements.txt (worker image) but imported lazily, only for nc/isolation, so a worker without it keeps starting.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

MODES = ("off", "nc", "isolation")
HINTS = {"solo": "isolation", "shared": "nc"}


def configured_mode() -> str:
    mode = os.getenv("VOICE_NOISE_MODE", "off").strip().lower() or "off"
    if mode not in MODES:
        logger.warning("[voice-noise] unknown VOICE_NOISE_MODE, using off")
        return "off"
    return mode


def resolve(hint: str | None = None) -> str:
    """The mode for one session: off stays off; otherwise the app's solo/shared choice, else the configured default."""
    mode = configured_mode()
    if mode == "off":
        return "off"
    return HINTS.get((hint or "").strip().lower(), mode)


def build_filter(mode: str, plugin=None):
    """The filter object for AudioInputOptions(noise_cancellation=...), or None. Any problem means no filter, never a failed session."""
    if mode == "off":
        return None
    try:
        if plugin is None:
            from livekit.plugins import noise_cancellation as plugin
        return plugin.BVC() if mode == "isolation" else plugin.NC()
    except Exception as exc:
        logger.error("[voice-noise] %s requested but unavailable (%s): continuing without a filter", mode, type(exc).__name__)
        return None


def room_options(hint: str | None = None, plugin=None):
    """(room_options or None, mode actually used). None = start the session exactly as before."""
    mode = resolve(hint)
    flt = build_filter(mode, plugin)
    if flt is None:
        return None, "off"
    from livekit.agents.voice import room_io
    return room_io.RoomOptions(audio_input=room_io.AudioInputOptions(noise_cancellation=flt)), mode
