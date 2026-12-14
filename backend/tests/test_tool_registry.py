"""Per-turn tool selection (backend/tools/registry.py). Offline: embeddings are faked, no network."""
import unittest
from unittest.mock import patch

from backend.agent import ALL_TOOLS
from backend.tools import registry

NAMES = {t.name for t in ALL_TOOLS}


def _fake_embed_factory(query_vec):
    async def fake(texts):
        # tool texts get distinct one-hot vectors; the query gets query_vec
        if len(texts) == 1:
            return [query_vec]
        return [[1.0 if j == i else 0.0 for j in range(len(texts))] for i in range(len(texts))]
    return fake


class RegistryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        registry._vectors = None
        registry._cache.clear()

    def test_every_configured_name_is_a_real_tool(self):
        self.assertTrue(set(registry.CORE) <= NAMES)
        from backend.tools.google_tools import GOOGLE_TOOLS
        from backend.tools.drive_tools import DRIVE_V2_TOOLS
        # portfolio_read only exists when JARVIS_PORTFOLIO=1, the Google tools only when GOOGLE_CLIENT_ID/SECRET are set, Drive v2 only with DRIVE_V2=1
        # (their hints/triggers are inert otherwise)
        from backend.notion.notes import NOTES_TOOLS
        optional = {"portfolio_read"} | {t.name for t in GOOGLE_TOOLS} | {t.name for t in DRIVE_V2_TOOLS} | {t.name for t in NOTES_TOOLS}
        self.assertTrue(set(registry.HINTS) <= NAMES | optional, set(registry.HINTS) - NAMES)
        self.assertTrue(set(registry.TRIGGERS) <= NAMES | optional, set(registry.TRIGGERS) - NAMES)

    def test_portfolio_questions_have_exact_triggers(self):
        for question in ("where do I work now", "what projects do I have", "list my skills"):
            self.assertIn("portfolio_read", registry.triggered(question, {"portfolio_read"}), question)

    async def test_core_is_always_offered_and_the_list_is_short(self):
        qv = [0.0] * len(ALL_TOOLS)
        qv[5] = 1.0                                     # the query "looks like" tool number 5
        with patch.object(registry, "_embed", _fake_embed_factory(qv)):
            names = await registry.select_tool_names("who is my sister please")
        self.assertTrue(set(registry.CORE) <= set(names))
        self.assertEqual(len(names), len(set(names)))
        self.assertLess(len(names), len(NAMES))
        self.assertLessEqual(len(names), len(registry.CORE) + registry.DEFAULT_K)
        if ALL_TOOLS[5].name not in registry.CORE:
            self.assertIn(ALL_TOOLS[5].name, names)     # the best match is included

    async def test_timer_trigger_always_offers_create_timer(self):
        qv = [0.0] * len(ALL_TOOLS)
        qv[0] = 1.0
        with patch.object(registry, "_embed", _fake_embed_factory(qv)):
            names = await registry.select_tool_names("set a timer for 5 minutes")
        self.assertIn("create_timer", names)

    async def test_failure_and_short_messages_offer_everything(self):
        async def boom(texts):
            raise RuntimeError("no network")
        with patch.object(registry, "_embed", boom):
            self.assertEqual(await registry.select_tool_names("who is my sister please"), [])
        self.assertEqual(await registry.select_tool_names("yes do"), [])      # two words: too little to rank on
        self.assertEqual(await registry.select_tool_names(""), [])

    async def test_enabled_only_when_flag_is_1(self):
        with patch.dict("os.environ", {"JARVIS_TOOL_REGISTRY": "1"}):
            self.assertTrue(registry.enabled())
        with patch.dict("os.environ", {"JARVIS_TOOL_REGISTRY": "0"}):
            self.assertFalse(registry.enabled())
        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(registry.enabled())


class GraphBindsOnlyTheSelectedTools(unittest.IsolatedAsyncioTestCase):
    async def _run(self, tool_names):
        from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
        from langchain_core.messages import AIMessage
        from backend import agent as agent_mod
        seen = {}

        class Fake(GenericFakeChatModel):
            def bind_tools(self, tools, **kwargs):
                seen["names"] = [t.name for t in tools]
                return self

        fake = Fake(messages=iter([AIMessage(content="ok")]))
        with patch.object(agent_mod, "ChatOpenAI", lambda **kw: fake):
            graph = agent_mod.build_graph()
        await graph.ainvoke({"messages": [("user", "hello there friend")], "system_prompt": "S", "user_id": "u", "tool_names": tool_names},
                            config={"configurable": {"thread_id": "t-registry"}})
        return seen["names"]

    async def test_subset_is_bound(self):
        names = await self._run(["search_my_memory", "create_timer"])
        self.assertEqual(sorted(names), ["create_timer", "request_more_tools", "search_my_memory"])   # the subset plus the safety net

    async def test_rescue_tool_is_offered_only_with_a_subset_and_unlocks_everything(self):
        from langchain_core.messages import HumanMessage, ToolMessage
        self.assertIn("request_more_tools", await self._run(["search_my_memory"]))        # offered next to a subset
        self.assertNotIn("request_more_tools", await self._run([]))                      # not offered when everything is shown
        self.assertFalse(registry.rescue_requested([HumanMessage(content="hi")]))
        self.assertTrue(registry.rescue_requested([HumanMessage(content="hi"), ToolMessage(content="ok", name="request_more_tools", tool_call_id="1")]))
        self.assertFalse(registry.rescue_requested([ToolMessage(content="ok", name="request_more_tools", tool_call_id="1"), HumanMessage(content="next")]))

    async def test_empty_or_unknown_names_bind_every_tool(self):
        self.assertEqual(len(await self._run([])), len(ALL_TOOLS))
        self.assertEqual(len(await self._run(["no_such_tool"])), len(ALL_TOOLS))


if __name__ == "__main__":
    unittest.main()
