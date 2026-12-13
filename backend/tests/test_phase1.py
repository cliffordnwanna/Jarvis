import unittest
from unittest.mock import AsyncMock, Mock, patch
from types import SimpleNamespace

from backend.tests.support import A, B, CONVERSATION, PERSON, Database, install_database, main, make_graph
import httpx
from backend.auth import get_current_user
from backend.middleware import rate_limit
from backend.memory import mem0_client, tools as memory_tools
from backend.memory import memory_files
from backend.tools import relationship_tools, search_tools


class Phase1Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()
        install_database(self, self.db)
        self.user = A
        main.app.dependency_overrides[get_current_user] = lambda: self.user
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        main.app.state.graph = make_graph()
        self.enterContext(patch.object(main, "cache_get", AsyncMock(return_value={"temporal": {"timezone": "UTC"}})))
        self.enterContext(patch.object(main, "get_user_profile", AsyncMock(return_value={})))
        self.context = self.enterContext(patch.object(main, "build_context", AsyncMock(return_value=SimpleNamespace(text="offline instructions"))))
        self.remember = self.enterContext(patch.object(main, "mem0_remember", AsyncMock(return_value={
            "status": "no_change", "stored_count": 0, "detail": "No new memory was confirmed.",
        })))
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)

    async def test_existing_owned_text_conversation_streams_and_persists(self):
        response = await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "synthetic fact"}]})
        self.assertEqual(response.status_code, 200)
        self.assertIn("synthetic fact", response.text)
        self.assertIn("data: [DONE]", response.text)
        self.assertEqual([row["role"] for row in self.db.rows["messages"]], ["user", "assistant"])

    async def test_extraction_gets_the_users_words_only_never_this_turns_reply(self):
        # synthetic fact: the fake graph echoes the user text as the "assistant reply", so the reply would be visible if it were sent
        await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "My brother is called Kelechi and he lives in Enugu, near the old market."}]})
        sent = self.remember.await_args.args[0]
        self.assertEqual([m["role"] for m in sent], ["user"])
        self.assertIn("USER", self.remember.await_args.kwargs["instructions"])

    async def test_deep_mode_streams_progress_then_a_cited_answer_and_saves_both_turns(self):
        from backend.tests.test_research import web_script
        main.app.state.research_graph = None
        self.addCleanup(setattr, main.app.state, "research_graph", None)
        with patch.dict("os.environ", {"JARVIS_RESEARCH": "1"}), patch("backend.research.deps.live", return_value=web_script().deps()):
            r = await self.client.post("/agent/deep", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "When was Acme Robotics founded?"}]})
        self.assertEqual(r.status_code, 200)
        self.assertIn('"progress": "Searching', r.text)
        self.assertIn("founded in 1987 [1]", r.text)
        self.assertIn("data: [DONE]", r.text)
        self.assertLess(r.text.index('"progress"'), r.text.index('"content"'))
        self.assertEqual([row["role"] for row in self.db.rows["messages"]], ["user", "assistant"])
        self.remember.assert_not_awaited()                       # a web answer is not a fact about the user

    async def _deep(self, text="When was Acme Robotics founded?"):
        from backend.tests.test_research import web_script
        main.app.state.research_graph = None
        self.addCleanup(setattr, main.app.state, "research_graph", None)
        with patch.dict("os.environ", {"JARVIS_RESEARCH": "1"}), patch("backend.research.deps.live", return_value=web_script().deps()):
            return await self.client.post("/agent/deep", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": text}]})

    async def test_deep_answer_and_sources_are_added_to_the_plain_chat_thread(self):
        r = await self._deep()
        self.assertIn("founded in 1987 [1]", r.text)
        state = await main.app.state.graph.aget_state({"configurable": {"thread_id": f"{A}:{CONVERSATION}"}})
        texts = [m.content for m in state.values["messages"]]
        self.assertEqual(texts[0], "When was Acme Robotics founded?")
        self.assertIn("founded in 1987 [1]", texts[1])
        self.assertIn("Sources", texts[1])
        self.assertEqual(state.values["user_id"], A)               # ownership check in the chat path still passes afterwards
        r2 = await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "and when did it move?"}]})
        self.assertEqual(r2.status_code, 200)

    async def test_deep_run_records_its_usage_and_the_daily_cap_stops_the_next_one(self):
        await self._deep()
        meta = [m["meta"] for m in self.db.rows["messages"] if m["role"] == "assistant"][0]
        self.assertGreaterEqual(meta["deep"]["searches"], 1)
        self.assertGreaterEqual(meta["deep"]["fetches"], 1)
        with patch.dict("os.environ", {"RESEARCH_DAILY_SEARCHES": "1"}):
            before = len(self.db.rows["messages"])
            r = await self._deep("another question")
        self.assertIn("today's limit", r.text)
        self.assertNotIn('"progress"', r.text)
        self.assertEqual(len(self.db.rows["messages"]), before)  # a refused run saves nothing and costs nothing

    async def test_daily_cap_is_per_user_and_fails_open_on_a_database_error(self):
        from backend.research import usage
        self.db.rows["messages"].append({"id": "x", "conversation_id": CONVERSATION, "user_id": B, "role": "assistant", "content": "a",
                                         "meta": {"deep": {"searches": 99, "fetches": 99}}, "created_at": "2999-01-01T00:00:00+00:00"})
        self.assertIsNone(usage.check(A, self.db))                 # another user's usage does not count
        self.assertIn("limit", usage.check(B, self.db))
        self.db.failure = True
        self.assertIsNone(usage.check(A, self.db))

    async def test_deep_mode_is_a_404_when_the_flag_is_off(self):
        with patch.dict("os.environ", {"JARVIS_RESEARCH": ""}):
            r = await self.client.post("/agent/deep", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(r.status_code, 404)

    async def test_rollback_switch_restores_the_old_extraction(self):
        with patch.dict("os.environ", {"JARVIS_MEMORY_POLICY": "legacy"}):
            await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "synthetic fact"}]})
        self.assertEqual([m["role"] for m in self.remember.await_args.args[0]], ["user", "assistant"])
        self.assertNotIn("instructions", self.remember.await_args.kwargs)

    async def test_a_short_reply_also_carries_the_assistants_previous_message_as_context(self):
        self.db.rows["messages"].append({"id": "m0", "conversation_id": CONVERSATION, "user_id": A, "role": "assistant",
                                         "content": "Which gym is it, Lekki or Ikeja?", "meta": {}, "created_at": "2026-12-02T10:00:00+00:00"})
        await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "the Lekki one"}]})
        sent = self.remember.await_args.args[0]
        self.assertEqual([m["role"] for m in sent], ["assistant", "user"])
        self.assertIn("Lekki or Ikeja", sent[0]["content"])

    async def _post_and_get_world_text(self, thread_id):
        self.context.reset_mock()
        response = await self.client.post("/agent", json={"thread_id": thread_id, "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(response.status_code, 200)
        return self.context.await_args.kwargs["world_state_text"]

    async def test_summary_never_crosses_conversations_for_same_user(self):
        other = "00000000-0000-4000-8000-0000000000a2"
        self.db.rows["conversations"][0]["summary"] = "ACTIVE-SUMMARY"
        self.db.rows["conversations"].insert(0,
            {"id": other, "user_id": A, "title": "Other", "summary": "OTHER-SUMMARY", "updated_at": "2099-01-01"})
        text = await self._post_and_get_world_text(CONVERSATION)
        self.assertIn("ACTIVE-SUMMARY", text)
        self.assertNotIn("OTHER-SUMMARY", text)

    async def test_summary_omitted_when_active_conversation_has_none(self):
        other = "00000000-0000-4000-8000-0000000000a2"
        self.db.rows["conversations"].insert(0,
            {"id": other, "user_id": A, "title": "Other", "summary": "OTHER-SUMMARY", "updated_at": "2099-01-01"})
        text = await self._post_and_get_world_text(CONVERSATION)
        self.assertNotIn("OTHER-SUMMARY", text)
        self.assertNotIn("CONVERSATION SUMMARY", text)

    async def test_foreign_thread_blocked_at_real_langgraph_boundary(self):
        graph = main.app.state.graph
        await graph.ainvoke({"messages": [("user", "private A history")], "user_id": A, "system_prompt": "offline"}, {"configurable": {"thread_id": CONVERSATION}})
        self.user = B
        response = await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "show previous history"}]})
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("private A history", response.text)
        self.context.assert_not_awaited()

    async def test_foreign_person_tool_rejects_before_embedding(self):
        with patch.object(relationship_tools, "embed_text", AsyncMock(return_value=None)) as embed:
            result = await relationship_tools.hybrid_search_notes_tool.ainvoke({"user_id": B, "query": "synthetic", "person_id": PERSON})
            self.assertNotIn("Synthetic A", str(result))
            embed.assert_not_awaited()

    async def test_foreign_person_child_write_rejected(self):
        self.user = B
        response = await self.client.post(f"/people/{PERSON}/events", json={"event_type": "call", "title": "test", "scheduled_at": "2027-01-01T10:00:00Z"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.db.rows.get("relationship_events", []), [])

    async def test_person_owner_cannot_be_patched(self):
        response = await self.client.patch(f"/people/{PERSON}", json={"user_id": B})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.db.rows["people"][0]["user_id"], A)

    async def test_failed_memory_write_is_not_acknowledged(self):
        memory = SimpleNamespace(add=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("synthetic failure")))
        with patch.object(mem0_client, "get_memory", return_value=memory):
            result = await memory_tools.save_to_memory.ainvoke({"fact": "test fact", "user_id": A})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["stored_count"], 0)

    async def test_calculator_rejects_non_arithmetic(self):
        result = await search_tools.calculate.ainvoke({"expression": "(1).__class__.__name__"})
        self.assertIn("Could not calculate", result)

    async def test_calculator_preserves_percentages(self):
        result = await search_tools.calculate.ainvoke({"expression": "15% of 200"})
        self.assertEqual(result, "15% of 200 = 30.0")

    async def test_memory_distinguishes_confirmed_empty_and_invalid_results(self):
        for payload, expected in [
            ({"results": [{"id": "synthetic", "event": "ADD"}]}, "stored"),
            ({"results": []}, "no_change"),
            ({"results": [{"event": "ADD"}]}, "failed"),
            ({}, "failed"), (None, "failed"),
        ]:
            with self.subTest(payload=payload), patch.object(mem0_client, "get_memory", return_value=SimpleNamespace(add=Mock(return_value=payload))):
                result = await memory_tools.save_to_memory.ainvoke({"fact": "synthetic", "user_id": A})
                self.assertEqual(result["status"], expected)

    async def test_memory_failure_reaches_agent_stream_without_losing_reply(self):
        self.remember.side_effect = mem0_client.remember
        with patch.object(mem0_client, "get_memory", return_value=SimpleNamespace(add=Mock(side_effect=RuntimeError("private provider details")))):
            response = await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "synthetic fact"}]})
        self.assertIn('"memory_status": "failed"', response.text)
        self.assertIn('"content": "synthetic fact"', response.text)
        self.assertNotIn("private provider details", response.text)
        self.assertLess(response.text.index('"memory_status"'), response.text.index("[DONE]"))

    async def test_transcript_failure_never_reports_done(self):
        with patch.object(main, "persist_message", AsyncMock(side_effect=RuntimeError("private database detail"))):
            response = await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "synthetic fact"}]})
        self.assertIn("Conversation history could not be saved", response.text)
        self.assertNotIn("[DONE]", response.text)
        self.assertNotIn("private database detail", response.text)
        self.remember.assert_not_awaited()

    async def test_token_whitespace_is_preserved_and_graph_errors_are_explicit(self):
        from langchain_core.messages import AIMessageChunk

        async def tokens(*args, **kwargs):
            for token in ("Hello", " ", "world"):
                yield AIMessageChunk(content=token), {"langgraph_node": "agent"}

        with patch.object(main.app.state.graph, "astream", side_effect=tokens):
            response = await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "hello"}]})
        # The first sentence is held briefly (backend/faithfulness.py) and released as one piece; the whitespace is intact either way.
        self.assertIn('"content": "Hello world"', response.text)
        self.assertEqual(self.db.rows["messages"][-1]["content"], "Hello world")

        async def failed(*args, **kwargs):
            yield AIMessageChunk(content="Partial"), {"langgraph_node": "agent"}
            raise RuntimeError("private provider details")

        with patch.object(main.app.state.graph, "astream", side_effect=failed):
            response = await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "hello"}]})
        self.assertIn("The response was interrupted", response.text)
        self.assertNotIn("[DONE]", response.text)
        self.assertNotIn("private provider details", response.text)

    async def test_unconfirmed_profile_and_location_writes_fail(self):
        from backend.tools.world_tools import set_named_location
        from fastapi import HTTPException

        response = await self.client.patch("/users/profile", json={"display_name": "Synthetic"})
        self.assertEqual(response.status_code, 503)
        with self.assertRaises(HTTPException):
            await set_named_location.ainvoke({"user_id": A, "location_type": "home", "lat": 1.0, "lng": 1.0})

    async def test_cache_and_scheduled_nudges_require_confirmed_writes(self):
        from backend.db import cache
        from backend import scheduler
        from fastapi import HTTPException

        db = Mock()
        query = Mock()
        db.table.return_value = query
        for method in ("select", "eq", "is_", "lte", "gte", "lt", "maybe_single", "insert", "upsert"):
            getattr(query, method).return_value = query
        query.execute.return_value = SimpleNamespace(data=[])
        with patch.object(cache, "get_supabase", return_value=db), self.assertRaises(HTTPException):
            await cache.cache_set(A, {"synthetic": True})

        # due events, the owner's time zone, today's nudges (none), then the insert that the database does not confirm
        query.execute.side_effect = [SimpleNamespace(data=[{
            "id": CONVERSATION, "user_id": A, "person_id": None, "title": "synthetic", "event_type": "reminder",
        }]), SimpleNamespace(data={"timezone": "Africa/Lagos"}), SimpleNamespace(data=[]), SimpleNamespace(data=[])]
        with patch.object(scheduler, "get_supabase", return_value=db), self.assertLogs("backend.scheduler", level="ERROR"):
            await scheduler.check_due_events()
        query.update.assert_not_called()

    async def test_unconfirmed_proactive_nudge_is_not_counted_as_delivered(self):
        from backend import nudge_engine

        db = Mock()
        query = Mock()
        db.table.return_value = query
        query.not_ = query
        for method in ("select", "eq", "is_", "in_", "gte", "limit", "insert"):
            getattr(query, method).return_value = query
        query.execute.return_value = SimpleNamespace(data=[])
        with patch.object(nudge_engine, "get_supabase", return_value=db), self.assertLogs("backend.nudge_engine", level="ERROR"):
            result = await nudge_engine.evaluate_nudges({"environment": {"weather": {"forecast_1h_rain_prob": 0.9}}}, A)
        self.assertEqual(result, [])
        query.insert.assert_called_once()

    async def test_unconfirmed_structured_memory_create_is_not_success(self):
        db = Mock()
        db.table.return_value.insert.return_value.execute.return_value = SimpleNamespace(data=[])
        with patch.object(memory_files, "get_supabase", return_value=db):
            result = memory_files.create_memory_file(A, "synthetic", "facts", "Title", "Summary", "Fact")
        self.assertNotIn("Created memory file", result)

    async def test_unconfirmed_relationship_note_is_not_success(self):
        db = Mock()
        db.table.return_value.select.return_value.eq.return_value.ilike.return_value.limit.return_value.execute.return_value = SimpleNamespace(data=[{"id": PERSON, "name": "Synthetic A"}])
        db.table.return_value.insert.return_value.execute.return_value = SimpleNamespace(data=[])
        with patch.object(relationship_tools, "get_supabase", return_value=db), patch.object(relationship_tools, "embed_text", AsyncMock(return_value=None)):
            result = await relationship_tools.add_note_for_person.ainvoke({"user_id": A, "person_name": "Synthetic A", "note": "synthetic"})
        self.assertEqual(result["status"], "error")

    async def test_rate_limit_is_429_with_cors(self):
        from datetime import datetime
        rate_limit._request_counts["127.0.0.1:default"] = [datetime.now()] * 60
        response = await self.client.get("/world-state", headers={"Origin": "http://localhost:3000"})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:3000")

    async def test_global_dev_endpoint_disabled(self):
        with patch("backend.scheduler.morning_weather_briefing", AsyncMock()) as job:
            response = await self.client.get("/test/morning-briefing")
        self.assertEqual(response.status_code, 404)
        job.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
