import asyncio
import inspect
import os
import unittest
from unittest.mock import patch

from backend.voice import idle


class IdleTests(unittest.IsolatedAsyncioTestCase):
    async def test_fires_once_after_the_idle_time(self):
        fired = []

        async def on_idle(): fired.append(1)
        w = idle.IdleWatchdog(0.1, on_idle)
        w.start()
        await asyncio.sleep(0.35)
        self.assertEqual(fired, [1])
        self.assertTrue(w.fired)

    async def test_touch_postpones(self):
        fired = []

        async def on_idle(): fired.append(1)
        w = idle.IdleWatchdog(0.2, on_idle)
        w.start()
        for _ in range(4):
            await asyncio.sleep(0.1)
            w.touch()
        self.assertEqual(fired, [])
        w.stop()

    async def test_zero_disables(self):
        fired = []

        async def on_idle(): fired.append(1)
        w = idle.IdleWatchdog(0, on_idle)
        w.start()
        await asyncio.sleep(0.15)
        self.assertEqual(fired, [])
        self.assertIsNone(w._task)

    async def test_busy_agent_is_never_idle(self):
        fired, state = [], {"busy": True}

        async def on_idle(): fired.append(1)
        w = idle.IdleWatchdog(0.1, on_idle, busy=lambda: state["busy"])
        w.start()
        await asyncio.sleep(0.35)
        self.assertEqual(fired, [])           # a long answer or tool call is not idleness
        state["busy"] = False
        await asyncio.sleep(0.3)
        self.assertEqual(fired, [1])

    async def test_a_failing_disconnect_does_not_crash_the_loop(self):
        async def on_idle(): raise RuntimeError("x")
        w = idle.IdleWatchdog(0.05, on_idle)
        w.start()
        await asyncio.sleep(0.2)
        self.assertTrue(w.fired)

    def test_env_parsing(self):
        with patch.dict(os.environ, {"VOICE_IDLE_SECONDS": "0"}):
            self.assertEqual(idle.idle_seconds(), 0)
        with patch.dict(os.environ, {"VOICE_IDLE_SECONDS": "oops"}):
            self.assertEqual(idle.idle_seconds(), 60)
        os.environ.pop("VOICE_IDLE_SECONDS", None)
        self.assertEqual(idle.idle_seconds(), 60)


class PushToTalkIsGoneTests(unittest.TestCase):
    def test_token_and_worker_know_nothing_about_push_to_talk(self):
        from backend import livekit_agent
        from backend.routers import voice
        for module in (voice, livekit_agent, idle):
            source = inspect.getsource(module)
            self.assertNotIn("ptt", source.lower(), module.__name__)
        self.assertNotIn("ptt", inspect.signature(voice.get_livekit_token).parameters)


if __name__ == "__main__":
    unittest.main()
