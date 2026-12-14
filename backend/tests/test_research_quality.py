"""Research quality (2026-12-14): package versions from the registries, source ranking (aggregators and forks down), and the labelled
general-knowledge fallback for STABLE topics only. Offline: registries are httpx.MockTransport, the graph uses scripted deps."""
import json
import unittest

import httpx
from langgraph.checkpoint.memory import MemorySaver

from backend import source_rank
from backend.research import graph as research, versions
from backend.research.deps import Deps
from backend.tests.test_research import Script, web_script

PYPI = {"info": {"version": "1.3.3", "project_urls": {"Source": "https://github.com/langchain-ai/langgraph"}},
        "releases": {"1.3.3": [{"upload_time_iso_8601": "2026-12-10T09:00:00Z"}]}}
RELEASE = {"tag_name": "langgraph==1.3.3", "published_at": "2026-12-10T09:05:00Z", "html_url": "https://github.com/langchain-ai/langgraph/releases/tag/langgraph==1.3.3"}


def registry_client(seen=None):
    def handler(request):
        (seen if seen is not None else []).append(str(request.url))
        u = str(request.url)
        if u == "https://pypi.org/pypi/langgraph/json":
            return httpx.Response(200, json=PYPI)
        if u == "https://registry.npmjs.org/react/latest":
            return httpx.Response(200, json={"version": "19.3.1", "repository": {"url": "git+https://github.com/facebook/react.git"}})
        if u == "https://api.github.com/repos/langchain-ai/langgraph/releases/latest":
            return httpx.Response(200, json=RELEASE)
        if u == "https://api.github.com/repos/facebook/react/releases/latest":
            return httpx.Response(404, json={})
        if u.startswith("https://api.github.com/repos/facebook/react/tags"):
            return httpx.Response(200, json=[{"name": "v19.3.1"}])
        return httpx.Response(404, json={})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class PackageQuestions(unittest.TestCase):
    def test_which_questions_are_package_version_questions(self):
        self.assertEqual(versions.package_of("What is the latest LangGraph version?"), ("langgraph", ""))
        self.assertEqual(versions.package_of("Research the latest LangGraph release"), ("langgraph", ""))
        self.assertEqual(versions.package_of("What is the latest version of FastAPI?"), ("fastapi", ""))
        self.assertEqual(versions.package_of("What is the latest version of the react npm package?"), ("react", "npm"))
        self.assertEqual(versions.package_of("What is the latest version of the openai Python package?"), ("openai", "pypi"))
        for q in ("What is the latest version of Python?", "latest iOS release", "compare Mem0 and Zep", "who is the CEO of OpenAI"):
            self.assertIsNone(versions.package_of(q), q)


class Lookups(unittest.IsolatedAsyncioTestCase):
    async def test_pypi_and_the_canonical_github_release(self):
        lk = await versions.lookup("langgraph", "", http=registry_client())
        self.assertEqual((lk.version, lk.released, lk.registry, lk.github_repo, lk.github_tag), ("1.3.3", "2026-12-10", "PyPI", "langchain-ai/langgraph", "langgraph==1.3.3"))
        text = versions.answer_text(lk)
        self.assertIn("**1.3.3** on PyPI, released 2026-12-10 [1]", text)
        self.assertIn("1. [PyPI: langgraph 1.3.3](https://pypi.org/project/langgraph/1.3.3/)", text)
        self.assertIn("2. [GitHub releases: langchain-ai/langgraph]", text)

    async def test_npm_with_tags_when_there_are_no_releases(self):
        lk = await versions.lookup("react", "npm", http=registry_client())
        self.assertEqual((lk.version, lk.registry, lk.github_repo, lk.github_tag), ("19.3.1", "npm", "facebook/react", "v19.3.1"))

    async def test_unknown_package_is_none_never_a_guess(self):
        self.assertIsNone(await versions.lookup("no-such-thing-xyz", "", http=registry_client()))

    async def test_the_chat_tool(self):
        from unittest.mock import patch
        from backend.tools.version_tools import package_version

        real = versions.lookup

        async def fake_lookup(name, eco="", http=None):
            return await real(name, eco, http=registry_client())
        with patch.object(versions, "lookup", fake_lookup):
            self.assertIn("**1.3.3**", await package_version.ainvoke({"package": "LangGraph"}))
            self.assertIn("do not guess", await package_version.ainvoke({"package": "nope-xyz"}))


class Ranking(unittest.TestCase):
    def test_aggregators_below_everything_and_forks_below_the_canonical_org(self):
        q = "Research the latest LangGraph release"
        self.assertEqual(source_rank.authority("https://releasebot.io/updates/langgraph", True, q), -1)
        self.assertEqual(source_rank.authority("https://patchwire.dev/langgraph", False, q), -1)
        self.assertEqual(source_rank.authority("https://github.com/langchain-ai/langgraph/releases", True, q), 2)
        self.assertEqual(source_rank.authority("https://github.com/someone/langgraph-fork", True, q), 0)
        self.assertEqual(source_rank.authority("https://pypi.org/project/langgraph/", True, q), 2)
        self.assertEqual(source_rank.authority("https://langchain-ai.github.io/langgraph/", True, q), 2)
        self.assertEqual(source_rank.authority("https://github.com/anyone/anything", False, "how do tides work"), 2, "no product named: unchanged")


class GraphVersions(unittest.IsolatedAsyncioTestCase):
    async def test_a_version_question_is_answered_from_the_registries_with_no_web_search(self):
        s = web_script()

        async def versions_dep(goal):
            return await versions.latest_answer(goal, http=registry_client())
        deps = Deps(llm_json=s.llm, search=s.search, fetch=s.fetch, memory=s.memory, versions=versions_dep)
        g = research.build_research_graph(deps, MemorySaver())
        cfg = {"configurable": {"thread_id": "v"}}
        await g.ainvoke(research.initial_input("u1", "Research the latest LangGraph release"), cfg)
        st = (await g.aget_state(cfg)).values
        self.assertEqual((st["status"], st["route"]), ("answered", "registry"))
        self.assertIn("1.3.3", st["answer"])
        self.assertEqual(s.searches, [])
        self.assertEqual(s.calls, [], "no model call either")
        self.assertTrue({e["url"] for e in st["ledger"]} <= set(st["fetched"]))

    async def test_aggregators_are_never_read(self):
        s = web_script()
        s.results = [{"title": "LangGraph releases", "url": "https://releasebot.io/langgraph", "snippet": "s"}] + s.results
        g = research.build_research_graph(s.deps(), MemorySaver())
        cfg = {"configurable": {"thread_id": "a"}}
        await g.ainvoke(research.initial_input("u1", "When was Acme Robotics founded?"), cfg)
        self.assertNotIn("https://releasebot.io/langgraph", s.fetches)


class Fallback(unittest.IsolatedAsyncioTestCase):
    async def run_empty(self, goal, answer):
        s = web_script(extract={"claims": []}, answer={"answer": answer})
        g = research.build_research_graph(s.deps(), MemorySaver())
        cfg = {"configurable": {"thread_id": goal[:20]}}
        await g.ainvoke(research.initial_input("u1", goal), cfg)
        return (await g.aget_state(cfg)).values, s

    async def test_a_stable_comparison_falls_back_to_a_labelled_table(self):
        table = "| Tool | Kind |\n|---|---|\n| Mem0 | memory layer |\n| Letta | agent runtime |\n| Zep | memory service |"
        st, s = await self.run_empty("Compare Mem0, Letta and Zep in a table", table)
        self.assertEqual(st["status"], "general")
        self.assertTrue(st["answer"].startswith(research.GENERAL_LABEL))
        self.assertIn("|---|", st["answer"])
        self.assertNotIn("Sources:", st["answer"])
        system = next(u for step, u in s.calls if step == "answer")
        self.assertTrue(system)

    async def test_volatile_questions_never_fall_back(self):
        for goal in ("Who is the current CEO of OpenAI?", "What is the price of an iPhone 17?", "What is the latest Python release?",
                     "What does the new EU AI law require?"):
            st, _ = await self.run_empty(goal, "Something from memory.")
            self.assertEqual(st["status"], "not_found", goal)
            self.assertNotIn(research.GENERAL_LABEL, st["answer"], goal)

    def test_volatility_and_table_detection(self):
        for q in ("Explain the difference between RAG and fine-tuning", "What are the best open-source agent memory frameworks?",
                  "Compare Mem0, Letta and Zep in a table", "How does a vector database work?"):
            self.assertTrue(research.is_stable(q), q)
        for q in ("When was Acme Robotics founded?", "Where is the national museum?", "Who is the current CEO of OpenAI?",
                  "What is the latest LangGraph version?", "How much does a Tesla cost?"):
            self.assertFalse(research.is_stable(q), q)
        self.assertTrue(research.wants_table("Compare LangGraph, CrewAI and AutoGen"))


if __name__ == "__main__":
    unittest.main()
