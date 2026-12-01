import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from backend.voice import retrieval as vr


class SkipRuleTests(unittest.TestCase):
    def test_shape_not_phrases(self):
        self.assertTrue(vr.should_skip("yes"))
        self.assertTrue(vr.should_skip("okay thanks"))
        self.assertTrue(vr.should_skip("   "))
        self.assertFalse(vr.should_skip("when is my mum's birthday"))
        self.assertFalse(vr.should_skip("find nearest restaurants"))

    def test_threshold_is_configurable(self):
        with patch.dict(os.environ, {"VOICE_RETRIEVAL_MIN_WORDS": "1"}):
            self.assertFalse(vr.should_skip("yes"))


class RetrieveTests(unittest.IsolatedAsyncioTestCase):
    async def test_used(self):
        async def fake(q, u): return "FACTS"
        self.assertEqual((await vr.retrieve_for_turn("when is my mum's birthday", "u", fake))[:2], ("FACTS", "used"))

    async def test_empty(self):
        async def fake(q, u): return ""
        self.assertEqual((await vr.retrieve_for_turn("where do i work now", "u", fake))[1], "empty")

    async def test_timeout_returns_nothing_within_budget(self):
        async def slow(q, u):
            await asyncio.sleep(5)
            return "LATE"
        with patch.dict(os.environ, {"VOICE_RETRIEVAL_BUDGET_MS": "50"}):
            block, status, ms = await vr.retrieve_for_turn("when is my mum's birthday", "u", slow)
        self.assertEqual((block, status), ("", "timeout"))
        self.assertLess(ms, 500)

    async def test_error_is_swallowed(self):
        async def boom(q, u): raise RuntimeError("x")
        self.assertEqual((await vr.retrieve_for_turn("when is my mum's birthday", "u", boom))[1], "error")

    async def test_skipped_and_off_never_call_the_builder(self):
        async def boom(q, u): raise AssertionError("must not run")
        self.assertEqual((await vr.retrieve_for_turn("yes", "u", boom))[1], "skipped")
        with patch.dict(os.environ, {"VOICE_PERTURN_RETRIEVAL": "0"}):
            self.assertEqual((await vr.retrieve_for_turn("when is my mum's birthday", "u", boom))[1], "off")


class AgentHookTests(unittest.IsolatedAsyncioTestCase):
    async def test_facts_are_added_to_this_turns_context_only(self):
        from backend import livekit_agent as la

        class Ctx:
            def __init__(self): self.added = []
            def add_message(self, **kw): self.added.append(kw)

        agent = la.JarvisVoiceAgent(instructions="x", user_id="u")
        ctx = Ctx()

        async def fake_retrieve(text, user_id, builder=None):
            self.assertEqual(user_id, "u")
            return "RETRIEVED FACTS ...", "used", 10

        with patch("backend.voice.retrieval.retrieve_for_turn", fake_retrieve):
            await agent.on_user_turn_completed(ctx, SimpleNamespace(text_content="when is my mum's birthday"))
        self.assertEqual(ctx.added, [{"role": "system", "content": "RETRIEVED FACTS ..."}])

    async def test_nothing_added_when_no_facts_and_failures_do_not_raise(self):
        from backend import livekit_agent as la

        class Ctx:
            added = []
            def add_message(self, **kw): self.added.append(kw)

        agent = la.JarvisVoiceAgent(instructions="x", user_id="u")

        async def none(text, user_id, builder=None): return "", "empty", 1
        async def boom(text, user_id, builder=None): raise RuntimeError("x")
        for fn in (none, boom):
            with patch("backend.voice.retrieval.retrieve_for_turn", fn):
                await agent.on_user_turn_completed(Ctx(), SimpleNamespace(text_content="hello there my friend"))


class SharedContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_voice_prompt_has_name_and_location_and_rollback_works(self):
        from backend.tests import turn_prompt_fixtures as fx
        from backend.voice import context as vc

        async def prof(u): return fx.PROFILE
        async def ws(u): return fx.WORLD_STATE
        with patch("backend.context.turn_prompt.fetch_profile", prof), \
                patch("backend.context.turn_prompt.fetch_world_state", ws):
            shared = await vc.shared_context_texts(fx.USER)
        self.assertIsNotNone(shared)
        with patch.object(vc, "get_memory_index", lambda u: ""):
            prompt = await vc.build_voice_system_prompt(fx.USER, shared=shared)
        self.assertIn("USER'S NAME: Test User", prompt)
        self.assertIn("LOCATION: Harbour, Exampleton, Exampleshire, Examplia", prompt)
        self.assertIn("## Voice response style", prompt)
        with patch.dict(os.environ, {"VOICE_SHARED_CONTEXT": "0"}):
            self.assertIsNone(await vc.shared_context_texts(fx.USER))
        with patch.object(vc, "get_memory_index", lambda u: ""):
            old = await vc.build_voice_system_prompt(fx.USER)
        self.assertNotIn("USER'S NAME", old)


if __name__ == "__main__":
    unittest.main()
