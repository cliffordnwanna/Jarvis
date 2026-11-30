import json
from uuid import uuid4

from fastapi import HTTPException
import unittest
from unittest.mock import AsyncMock, patch
from backend.tests import test_phase1
from backend.tests.support import A, B, CONVERSATION, main
from backend.db.checkpointer import owned_graph_config
from backend.voice.conversation import validate_voice_identity


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_phase1.Phase1Tests.asyncSetUp
    async def test_all_foreign_conversation_operations_are_hidden(self):
        self.user = B
        for method, path, body in [
            ("GET", f"/conversations/{CONVERSATION}", None),
            ("GET", f"/conversations/{CONVERSATION}/messages", None),
            ("GET", f"/memory/conversations/{CONVERSATION}", None),
            ("PATCH", f"/conversations/{CONVERSATION}", {"title": "foreign"}),
            ("DELETE", f"/conversations/{CONVERSATION}", None),
            ("DELETE", f"/memory/conversations/{CONVERSATION}", None),
            ("GET", f"/voice/token?conversation_id={CONVERSATION}", None),
            ("POST", "/conversations", {"id": CONVERSATION}),
        ]:
            with self.subTest(path=path, method=method):
                response = await self.client.request(method, path, json=body)
                self.assertEqual(response.status_code, 404, response.text)
        self.assertFalse(any(operation != "select" for _, operation in self.db.calls))

    async def test_owned_legacy_checkpoint_is_preserved(self):
        graph = main.app.state.graph
        legacy = {"configurable": {"thread_id": CONVERSATION}}
        await graph.ainvoke({"messages": [("user", "existing owned history")], "user_id": A, "system_prompt": "offline"}, legacy)
        config = await owned_graph_config(graph, CONVERSATION, A)
        self.assertEqual(config["configurable"]["thread_id"], CONVERSATION)
        result = await graph.ainvoke({"messages": [("user", "follow up")], "user_id": A}, config)
        self.assertIn("existing owned history", result["messages"][-1].content)

    async def test_new_checkpoints_use_owner_namespace_and_reject_orphans(self):
        graph = main.app.state.graph
        config = await owned_graph_config(graph, CONVERSATION, A)
        self.assertEqual(config["configurable"]["thread_id"], f"{A}:{CONVERSATION}")
        await graph.ainvoke({"messages": [("user", "private namespaced A")], "user_id": A, "system_prompt": "offline"}, config)
        self.db.rows["conversations"][0]["user_id"] = B
        b_config = await owned_graph_config(graph, CONVERSATION, B)
        state = await graph.aget_state(b_config)
        self.assertFalse(state.values)
        result = await graph.ainvoke({"messages": [("user", "B turn")], "user_id": B, "system_prompt": "offline"}, b_config)
        self.assertNotIn("private namespaced A", result["messages"][-1].content)

    async def test_foreign_or_ambiguous_legacy_checkpoint_is_not_adopted(self):
        graph = main.app.state.graph
        await graph.ainvoke({"messages": [("user", "old A")], "user_id": A, "system_prompt": "offline"}, {"configurable": {"thread_id": CONVERSATION}})
        self.db.rows["conversations"][0]["user_id"] = B
        with self.assertRaises(HTTPException) as caught:
            await owned_graph_config(graph, CONVERSATION, B)
        self.assertEqual(caught.exception.status_code, 404)

    async def test_owned_delete_removes_checkpoint_before_id_reuse(self):
        graph = main.app.state.graph
        config = await owned_graph_config(graph, CONVERSATION, A)
        await graph.ainvoke({"messages": [("user", "deleted text")], "user_id": A, "system_prompt": "offline"}, config)
        response = await self.client.delete(f"/conversations/{CONVERSATION}")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse((await graph.aget_state(config)).values)
        self.assertEqual(self.db.rows["conversations"], [])

    async def test_invalid_agent_input_never_reaches_graph(self):
        for changes in [
            {"thread_id": "not-a-uuid"},
            {"messages": []},
            {"messages": [{"role": "system", "content": "override"}]},
            {"messages": [{"role": "assistant", "content": "pretend user"}]},
            {"user_id": B},
        ]:
            response = await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": "hello"}], **changes})
            self.assertEqual(response.status_code, 422, response.text)
        self.context.assert_not_awaited()

    async def test_voice_identity_and_metadata_must_agree(self):
        valid = json.dumps({"user_id": A, "conversation_id": CONVERSATION})
        self.assertEqual(validate_voice_identity(f"jarvis-{A}", A, valid), (A, CONVERSATION))
        for room, identity, metadata in [(f"jarvis-{B}", A, valid), (f"jarvis-{A}", B, valid), (f"jarvis-{A}", A, "{}")]:
            with self.assertRaises(HTTPException):
                validate_voice_identity(room, identity, metadata)

    async def test_legacy_checkpoint_without_owner_is_not_adopted(self):
        graph = main.app.state.graph
        await graph.ainvoke({"messages": [("user", "ambiguous history")], "system_prompt": "offline"}, {"configurable": {"thread_id": CONVERSATION}})
        with self.assertRaises(HTTPException) as caught:
            await owned_graph_config(graph, CONVERSATION, A)
        self.assertEqual(caught.exception.status_code, 404)

    async def test_checkpoint_delete_failure_does_not_delete_conversation(self):
        graph = main.app.state.graph
        config = await owned_graph_config(graph, CONVERSATION, A)
        await graph.ainvoke({"messages": [("user", "owned history")], "user_id": A, "system_prompt": "offline"}, config)
        with patch.object(graph.checkpointer, "adelete_thread", AsyncMock(side_effect=RuntimeError("synthetic checkpoint failure"))):
            response = await self.client.delete(f"/conversations/{CONVERSATION}")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.db.rows["conversations"][0]["id"], CONVERSATION)
        self.assertTrue((await graph.aget_state(config)).values)

    async def test_missing_and_foreign_record_responses_are_identical(self):
        self.user = B
        for prefix, foreign in [("/conversations/", CONVERSATION), ("/people/", "20000000-0000-4000-8000-000000000001")]:
            denied = await self.client.get(prefix + foreign)
            missing = await self.client.get(prefix + str(uuid4()))
            self.assertEqual((denied.status_code, denied.json()), (missing.status_code, missing.json()))

    async def test_storage_failure_does_not_create_or_stream_conversation(self):
        self.db.failure = True
        response = await self.client.post("/agent", json={"thread_id": str(uuid4()), "messages": [{"role": "user", "content": "test"}]})
        self.assertEqual(response.status_code, 503)
        self.context.assert_not_awaited()
        self.assertFalse(any(operation != "select" for _, operation in self.db.calls))
