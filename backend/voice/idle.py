"""Idle auto-disconnect for the voice worker (voice is hands-free only; push-to-talk was removed).

Idle disconnect: VOICE_IDLE_SECONDS (default 60; 0 disables). Any activity (speech either way, the agent thinking or speaking)
resets the timer. When it fires once, the worker tells the page ({"type":"idle_disconnect"}) and leaves the room so agent
minutes stop. The page must handle that message; the frontend does.

A plain class over an asyncio loop, unit-tested without a LiveKit session.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)


def idle_seconds() -> float:
    try:
        return max(0.0, float(os.getenv("VOICE_IDLE_SECONDS", "60")))
    except ValueError:
        return 60.0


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
