import asyncio
import json
import os
import unittest
from unittest.mock import patch

from backend.voice import ptt


class FakeInput:
    def __init__(self, log): self.log = log
    def set_audio_enabled(self, v): self.log.append(("audio", v))


class FakeSession:
    def __init__(self):
        self.log = []
        self.input = FakeInput(self.log)
    def interrupt(self): self.log.append("interrupt")
    def clear_user_turn(self): self.log.append("clear")
    def commit_user_turn(self, **kw): self.log.append(("commit", kw))


def msg(state, kind="ptt"):
    return json.dumps({"type": kind, "state": state}).encode()


class ParseTests(unittest.TestCase):
    def test_valid_and_invalid(self):
        self.assertEqual(ptt.parse_control(msg("start")), "start")
        self.assertEqual(ptt.parse_control(msg("end")), "end")
        self.assertEqual(ptt.parse_control(msg("cancel")), "cancel")
        for bad in (msg("explode"), msg("start", "transcript"), b"not json", b"\xff\xfe", b"[]", b'{"type":"ptt"}'):
            self.assertIsNone(ptt.parse_control(bad))


class ControllerTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_interrupts_clears_then_opens_input(self):
        s = FakeSession()
        await ptt.PttController(s).handle("start")
        self.assertEqual(s.log, ["interrupt", "clear", ("audio", True)])

    async def test_end_closes_input_then_commits(self):
        s = FakeSession()
        c = ptt.PttController(s)
        await c.handle("start")
        s.log.clear()
        await c.handle("end")
        self.assertEqual(s.log, [("audio", False), ("commit", {})])

    async def test_duplicate_start_and_stray_end_are_ignored(self):
        s = FakeSession()
        c = ptt.PttController(s)
        await c.handle("end")                 # nothing held
        self.assertEqual(s.log, [])
        await c.handle("start")
        n = len(s.log)
        await c.handle("start")               # key repeat
        self.assertEqual(len(s.log), n)

    async def test_cancel_discards_without_commit(self):
        s = FakeSession()
        c = ptt.PttController(s)
        await c.handle("start")
        s.log.clear()
        await c.handle("cancel")
        self.assertEqual(s.log, [("audio", False), "clear"])
        self.assertFalse(c.talking)

    async def test_mute_at_session_start(self):
        s = FakeSession()
        ptt.PttController(s).mute()
        self.assertEqual(s.log, [("audio", False)])

    async def test_flush_duration_is_configurable(self):
        s = FakeSession()
        c = ptt.PttController(s)
        await c.handle("start")
        with patch.dict(os.environ, {"VOICE_PTT_FLUSH_S": "0.6"}):
            await c.handle("end")
        self.assertEqual(s.log[-1], ("commit", {"stt_flush_duration": 0.6}))

    async def test_any_message_counts_as_activity(self):
        hits = []
        c = ptt.PttController(FakeSession(), on_activity=lambda: hits.append(1))
        await c.handle("start")
        await c.handle("end")
        self.assertEqual(len(hits), 2)


class IdleTests(unittest.IsolatedAsyncioTestCase):
    async def test_fires_once_after_the_idle_time(self):
        fired = []

        async def on_idle(): fired.append(1)
        w = ptt.IdleWatchdog(0.1, on_idle)
        w.start()
        await asyncio.sleep(0.35)
        self.assertEqual(fired, [1])
        self.assertTrue(w.fired)

    async def test_touch_postpones(self):
        fired = []

        async def on_idle(): fired.append(1)
        w = ptt.IdleWatchdog(0.2, on_idle)
        w.start()
        for _ in range(4):
            await asyncio.sleep(0.1)
            w.touch()
        self.assertEqual(fired, [])
        w.stop()

    async def test_zero_disables(self):
        fired = []

        async def on_idle(): fired.append(1)
        w = ptt.IdleWatchdog(0, on_idle)
        w.start()
        await asyncio.sleep(0.15)
        self.assertEqual(fired, [])
        self.assertIsNone(w._task)

    async def test_busy_agent_is_never_idle(self):
        fired, state = [], {"busy": True}

        async def on_idle(): fired.append(1)
        w = ptt.IdleWatchdog(0.1, on_idle, busy=lambda: state["busy"])
        w.start()
        await asyncio.sleep(0.35)
        self.assertEqual(fired, [])           # a long answer or tool call is not idleness
        state["busy"] = False
        await asyncio.sleep(0.3)
        self.assertEqual(fired, [1])

    async def test_a_failing_disconnect_does_not_crash_the_loop(self):
        async def on_idle(): raise RuntimeError("x")
        w = ptt.IdleWatchdog(0.05, on_idle)
        w.start()
        await asyncio.sleep(0.2)
        self.assertTrue(w.fired)

    def test_env_parsing(self):
        with patch.dict(os.environ, {"VOICE_IDLE_SECONDS": "0"}):
            self.assertEqual(ptt.idle_seconds(), 0)
        with patch.dict(os.environ, {"VOICE_IDLE_SECONDS": "oops"}):
            self.assertEqual(ptt.idle_seconds(), 60)
        os.environ.pop("VOICE_IDLE_SECONDS", None)
        self.assertEqual(ptt.idle_seconds(), 60)


class TokenFlagTests(unittest.TestCase):
    def test_ptt_flag_is_in_token_metadata(self):
        import inspect
        from backend.routers import voice
        src = inspect.getsource(voice.get_livekit_token)
        self.assertIn("ptt: bool = False", src)
        self.assertIn('"ptt": bool(ptt)', src)


if __name__ == "__main__":
    unittest.main()
