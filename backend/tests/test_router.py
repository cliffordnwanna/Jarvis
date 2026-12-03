import json
import os
import unittest
from unittest.mock import patch

import httpx

from backend.auth import get_current_user
from backend.middleware import rate_limit
from backend.research import router
from backend.tests.support import A, CONVERSATION, Database, install_database, main, make_graph


class ClassifyTests(unittest.TestCase):
    def test_the_labelled_public_set_has_no_chat_message_sent_to_deep_by_the_rules(self):
        path = os.path.join(os.path.dirname(__file__), "..", "..", "eval", "router_messages.example.jsonl")
        for line in open(path, encoding="utf-8"):
            row = json.loads(line)
            if row["label"] == "chat":
                self.assertNotEqual(router.classify(row["text"])[0], "deep", row["text"])

    def test_explicit_research_phrases_go_deep_and_memory_or_tools_never_do(self):
        self.assertEqual(router.classify("Research the salary range for a data engineer")[0], "deep")
        self.assertEqual(router.classify("Compare Deepgram and AssemblyAI pricing for speech to text")[0], "deep")
        for text in ("Remind me to look up the latest news at 6pm", "What is my sister's name?", "Set a timer for 10 minutes",
                     "What do you know about my goals?", "Call Emeka", "Convert 50 pounds to naira"):
            self.assertEqual(router.classify(text)[0], "chat", text)

    def test_deep_prefix_forces_deep_and_is_removed(self):
        self.assertEqual(router.classify("/deep what is my sister's name")[0], "deep")
        self.assertEqual(router.strip_prefix("/deep  who maintains Mem0"), "who maintains Mem0")

    def test_an_outside_factual_question_is_ambiguous_but_a_personal_one_is_not(self):
        self.assertEqual(router.classify("Who founded Tesla, Inc. and in what year?")[0], "ambiguous")
        self.assertEqual(router.classify("Where did I put the keys that you know about?")[0], "chat")


class DecideTests(unittest.IsolatedAsyncioTestCase):
    async def test_ambiguous_uses_the_classifier_and_any_failure_means_chat(self):
        text = "Who founded Tesla, Inc. and in what year?"

        async def says_deep(_): return "deep"
        async def boom(_): raise RuntimeError("down")
        self.assertEqual((await router.decide(text, says_deep))[0], "deep")
        self.assertEqual((await router.decide(text, boom))[0], "chat")
        self.assertEqual((await router.decide(text, None))[0], "chat")

    async def test_rules_decide_without_calling_the_classifier(self):
        async def never(_): raise AssertionError("should not be called")
        self.assertEqual((await router.decide("Research X and cite sources", never))[0], "deep")
        self.assertEqual((await router.decide("Remind me at 6", never))[0], "chat")

    async def test_the_classifier_sees_the_owners_notes_only_when_the_question_names_something(self):
        seen = []

        async def nano(t): seen.append(t); return "chat"
        async def memory(_): return ["BodyBalance is a gym tenant of mine"]
        await router.decide("Who is the first tenant of BodyBalance?", nano, memory)
        self.assertIn("BodyBalance is a gym tenant", seen[0])


class AgentHandoffTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()
        install_database(self, self.db)
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        main.app.state.graph = make_graph()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)

    async def _post(self, text, env):
        from backend.tests.test_research import web_script
        main.app.state.research_graph = None
        self.addCleanup(setattr, main.app.state, "research_graph", None)
        with patch.dict("os.environ", env), patch("backend.research.deps.live", return_value=web_script().deps()):
            return await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": text}]})

    async def test_a_research_turn_is_answered_by_deep_when_both_flags_are_on(self):
        r = await self._post("Research when Acme Robotics was founded and cite sources", {"JARVIS_RESEARCH": "1", "JARVIS_DEEP_AUTO": "1"})
        self.assertIn('"progress"', r.text)
        self.assertIn("founded in 1987 [1]", r.text)

    async def test_nothing_changes_with_either_flag_off(self):
        for env in ({"JARVIS_RESEARCH": "1", "JARVIS_DEEP_AUTO": ""}, {"JARVIS_RESEARCH": "", "JARVIS_DEEP_AUTO": "1"}):
            r = await self._post("Research when Acme Robotics was founded and cite sources", env)
            self.assertNotIn('"progress"', r.text)

    async def test_a_memory_or_tool_turn_stays_in_chat_with_the_flags_on(self):
        r = await self._post("Remind me to look up the latest news at 6pm", {"JARVIS_RESEARCH": "1", "JARVIS_DEEP_AUTO": "1"})
        self.assertNotIn('"progress"', r.text)


if __name__ == "__main__":
    unittest.main()
