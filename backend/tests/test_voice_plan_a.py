"""Voice Plan A, offline: the per-turn record, the tool timeout and spoken filler, the provider backups, and session recording off."""
import asyncio
import inspect
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from backend.voice import honesty, providers, tool_adapter, turn_log


class RecorderTests(unittest.TestCase):
    def test_ttfa_is_user_stop_to_first_speech_and_the_parts_are_kept(self):
        r = turn_log.TurnRecorder()
        r.user_done(10.0)
        r.metric("eou_metrics", SimpleNamespace(end_of_utterance_delay=0.7))
        r.metric("llm_metrics", SimpleNamespace(ttft=0.9, prompt_tokens=4100, prompt_cached_tokens=3000, completion_tokens=30))
        r.metric("tts_metrics", SimpleNamespace(ttfb=0.3))
        r.tool("drive_search", 840, "ok")
        r.agent_speaking(12.4)
        d = r.take()
        self.assertEqual(d["ttfa_ms"], 2400)
        self.assertEqual((d["eou_ms"], d["llm_ttft_ms"], d["tts_ttfb_ms"], d["prompt_tokens"], d["cached_tokens"]), (700, 900, 300, 4100, 3000))
        self.assertEqual(d["tools"], [{"name": "drive_search", "ms": 840, "outcome": "ok"}])
        self.assertEqual(d["turn"], 1)

    def test_a_row_holds_numbers_and_tool_names_only(self):
        r = turn_log.TurnRecorder()
        r.user_done(1.0)
        r.tool("gmail_search", 5, "ok")
        r.agent_speaking(2.0)
        text = repr(r.take())
        for forbidden in ("transcript", "query", "args", "result", "content"):
            self.assertNotIn(forbidden, text)

    def test_the_state_resets_between_turns_and_empty_turns_make_no_row(self):
        r = turn_log.TurnRecorder()
        self.assertIsNone(r.take())
        r.user_done(1.0); r.agent_speaking(2.0)
        self.assertEqual(r.take()["turn"], 1)
        r.user_done(5.0); r.agent_speaking(5.5)
        d = r.take()
        self.assertEqual((d["turn"], d["ttfa_ms"], d["tools"]), (2, 500, []))

    def test_only_the_first_speech_of_a_turn_counts(self):
        r = turn_log.TurnRecorder()
        r.user_done(1.0); r.agent_speaking(2.0); r.agent_speaking(9.0)
        self.assertEqual(r.take()["ttfa_ms"], 1000)

    def test_a_user_who_starts_talking_again_restarts_the_clock(self):
        r = turn_log.TurnRecorder()
        r.user_done(1.0); r.user_speaking(); r.agent_speaking(3.0)
        r.metric("tts_metrics", SimpleNamespace(ttfb=0.2))
        self.assertIsNone(r.take()["ttfa_ms"])      # no stop time to measure from: no number rather than a wrong one

    def test_a_failed_write_never_raises(self):
        with patch("backend.voice.events.record", side_effect=RuntimeError("db down")):
            asyncio.run(turn_log.write("worker_turn", "u", "room", {"a": 1}))

    def test_rows_use_a_source_the_table_accepts(self):
        sql = open(os.path.join(os.path.dirname(__file__), "..", "db", "migrations", "009_voice_events.sql"), encoding="utf-8-sig").read()
        self.assertIn(f"'{turn_log.SOURCE}'", sql.split("check (source in")[1].split(")")[0])


class FakeTool:
    def __init__(self, name, impl):
        self.name = name
        self.description = "d"
        self.args_schema = None
        self._impl = impl

    async def ainvoke(self, kwargs):
        return await self._impl()


class FakeObserver:
    def __init__(self):
        self.slow, self.done = [], []

    def tool_slow(self, name):
        self.slow.append(name)

    def tool_done(self, name, ms, outcome):
        self.done.append((name, outcome))


class ToolWrapperTests(unittest.IsolatedAsyncioTestCase):
    async def invoke(self, impl, observer, timeout_s=0.5, filler_s=0.05):
        captured = {}
        real = tool_adapter.function_tool

        def spy(handler, raw_schema=None):
            captured["handler"] = handler
            return real(handler, raw_schema=raw_schema)

        with patch.object(tool_adapter, "function_tool", spy), patch.object(tool_adapter, "TOOL_TIMEOUT_S", timeout_s), \
                patch.object(tool_adapter, "FILLER_AFTER_S", filler_s):
            tool_adapter._build_voice_tool(FakeTool("drive_search", impl), "u", observer)
            return await captured["handler"]({})

    async def test_a_fast_tool_is_silent_and_reported_ok(self):
        async def fast():
            return "found 3 files"
        obs = FakeObserver()
        self.assertEqual(await self.invoke(fast, obs), "found 3 files")
        self.assertEqual((obs.slow, obs.done), ([], [("drive_search", "ok")]))

    async def test_a_slow_tool_triggers_one_filler_and_still_returns(self):
        async def slow():
            await asyncio.sleep(0.15)
            return "done"
        obs = FakeObserver()
        self.assertEqual(await self.invoke(slow, obs), "done")
        self.assertEqual(obs.slow, ["drive_search"])

    async def test_a_tool_that_hangs_is_cut_off_and_never_reported_as_success(self):
        async def hang():
            await asyncio.sleep(30)
        obs = FakeObserver()
        out = await self.invoke(hang, obs, timeout_s=0.3)
        self.assertIn("took too long", out)
        self.assertIn("Do not report success", out)
        self.assertEqual(obs.done, [("drive_search", "timeout")])

    async def test_a_failing_tool_reports_an_error(self):
        async def boom():
            raise RuntimeError("x")
        obs = FakeObserver()
        self.assertIn("failed", await self.invoke(boom, obs))
        self.assertEqual(obs.done, [("drive_search", "error")])

    async def test_it_works_with_no_observer(self):
        async def fast():
            return "ok"
        self.assertEqual(await self.invoke(fast, None), "ok")

    def test_the_limits_are_sane(self):
        self.assertLessEqual(tool_adapter.TOOL_TIMEOUT_S, 25)
        self.assertGreater(tool_adapter.TOOL_TIMEOUT_S, tool_adapter.FILLER_AFTER_S + 5)

    def test_the_filler_is_never_a_claim_of_a_result(self):
        from backend.livekit_agent import FILLER_TEXT
        self.assertEqual(honesty.claim_correction(FILLER_TEXT, tools_called=False), "")


class WebSearchDoesNotBlockTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_slow_search_leaves_the_event_loop_free(self):
        # Live finding: web_search called the synchronous Tavily client inside an async tool, freezing the voice worker's loop (audio, VAD,
        # the 1.5 s filler timer) for the whole 2-6 s search. A ticker must keep running while the search is in progress.
        import time
        from backend.tools import search_tools

        class SlowClient:
            def __init__(self, api_key): pass
            def search(self, **kw):
                time.sleep(0.4)                       # blocking, like the real client
                return {"results": [{"title": "t", "url": "https://x.example", "content": "c"}], "answer": "a"}

        ticks = []

        async def ticker():
            while True:
                ticks.append(time.monotonic())
                await asyncio.sleep(0.02)

        t = asyncio.create_task(ticker())
        with patch.dict(os.environ, {"TAVILY_API_KEY": "k"}), patch("tavily.TavilyClient", SlowClient):
            out = await search_tools.web_search.ainvoke({"query": "naira rate"})
        t.cancel()
        self.assertIn("Summary: a", out)
        self.assertGreater(len(ticks), 10, "the event loop was blocked while the search ran")
        gaps = [b - a for a, b in zip(ticks, ticks[1:])]
        self.assertLess(max(gaps), 0.25)


class ToolSelectionTests(unittest.IsolatedAsyncioTestCase):
    NAMES = ["calculate", "drive_search", "get_world_state", "web_search", "request_more_tools"]

    def tools(self):
        return [SimpleNamespace(id=n) for n in self.NAMES]

    def sel(self):
        from backend.voice import tool_select
        return tool_select.ToolSelection(frozenset(self.NAMES[:-1]))

    def names(self, tools):
        return [t.id for t in tools]

    def test_a_subset_keeps_registry_order_and_offers_the_rescue_tool(self):
        s = self.sel(); s.new_turn(["web_search", "calculate"])
        self.assertEqual(self.names(s.visible(self.tools())), ["calculate", "web_search", "request_more_tools"])

    def test_no_opinion_shows_every_tool_without_the_rescue_tool(self):
        s = self.sel(); s.new_turn([])
        self.assertEqual(self.names(s.visible(self.tools())), self.NAMES[:-1])
        self.assertIsNone(s.shown)

    def test_names_voice_does_not_register_are_ignored_and_all_unknown_means_all(self):
        s = self.sel(); s.new_turn(["calendar_create_event", "nonsense"])
        self.assertIsNone(s.shown)

    def test_the_rescue_tool_shows_everything_for_the_rest_of_the_turn_and_resets_next_turn(self):
        s = self.sel(); s.new_turn(["calculate"]); s.rescue()
        self.assertEqual(self.names(s.visible(self.tools())), self.NAMES[:-1])
        s.new_turn(["calculate"])
        self.assertEqual(self.names(s.visible(self.tools())), ["calculate", "request_more_tools"])

    async def test_the_rescue_tool_handler_sets_the_flag(self):
        from backend.voice import tool_select
        s = self.sel(); s.new_turn(["calculate"])
        captured = {}
        real = tool_select.function_tool
        with patch.object(tool_select, "function_tool", lambda h, raw_schema=None: captured.setdefault("h", h) or real(h, raw_schema=raw_schema)):
            tool_select.rescue_tool(s)
        out = await captured["h"]({})
        self.assertTrue(s.rescued)
        self.assertIn("available", out)

    async def test_the_chooser_is_off_without_the_switch_and_never_raises(self):
        from backend.voice import tool_select
        with patch.dict(os.environ, {"JARVIS_TOOL_REGISTRY": ""}):
            self.assertEqual(await tool_select.choose("what is the weather like today"), [])
        async def boom(_q):
            raise RuntimeError("x")
        with patch.dict(os.environ, {"JARVIS_TOOL_REGISTRY": "1"}), patch("backend.tools.registry.select_tool_names", boom):
            self.assertEqual(await tool_select.choose("what is the weather like today"), [])

    async def test_the_worker_hook_applies_the_choice_and_falls_back_to_all_on_a_slow_chooser(self):
        from backend import livekit_agent

        async def no_retrieval(*a, **k):
            return "", "off", 0

        async def fast(_t):
            return ["calculate"]

        async def slow(_t):
            await asyncio.sleep(5)
            return ["calculate"]

        class Turn:
            def add_message(self, **kw): pass

        for chooser, expect in ((fast, {"calculate"}), (slow, None)):
            agent = livekit_agent.JarvisVoiceAgent(instructions="x", user_id="u", tool_names=["calculate", "web_search"])
            with patch("backend.voice.retrieval.retrieve_for_turn", no_retrieval), patch("backend.voice.tool_select.choose", chooser):
                await agent.on_user_turn_completed(Turn(), SimpleNamespace(text_content="what is 240 times 17"))
            self.assertEqual(set(agent.selection.shown) if agent.selection.shown else None, expect)


class ObserverTests(unittest.TestCase):
    def test_one_filler_per_turn_and_it_is_not_saved_to_the_conversation(self):
        from backend.livekit_agent import FILLER_TEXT, VoiceObserver
        said = []
        obs = VoiceObserver(turn_log.TurnRecorder())
        obs.session = SimpleNamespace(say=lambda text, **kw: said.append((text, kw)))
        obs.tool_slow("a"); obs.tool_slow("b")
        self.assertEqual(said, [(FILLER_TEXT, {"add_to_chat_ctx": False})])

    def test_no_session_yet_is_harmless(self):
        from backend.livekit_agent import VoiceObserver
        VoiceObserver(turn_log.TurnRecorder()).tool_slow("a")


class ProviderTests(unittest.TestCase):
    def test_stt_has_a_backup_that_keeps_live_captions(self):
        with patch.dict(os.environ, {"DEEPGRAM_API_KEY": "d", "OPENAI_API_KEY": "o"}):
            stt = providers.build_stt()
        self.assertEqual(len(stt._stt_instances), 2)
        self.assertTrue(stt.capabilities.streaming)
        self.assertTrue(stt.capabilities.interim_results)

    def test_without_an_openai_key_stt_is_deepgram_alone(self):
        with patch.dict(os.environ, {"DEEPGRAM_API_KEY": "d", "OPENAI_API_KEY": ""}):
            self.assertEqual(type(providers.build_stt()).__name__, "STT")

    def test_the_model_backup_is_off_unless_both_secrets_exist(self):
        for env in ({}, {"GEMINI_API_KEY": "k"}, {"GEMINI_MODEL": "m"}):
            with patch.dict(os.environ, {"OPENAI_API_KEY": "o", "GEMINI_API_KEY": "", "GEMINI_MODEL": "", **env}):
                self.assertFalse(providers.gemini_fallback_configured())
                self.assertEqual(type(providers.build_llm()).__name__, "LLM")

    def test_the_model_backup_is_a_second_provider_when_configured(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "o", "GEMINI_API_KEY": "k", "GEMINI_MODEL": "some-flash-model"}):
            llm = providers.build_llm()
        self.assertEqual(type(llm).__name__, "FallbackAdapter")
        self.assertEqual(len(llm._llm_instances), 2)
        self.assertIn("generativelanguage.googleapis.com", str(llm._llm_instances[1]._client.base_url))


class WorkerWiringTests(unittest.TestCase):
    def test_sessions_are_not_recorded_by_livekit(self):
        src = inspect.getsource(__import__("backend.livekit_agent", fromlist=["x"]))
        self.assertIn("record=False", src)

    def test_the_worker_has_no_old_inline_stt(self):
        src = inspect.getsource(__import__("backend.livekit_agent", fromlist=["x"]))
        self.assertNotIn("deepgram.STT(", src)


if __name__ == "__main__":
    unittest.main()
