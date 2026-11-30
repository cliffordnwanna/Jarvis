"""Push-to-talk control and idle auto-disconnect for the voice worker.

Both are plain classes over an object with the few AgentSession methods they use, so they are unit-tested with fakes.

Push-to-talk (only when the session token says ptt=true; the frontend and worker cannot disagree because the flag
travels in the token metadata):
  start   interrupt any speech, drop the half-finished turn, open the audio input
  end     close the audio input, commit the turn NOW (no end-of-speech wait, no turn-detector round trip)
  cancel  close the audio input and throw the turn away

Idle disconnect: VOICE_IDLE_SECONDS (default 60; 0 disables). Any activity (speech either way, a ptt message) resets
the timer. When it fires once, the worker tells the page ({"type":"idle_disconnect"}) and leaves the room so agent
minutes stop. The page must handle that message; the frontend does.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)

PTT_STATES = ("start", "end", "cancel")


def idle_seconds() -> float:
    try:
        return max(0.0, float(os.getenv("VOICE_IDLE_SECONDS", "60")))
    except ValueError:
        return 60.0


def ptt_allowed() -> bool:
    return os.getenv("VOICE_PTT_ALLOWED", "1").strip() != "0"


def parse_control(payload: bytes) -> str | None:
    """Return 'start' | 'end' | 'cancel' for a valid push-to-talk message, else None. Anything malformed is ignored."""
    try:
        msg = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, AttributeError):
        return None
    if isinstance(msg, dict) and msg.get("type") == "ptt" and msg.get("state") in PTT_STATES:
        return msg["state"]
    return None


class PttController:
    def __init__(self, session, on_activity: Callable[[], None] | None = None):
        self.session = session
        self.on_activity = on_activity or (lambda: None)
        self.talking = False

    def mute(self) -> None:
        """Call once when the session starts: nothing is transcribed until the user holds the button."""
        self.session.input.set_audio_enabled(False)

    async def handle(self, state: str) -> None:
        self.on_activity()
        if state == "start":
            if self.talking:
                return                         # key repeat / duplicate message
            self.talking = True
            self.session.interrupt()           # talking over the agent stops it
            self.session.clear_user_turn()
            self.session.input.set_audio_enabled(True)
        elif state == "end":
            if not self.talking:
                return
            self.talking = False
            self.session.input.set_audio_enabled(False)
            try:
                flush = os.getenv("VOICE_PTT_FLUSH_S")   # unset = SDK default (2.0); tune from [voice-metrics] logs
                if flush:
                    self.session.commit_user_turn(stt_flush_duration=float(flush))
                else:
                    self.session.commit_user_turn()
            except Exception:
                logger.exception("[ptt] commit failed")
        elif state == "cancel":
            self.talking = False
            self.session.input.set_audio_enabled(False)
            self.session.clear_user_turn()


class IdleWatchdog:
    """Calls `on_idle` once after `seconds` without touch(). seconds <= 0 means disabled."""

    def __init__(self, seconds: float, on_idle: Callable[[], Awaitable[None]],
                 busy: Callable[[], bool] | None = None):
        self.seconds = seconds
        self.on_idle = on_idle
        self.busy = busy or (lambda: False)   # e.g. agent speaking/thinking or user talking: not idle, whatever the clock says
        self._task: asyncio.Task | None = None
        self._deadline = 0.0
        self.fired = False

    def start(self) -> None:
        if self.seconds > 0 and self._task is None:
            self.touch()
            self._task = asyncio.create_task(self._run())

    def touch(self) -> None:
        self._deadline = asyncio.get_running_loop().time() + self.seconds

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            wait = self._deadline - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
                continue
            if self.busy():
                self.touch()
                continue
            self.fired = True
            try:
                await self.on_idle()
            except Exception:
                logger.exception("[idle] disconnect failed")
            return
