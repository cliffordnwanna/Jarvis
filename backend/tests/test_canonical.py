"""Offline contract tests. Database transaction/constraint assertions live in canonical.sql."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

from backend.tests.support import A, B, CONVERSATION, Database
from fastapi import HTTPException
from postgrest.exceptions import APIError
from pydantic import ValidationError
from supabase import Client

from backend.db.canonical import (
    HistoryCursor, HistoryPage, MessageEvent, ToolCall, UserTurn,
    commit_event, create_conversation, read_history, reconstruct_history,
)


def history_fixture():
    turn, user_message, group, result1, result2, answer, call1, call2, operation = [str(uuid4()) for _ in range(9)]
    base = {"turn_id": turn, "source": "test-session", "modality": "text", "completion": "complete",
            "tool_call_id": None, "outcome": None, "provenance": {"origin": "assistant", "references": []}, "calls": []}
    messages = [{**copy.deepcopy(base), "id": identity, "sequence": i, "event_id": f"event-{i}",
                 "role": role, "kind": kind, "content": content}
                for i, (identity, role, kind, content) in enumerate([
                    (user_message, "user", "user", "Look up a goal and create a reminder"),
                    (group, "assistant", "tool_calls", ""),
                    (result1, "tool", "tool_result", "Goal found"),
                    (result2, "tool", "tool_result", "Reminder confirmed"),
                    (answer, "assistant", "assistant", "Reminder created"),
                ], 1)]
    messages[1]["calls"] = [
        {"id": call1, "message_id": group, "turn_id": turn, "ordinal": 0,
         "name": "get_goals", "arguments": {}, "side_effecting": False,
         "operation_id": None, "operation_state": None},
        {"id": call2, "message_id": group, "turn_id": turn, "ordinal": 1,
         "name": "create_reminder", "arguments": {"text": "Prepare"}, "side_effecting": True,
         "operation_id": operation, "operation_state": "completed"},
    ]
    for message, call in zip(messages[2:4], [call1, call2]):
        message.update(tool_call_id=call, outcome="completed")
    return {"conversation_id": CONVERSATION, "user_id": A, "revision": 5, "last_sequence": 5,
            "after_sequence": 0, "next_sequence": 5, "has_more": False, "messages": messages,
            "turns": [{"id": turn, "status": "completed", "modality": "text"}]}


class CanonicalTests(unittest.TestCase):
    def setUp(self):
        self.storage = Database()
        self.db = MagicMock(spec=Client)
        self.db.table.side_effect = self.storage.table
        self.user, self.conversation = UUID(A), UUID(CONVERSATION)
        self.event = UserTurn(source="text", event_id="request-1", modality="text", content="hello")

    def reply(self, data):
        self.db.rpc.return_value.execute.return_value = SimpleNamespace(data=data)

    def receipt(self):
        return {"conversation_id": CONVERSATION, "user_id": A, "message_id": str(uuid4()),
                "turn_id": str(uuid4()), "sequence": 1, "revision": 1, "replayed": False, "calls": []}

    def test_foreign_read_turn_message_and_operation_intent_fail_before_rpc(self):
        calls = [ToolCall(name="create_reminder", arguments={}, side_effecting=True)]
        response = MessageEvent(source="voice-session", event_id="tool-event", modality="voice",
                                kind="tool_calls", calls=calls)
        for action in [lambda: read_history(UUID(B), self.conversation, db=self.db),
                       lambda: commit_event(UUID(B), self.conversation, self.event, db=self.db),
                       lambda: commit_event(UUID(B), self.conversation, response, turn_id=uuid4(), db=self.db)]:
            with self.subTest(action=action), self.assertRaises(HTTPException) as caught:
                action()
            self.assertEqual(caught.exception.status_code, 404)
        self.db.rpc.assert_not_called()

    def test_missing_parent_and_storage_failure_never_write(self):
        self.storage.rows["conversations"] = []
        with self.assertRaises(HTTPException) as caught:
            commit_event(self.user, self.conversation, self.event, db=self.db)
        self.assertEqual(caught.exception.status_code, 404)
        self.storage.failure = True
        with self.assertRaises(HTTPException) as caught:
            read_history(self.user, self.conversation, db=self.db)
        self.assertEqual(caught.exception.status_code, 503)
        self.db.rpc.assert_not_called()

    def test_events_cannot_supply_ownership_ids_sequence_or_cursors(self):
        for key in ["user_id", "conversation_id", "turn_id", "message_id", "sequence", "revision", "cursor"]:
            with self.subTest(key=key), self.assertRaises(ValidationError):
                UserTurn.model_validate({**self.event.model_dump(), key: str(uuid4())})

    def test_event_relationship_validation_prevents_fabricated_results(self):
        base = {"source": "text", "event_id": "e1", "modality": "text"}
        for fields in [{"kind": "tool_result", "content": "success"},
                       {"kind": "tool_calls", "calls": []},
                       {"kind": "assistant", "content": "hello", "tool_call_id": str(uuid4())},
                       {"kind": "tool_result", "tool_call_id": str(uuid4()), "outcome": "accepted"}]:
            with self.subTest(fields=fields), self.assertRaises(ValidationError):
                MessageEvent.model_validate({**base, **fields})

    def test_receipt_uses_server_identity_and_one_atomic_rpc(self):
        data = self.receipt()
        self.reply(data)
        receipt = commit_event(self.user, self.conversation, self.event, db=self.db)
        self.assertEqual(str(receipt.message_id), data["message_id"])
        self.db.rpc.assert_called_once_with("canonical_commit_event", {
            "p_user_id": A, "p_conversation_id": CONVERSATION, "p_turn_id": None,
            "p_event": self.event.model_dump(mode="json"),
        })
        self.assertFalse(any(operation != "select" for _, operation in self.storage.calls))

    def test_duplicate_delivery_preserves_event_identity_and_server_receipt(self):
        data = self.receipt()
        self.reply(data)
        first = commit_event(self.user, self.conversation, self.event, db=self.db)
        self.reply({**data, "replayed": True})
        second = commit_event(self.user, self.conversation, self.event, db=self.db)
        self.assertEqual((first.message_id, first.turn_id, first.sequence, first.revision),
                         (second.message_id, second.turn_id, second.sequence, second.revision))
        self.assertTrue(second.replayed)
        self.assertEqual(self.db.rpc.call_args_list[0], self.db.rpc.call_args_list[1])

    def test_conflicting_event_and_legacy_conflict_propagate_without_fallback(self):
        self.db.rpc.return_value.execute.side_effect = APIError({"code": "PT409", "message": "synthetic conflict"})
        for action in [lambda: commit_event(self.user, self.conversation, self.event, db=self.db),
                       lambda: read_history(self.user, self.conversation, db=self.db)]:
            with self.assertRaises(HTTPException) as caught:
                action()
            self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.db.rpc.call_count, 2)

    def test_invalid_storage_confirmation_and_foreign_receipts_fail_closed(self):
        for data in [None, [], {}, {**self.receipt(), "user_id": B}, {**self.receipt(), "sequence": 0}]:
            self.reply(data)
            with self.subTest(data=data), self.assertRaises(HTTPException) as caught:
                commit_event(self.user, self.conversation, self.event, db=self.db)
            self.assertEqual(caught.exception.status_code, 503)

    def test_missing_migration_is_unavailable_not_legacy_fallback(self):
        self.db.rpc.return_value.execute.side_effect = APIError({"code": "PGRST202", "message": "function missing"})
        with self.assertRaises(HTTPException) as caught:
            read_history(self.user, self.conversation, db=self.db)
        self.assertEqual(caught.exception.status_code, 503)

    def test_create_never_accepts_or_adopts_existing_conversation_id(self):
        new_id = uuid4()
        self.reply({"conversation_id": str(new_id), "user_id": A})
        self.assertEqual(create_conversation(self.user, db=self.db), new_id)
        self.db.rpc.assert_called_once_with("canonical_create_conversation", {"p_user_id": A})

    def test_cursor_uses_server_revision_and_rejects_other_conversation(self):
        fixture = history_fixture()
        first = {**fixture, "messages": fixture["messages"][:2], "next_sequence": 2, "has_more": True}
        self.reply(first)
        page = read_history(self.user, self.conversation, limit=2, db=self.db)
        self.reply({**fixture, "after_sequence": 2, "messages": fixture["messages"][2:]})
        second = read_history(self.user, self.conversation, cursor=page.cursor, db=self.db)
        self.assertEqual(second.cursor.after_sequence, 5)
        self.assertEqual(self.db.rpc.call_args.args[1]["p_revision"], 5)
        with self.assertRaises(HTTPException) as caught:
            read_history(self.user, self.conversation,
                         cursor=HistoryCursor(conversation_id=uuid4(), revision=5, after_sequence=2), db=self.db)
        self.assertEqual(caught.exception.status_code, 422)

    def test_changed_revision_is_rejected_even_if_provider_returns_success(self):
        data = history_fixture()
        self.reply(data)
        with self.assertRaises(HTTPException) as caught:
            read_history(self.user, self.conversation,
                         cursor=HistoryCursor(conversation_id=self.conversation, revision=4, after_sequence=0), db=self.db)
        self.assertEqual(caught.exception.status_code, 503)

    def test_invalid_server_order_or_cursor_is_not_silently_sorted(self):
        for change in [lambda d: d["messages"].reverse(),
                       lambda d: d["messages"][1].update(sequence=1),
                       lambda d: d.update(next_sequence=4),
                       lambda d: d.update(has_more=True)]:
            data = history_fixture()
            change(data)
            self.reply(data)
            with self.assertRaises(HTTPException) as caught:
                read_history(self.user, self.conversation, db=self.db)
            self.assertEqual(caught.exception.status_code, 503)

    def test_multiple_calls_and_individual_results_reconstruct_across_pages(self):
        data = history_fixture()
        pages = [HistoryPage.model_validate({**data, "messages": data["messages"][:3], "next_sequence": 3, "has_more": True}),
                 HistoryPage.model_validate({**data, "after_sequence": 3, "messages": data["messages"][3:]})]
        messages = reconstruct_history(pages)
        self.assertEqual([message.sequence for message in messages], [1, 2, 3, 4, 5])
        self.assertEqual([message.tool_call_id for message in messages[2:4]],
                         [call.id for call in messages[1].calls])
        self.assertTrue(messages[1].calls[1].operation_id)

    def test_unrelated_call_turn_missing_group_and_unknown_fail_closed(self):
        for change in [lambda d: d["messages"][2].update(tool_call_id=str(uuid4())),
                       lambda d: d["messages"][1]["calls"][0].update(turn_id=str(uuid4())),
                       lambda d: d["messages"][1].update(calls=[]),
                       lambda d: d["messages"][3].update(outcome="unknown"),
                       lambda d: d["messages"][1]["calls"][1].update(operation_state="unknown"),
                       lambda d: d["messages"][3].update(tool_call_id=d["messages"][2]["tool_call_id"])]:
            data = history_fixture()
            change(data)
            with self.assertRaises(HTTPException) as caught:
                reconstruct_history([HistoryPage.model_validate(data)])
            self.assertEqual(caught.exception.status_code, 409)

    def test_legacy_messages_are_not_guessed_into_canonical_records(self):
        data = history_fixture()
        data["messages"] = [{"role": "user", "content": "old SQL text", "created_at": "2026-01-01"}]
        self.reply(data)
        with self.assertRaises(HTTPException) as caught:
            read_history(self.user, self.conversation, db=self.db)
        self.assertEqual(caught.exception.status_code, 503)

    def test_incomplete_or_mixed_revision_pages_cannot_reconstruct(self):
        data = history_fixture()
        first = HistoryPage.model_validate({**data, "messages": data["messages"][:2], "next_sequence": 2, "has_more": True})
        second = HistoryPage.model_validate({**data, "after_sequence": 2, "revision": 6, "messages": data["messages"][2:]})
        for pages in [[first], [second], [first, second], []]:
            with self.subTest(pages=len(pages)), self.assertRaises(HTTPException) as caught:
                reconstruct_history(pages)
            self.assertEqual(caught.exception.status_code, 409)

    def test_interruption_and_provenance_survive_reconstruction(self):
        data = history_fixture()
        data["messages"][-1].update(completion="interrupted", provenance={"origin": "assistant", "references": [data["messages"][3]["id"]]})
        data["turns"][0]["status"] = "interrupted"
        messages = reconstruct_history([HistoryPage.model_validate(data)])
        self.assertEqual(messages[-1].completion, "interrupted")
        self.assertEqual(messages[-1].provenance["references"], [data["messages"][3]["id"]])

    def test_completion_state_must_match_committed_assistant_output(self):
        data = history_fixture()
        data["turns"][0]["status"] = "interrupted"
        with self.assertRaises(HTTPException) as caught:
            reconstruct_history([HistoryPage.model_validate(data)])
        self.assertEqual(caught.exception.status_code, 409)

    def test_missing_committed_calls_are_not_a_successful_receipt(self):
        draft = MessageEvent(source="voice", event_id="tool-1", modality="voice", kind="tool_calls",
                             calls=[ToolCall(name="create_reminder", arguments={}, side_effecting=True)])
        receipt = self.receipt()
        self.reply(receipt)
        with self.assertRaises(HTTPException) as caught:
            commit_event(self.user, self.conversation, draft, turn_id=UUID(receipt["turn_id"]), db=self.db)
        self.assertEqual(caught.exception.status_code, 503)

    def test_same_text_under_different_event_ids_is_not_locally_deduplicated(self):
        first_receipt = self.receipt()
        self.reply(first_receipt)
        first = commit_event(self.user, self.conversation, self.event, db=self.db)
        self.reply({**self.receipt(), "sequence": 2, "revision": 2})
        second = commit_event(self.user, self.conversation,
                              UserTurn(source="text", event_id="request-2", modality="text", content="hello"), db=self.db)
        self.assertNotEqual(first.message_id, second.message_id)
        self.assertEqual([call.args[1]["p_event"]["event_id"] for call in self.db.rpc.call_args_list],
                         ["request-1", "request-2"])

    def test_foreign_or_future_provenance_reference_is_rejected(self):
        data = history_fixture()
        data["messages"][-1]["provenance"]["references"] = [str(uuid4())]
        with self.assertRaises(HTTPException) as caught:
            reconstruct_history([HistoryPage.model_validate(data)])
        self.assertEqual(caught.exception.status_code, 409)
