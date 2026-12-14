"""UI pass C1: /agent tells the app which tool is running ("Checking your calendar...") and which ran. Only tool NAMES leave the server:
never arguments, never results. The shared turn (main.text_turn_events) yields ("tool", {...}) events; Telegram ignores them, so its
replies are unchanged. Offline: a fake graph stream with a tool call, no network."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from langchain_core.messages import AIMessageChunk, ToolMessage

from backend.auth import get_current_user
from backend.middleware import rate_limit
from backend.tests.support import A, CONVERSATION, Database, install_database, main, make_graph

SECRET_ARG = "synthetic-private-query"
SECRET_RESULT = "synthetic private calendar entry: dentist with Ada"


async def calendar_turn(*args, **kwargs):
    # The model asks for calendar_list (the call streams in pieces), the tool answers, then the model writes the reply.
    yield AIMessageChunk(content="", tool_call_chunks=[{"name": "calendar_list", "args": "", "id": "call_1", "index": 0}]), {"langgraph_node": "agent"}
    yield AIMessageChunk(content="", tool_call_chunks=[{"name": None, "args": f'{{"range": "{SECRET_ARG}"}}', "id": None, "index": 0}]), {"langgraph_node": "agent"}
    yield ToolMessage(content=SECRET_RESULT, name="calendar_list", tool_call_id="call_1"), {"langgraph_node": "tools"}
    yield AIMessageChunk(content="You have one appointment today."), {"langgraph_node": "agent"}


def events(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        if line.startswith("data: ") and line != "data: [DONE]":
            out.append(json.loads(line[6:]))
    return out


class ToolActivityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()
        install_database(self, self.db)
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        main.app.state.graph = make_graph()
        self.enterContext(patch.object(main, "cache_get", AsyncMock(return_value={"temporal": {"timezone": "UTC"}})))
        self.enterContext(patch.object(main, "get_user_profile", AsyncMock(return_value={})))
        self.enterContext(patch.object(main, "build_context", AsyncMock(return_value=SimpleNamespace(text="offline instructions"))))
        self.enterContext(patch.object(main, "mem0_remember", AsyncMock(return_value={"status": "no_change", "stored_count": 0, "detail": "x"})))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)

    async def post(self):
        with patch.object(main.app.state.graph, "astream", side_effect=calendar_turn):
            return await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "what's on today?"}]})

    async def test_the_stream_names_the_tool_when_it_starts_and_when_it_is_done_once_each(self):
        r = await self.post()
        tools = [e["tool"] for e in events(r.text) if "tool" in e]
        self.assertEqual(tools, [{"name": "calendar_list", "status": "start"}, {"name": "calendar_list", "status": "done"}])
        order = [next(iter(e)) for e in events(r.text)]
        self.assertLess(order.index("tool"), order.index("content"))            # the activity shows before the answer
        self.assertIn("data: [DONE]", r.text)

    async def test_never_the_arguments_or_the_result(self):
        r = await self.post()
        self.assertNotIn(SECRET_ARG, r.text)
        self.assertNotIn(SECRET_RESULT, r.text)
        self.assertNotIn("Ada", r.text)

    async def test_the_reply_and_what_is_saved_are_unchanged(self):
        r = await self.post()
        self.assertEqual("".join(e.get("content", "") for e in events(r.text)), "You have one appointment today.")
        self.assertEqual(self.db.rows["messages"][-1]["content"], "You have one appointment today.")

    async def test_telegram_gets_text_only(self):
        from backend import telegram_inbox
        with patch.object(main.app.state.graph, "astream", side_effect=calendar_turn):
            reply, tools = await telegram_inbox.run_shared_turn(A, CONVERSATION, "what's on today?")
        self.assertEqual(reply, "You have one appointment today.")
        self.assertEqual(tools, ["calendar_list"])


if __name__ == "__main__":
    unittest.main()
