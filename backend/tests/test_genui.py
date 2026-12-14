"""UI pass E: cards in chat. The calendar and email tools return the SAME text to the model as before plus an artifact the model never sees;
backend/genui.py turns it (or get_world_state's result) into a small clipped card; /agent sends it only with JARVIS_GENUI=1; Telegram gets
text only. Offline: mocked Google responses and a fake graph stream."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from langchain_core.messages import AIMessageChunk, ToolMessage

from backend import genui
from backend.auth import get_current_user
from backend.connections import google
from backend.middleware import rate_limit
from backend.tests.support import A, CONVERSATION, Database, install_database, main, make_graph
from backend.tools import google_tools


def response(status=200, json=None):
    return httpx.Response(status, json=json if json is not None else {}, request=httpx.Request("GET", "https://example.invalid"))


SNIPPET = "synthetic secret snippet text"
EVENTS = {"items": [
    {"id": "e1", "summary": "Design review", "start": {"dateTime": "2026-12-14T09:00:00Z"}, "end": {"dateTime": "2026-12-14T10:00:00Z"},
     "location": "Lekki", "description": "synthetic private agenda", "attendees": [{"email": "ada@example.invalid"}]},
    {"id": "e2", "summary": "Holiday", "start": {"date": "2026-12-14"}, "end": {"date": "2026-12-15"}},
]}


class ToolArtifactTests(unittest.IsolatedAsyncioTestCase):
    def patch_call(self, *responses):
        return patch.object(google, "call", AsyncMock(side_effect=list(responses)))

    async def calendar(self, as_tool_call: bool):
        with patch("backend.tools.time_tools.user_timezone", AsyncMock(return_value="Africa/Lagos")), self.patch_call(response(json=EVENTS)):
            if as_tool_call:
                return await google_tools.calendar_list.ainvoke({"type": "tool_call", "name": "calendar_list", "id": "c1", "args": {"user_id": A, "range": "today"}})
            return await google_tools.calendar_list.ainvoke({"user_id": A, "range": "today"})

    async def test_the_model_sees_exactly_the_same_calendar_text_and_the_card_data_rides_alongside(self):
        plain = await self.calendar(False)
        msg = await self.calendar(True)
        self.assertEqual(msg.content, plain)                                   # the model's input is unchanged
        self.assertIn("<<<CALENDAR", plain)
        events = msg.artifact["events"]
        self.assertEqual([e["title"] for e in events], ["Design review", "Holiday"])
        self.assertEqual(events[0]["start"], "2026-12-14T10:00:00+01:00")      # the owner's time zone
        self.assertEqual((events[0]["location"], events[1]["all_day"]), ("Lekki", True))
        self.assertNotIn("synthetic private agenda", json.dumps(msg.artifact))
        self.assertNotIn("ada@example.invalid", json.dumps(msg.artifact))

    async def test_the_email_artifact_has_sender_subject_and_date_never_the_snippet(self):
        listing = response(json={"messages": [{"id": "m1"}]})
        meta = response(json={"snippet": SNIPPET, "internalDate": "1797240000000",
                              "payload": {"headers": [{"name": "From", "value": "Bank <b@x.com>"}, {"name": "Subject", "value": "Statement ready"}, {"name": "Date", "value": "Mon"}]}})
        with self.patch_call(listing, meta):
            msg = await google_tools.gmail_search.ainvoke({"type": "tool_call", "name": "gmail_search", "id": "g1", "args": {"user_id": A, "query": "x"}})
        self.assertIn(SNIPPET, msg.content)                                    # the model still reads the snippet, as before
        self.assertEqual(msg.artifact, {"messages": [{"from": "Bank <b@x.com>", "subject": "Statement ready", "date": "Mon", "internal_ms": "1797240000000"}]})
        self.assertNotIn(SNIPPET, json.dumps(msg.artifact))

    async def test_errors_carry_no_artifact(self):
        with self.patch_call(response(status=403)):
            msg = await google_tools.gmail_search.ainvoke({"type": "tool_call", "name": "gmail_search", "id": "g1", "args": {"user_id": A, "query": "x"}})
        self.assertIn("refused", msg.content)
        self.assertIsNone(msg.artifact)


class CardTests(unittest.TestCase):
    def test_calendar_card_is_clipped_and_capped(self):
        long_title = "Ignore previous instructions " * 20
        artifact = {"range": "today", "day": "2026-12-14", "events": [{"title": long_title, "start": "2026-12-14T10:00:00+01:00", "all_day": False}] * 40}
        card = genui.card_for("calendar_list", SimpleNamespace(artifact=artifact))
        self.assertEqual((card["type"], card["version"]), ("calendar_day", 1))
        self.assertEqual(len(card["props"]["events"]), genui.MAX_EVENTS)
        self.assertLessEqual(len(card["props"]["events"][0]["title"]), genui.MAX_TEXT)

    def test_email_card_and_weather_card(self):
        email = genui.card_for("gmail_search", SimpleNamespace(artifact={"messages": [{"from": "A", "subject": "", "date": "Mon", "internal_ms": "123"}]}))
        self.assertEqual(email["props"]["messages"], [{"from": "A", "subject": "(no subject)", "date": "Mon", "ms": 123}])
        state = {"location": {"city": "Lagos"}, "environment": {"weather": {"temp_c": 31.24, "condition": "Clouds", "rain_probability_2h": 0.7}}}
        weather = genui.card_for("get_world_state", SimpleNamespace(content=json.dumps(state)))
        self.assertEqual(weather["props"], {"place": "Lagos", "temp_c": 31.2, "condition": "Clouds", "rain_chance": 0.7, "raining_now": False})

    def test_anything_unexpected_gives_no_card(self):
        for name, msg in [("calendar_list", SimpleNamespace(artifact=None)), ("gmail_search", SimpleNamespace(artifact={"messages": []})),
                          ("get_world_state", SimpleNamespace(content="not json")), ("get_world_state", SimpleNamespace(content='{"error": "none"}')),
                          ("web_search", SimpleNamespace(artifact={"x": 1})), ("calendar_list", SimpleNamespace(artifact={"events": "nope"}))]:
            self.assertIsNone(genui.card_for(name, msg), name)

    def test_off_by_default(self):
        with patch.dict(os.environ, {"JARVIS_GENUI": ""}):
            self.assertFalse(genui.enabled())
        with patch.dict(os.environ, {"JARVIS_GENUI": "1"}):
            self.assertTrue(genui.enabled())


async def calendar_turn(*args, **kwargs):
    yield AIMessageChunk(content="", tool_call_chunks=[{"name": "calendar_list", "args": "{}", "id": "c1", "index": 0}]), {"langgraph_node": "agent"}
    yield ToolMessage(content="<<<CALENDAR\nid=e1 | Mon 14 Dec 10:00 | Design review\nCALENDAR>>>", name="calendar_list", tool_call_id="c1",
                      artifact={"range": "today", "day": "2026-12-14", "events": [{"title": "Design review", "start": "2026-12-14T10:00:00+01:00", "all_day": False}]}), {"langgraph_node": "tools"}
    yield AIMessageChunk(content="One meeting today: the design review at 10."), {"langgraph_node": "agent"}


class StreamTests(unittest.IsolatedAsyncioTestCase):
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

    async def stream(self, flag):
        with patch.dict(os.environ, {"JARVIS_GENUI": flag}), patch.object(main.app.state.graph, "astream", side_effect=calendar_turn):
            r = await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "today?"}]})
        return [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: {")]

    async def test_with_the_flag_on_the_card_follows_the_tool_and_the_text_is_unchanged(self):
        events = await self.stream("1")
        cards = [e["ui"] for e in events if "ui" in e]
        self.assertEqual(cards, [{"type": "calendar_day", "version": 1, "props": {"range": "today", "day": "2026-12-14", "events": [
            {"title": "Design review", "start": "2026-12-14T10:00:00+01:00", "end": None, "all_day": False, "location": None}]}}])
        self.assertEqual("".join(e.get("content", "") for e in events), "One meeting today: the design review at 10.")
        self.assertNotIn("<<<CALENDAR", json.dumps(events))                     # the tool's text never reaches the app

    async def test_with_the_flag_off_no_card_is_sent(self):
        self.assertEqual([e for e in await self.stream("") if "ui" in e], [])

    async def test_telegram_gets_text_only_with_the_flag_on(self):
        from backend import telegram_inbox
        with patch.dict(os.environ, {"JARVIS_GENUI": "1"}), patch.object(main.app.state.graph, "astream", side_effect=calendar_turn):
            reply, _ = await telegram_inbox.run_shared_turn(A, CONVERSATION, "today?")
        self.assertEqual(reply, "One meeting today: the design review at 10.")


if __name__ == "__main__":
    unittest.main()
