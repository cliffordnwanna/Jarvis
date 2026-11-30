import unittest
from copy import deepcopy
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from backend.tests import test_phase1
from backend.tests.support import A, B, PERSON, CONVERSATION
from backend.tools import relationship_tools, world_tools, goal_tools
from backend.ownership import attach_owned_people


class OwnedRecordTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_phase1.Phase1Tests.asyncSetUp

    async def test_all_foreign_person_operations_have_no_side_effects(self):
        self.user = B
        original = deepcopy(self.db.rows)
        with patch.object(relationship_tools, "embed_text", AsyncMock()) as embed, patch.object(relationship_tools, "extract_facts_from_note", AsyncMock()) as facts:
            for method, suffix, body in [
                ("GET", "", None), ("GET", "/notes", None), ("GET", "/events", None),
                ("PATCH", "", {"name": "new"}), ("DELETE", "", None),
                ("POST", "/notes", {"content": "foreign note"}),
                ("POST", "/events", {"event_type": "call", "title": "foreign", "scheduled_at": "2027-01-01T10:00:00Z"}),
                ("POST", "/log", {"interaction_type": "call"}),
            ]:
                with self.subTest(method=method, suffix=suffix):
                    response = await self.client.request(method, f"/people/{PERSON}{suffix}", json=body)
                    self.assertEqual(response.status_code, 404, response.text)
            response = await self.client.get(f"/people/suggest-message/{PERSON}")
            self.assertEqual(response.status_code, 404)
            embed.assert_not_awaited()
            facts.assert_not_awaited()
        self.assertEqual(self.db.rows, original)

    async def test_foreign_parent_reminder_and_nudge_rejected(self):
        self.user = B
        response = await self.client.post("/reminders", json={"person_id": PERSON, "title": "test", "scheduled_at": "2027-01-01T10:00:00Z"})
        self.assertEqual(response.status_code, 404)
        with self.assertRaises(HTTPException):
            await world_tools.send_nudge.ainvoke({"user_id": B, "person_id": PERSON, "message": "test", "nudge_type": "general"})
        self.assertFalse(any(operation != "select" for _, operation in self.db.calls))

    async def test_owned_person_hides_mismatched_child_records(self):
        self.db.rows["relationship_notes"] = [
            {"id": "owned", "user_id": A, "person_id": PERSON, "content": "own note"},
            {"id": "foreign", "user_id": B, "person_id": PERSON, "content": "foreign note"},
        ]
        response = await self.client.get(f"/people/{PERSON}")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([row["content"] for row in response.json()["recent_notes"]], ["own note"])

    async def test_poisoned_event_never_hydrates_foreign_person(self):
        with self.assertRaises(HTTPException):
            attach_owned_people([{"user_id": B, "person_id": PERSON}], B, db=self.db)

    async def test_goal_nudge_and_reminder_mutations_reject_foreign_ids(self):
        for table in ("goals", "nudge_history", "relationship_events"):
            self.db.rows[table] = [{"id": PERSON, "user_id": A}]
        self.user = B
        for method, path, body in [
            ("PATCH", f"/goals/{PERSON}", {"title": "foreign"}),
            ("DELETE", f"/goals/{PERSON}", None),
            ("POST", f"/goals/{PERSON}/touch", None),
            ("DELETE", f"/nudges/{PERSON}", None),
            ("POST", f"/nudges/{PERSON}/action", None),
            ("DELETE", f"/reminders/{PERSON}", None),
        ]:
            response = await self.client.request(method, path, json=body)
            self.assertEqual(response.status_code, 404, response.text)
        for action in ("touch", "complete"):
            with self.assertRaises(HTTPException):
                await goal_tools.manage_goal.ainvoke({"user_id": B, "goal_id": PERSON, "action": action})

    async def test_summary_uses_parent_and_child_owner(self):
        from backend.context.builder import _get_conversation_summary
        self.db.rows["conversation_summaries"] = [{"conversation_id": CONVERSATION, "user_id": B, "summary": "foreign"}]
        self.assertIsNone(_get_conversation_summary(CONVERSATION, A, self.db))
        self.assertIsNone(_get_conversation_summary(CONVERSATION, B, self.db))

    async def test_owned_child_cannot_reference_foreign_parent_on_mutation(self):
        self.user = B
        for table in ("relationship_events", "nudge_history"):
            self.db.rows[table] = [{"id": CONVERSATION, "user_id": B, "person_id": PERSON}]
        original = deepcopy(self.db.rows)
        for method, path in [("DELETE", f"/reminders/{CONVERSATION}"), ("DELETE", f"/nudges/{CONVERSATION}"), ("POST", f"/nudges/{CONVERSATION}/action"), ("DELETE", "/nudges")]:
            response = await self.client.request(method, path)
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.db.rows, original)

    async def test_general_note_search_rejects_poisoned_parent(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        self.db.rows["relationship_notes"] = [{"id": CONVERSATION, "user_id": B, "person_id": PERSON, "content": "poisoned"}]
        rpc = Mock(return_value=SimpleNamespace(execute=lambda: SimpleNamespace(data=self.db.rows["relationship_notes"])))
        with patch.object(self.db, "rpc", rpc, create=True), patch.object(relationship_tools, "embed_text", AsyncMock(return_value=[0.1])):
            result = await relationship_tools.hybrid_search_notes("synthetic", B)
        self.assertNotIn("poisoned", str(result))

    async def test_structured_memory_same_slug_is_account_scoped(self):
        from backend.memory import file_tools
        self.db.rows["memory_files"] = [
            {"id": "a", "user_id": A, "slug": "facts", "category": "facts", "title": "A", "content": "A old fact", "version": 1, "updated_at": "2026-01-01"},
            {"id": "b", "user_id": B, "slug": "facts", "category": "facts", "title": "B", "content": "B private fact", "version": 1, "updated_at": "2026-01-01"},
        ]
        other = deepcopy(self.db.rows["memory_files"][1])
        args = {"user_id": A, "slug": "facts", "category": "facts"}
        result = await file_tools.read_memory_file_tool.ainvoke(args)
        self.assertIn("A old fact", result)
        self.assertNotIn("B private fact", result)
        result = await file_tools.update_memory_file_tool.ainvoke({**args, "old_line": "A old fact", "new_line": "A new fact [previously: A old fact]"})
        self.assertIn("Updated", result)
        result = await file_tools.append_to_memory_file_tool.ainvoke({**args, "new_fact": "A extra fact"})
        self.assertIn("Appended", result)
        self.assertEqual(self.db.rows["memory_files"][1], other)
        before = deepcopy(self.db.rows)
        result = await file_tools.update_memory_file_tool.ainvoke({**args, "old_line": "missing", "new_line": "bad update"})
        self.assertIn("Update failed", result)
        self.assertEqual(self.db.rows, before)

    async def test_parent_delete_cannot_cascade_into_foreign_children(self):
        for table, parent_key, parent, path in [
            ("relationship_notes", "person_id", PERSON, f"/people/{PERSON}"),
            ("relationship_events", "person_id", PERSON, f"/people/{PERSON}"),
            ("interaction_log", "person_id", PERSON, f"/people/{PERSON}"),
            ("nudge_history", "person_id", PERSON, f"/people/{PERSON}"),
            ("messages", "conversation_id", CONVERSATION, f"/conversations/{CONVERSATION}"),
        ]:
            with self.subTest(table=table):
                self.db.rows[table] = [{"id": "foreign-child", "user_id": B, parent_key: parent}]
                original = deepcopy(self.db.rows)
                response = await self.client.delete(path)
                self.assertEqual(response.status_code, 404)
                # Empty-table SELECTs in the synthetic database may add empty keys.
                for name, rows in original.items():
                    self.assertEqual(self.db.rows[name], rows)
                self.db.rows[table] = []
