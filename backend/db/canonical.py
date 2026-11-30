"""Dormant canonical conversation contract; no text/voice runtime wiring yet."""
from __future__ import annotations

import logging
from typing import Literal, NoReturn, Self
from uuid import UUID

from fastapi import HTTPException
from postgrest.exceptions import APIError
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, model_validator
from supabase import Client

from backend.db.postgres import get_supabase
from backend.ownership import require_owned_record

logger = logging.getLogger(__name__)
OperationState = Literal["accepted", "running", "completed", "failed", "unknown"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceEvent(Contract):
    source: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9:._-]+$")
    event_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9:._-]+$")
    modality: Literal["text", "voice"]


class UserTurn(SourceEvent):
    content: str = Field(min_length=1, max_length=16000)

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if not self.content.strip():
            raise ValueError("User content must not be blank")
        return self


class ToolCall(Contract):
    name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_]+$")
    arguments: dict[str, JsonValue]
    side_effecting: bool


class Provenance(Contract):
    origin: Literal["assistant", "tool", "vision"] = "assistant"
    references: list[UUID] = Field(default_factory=list, max_length=32)


class MessageEvent(SourceEvent):
    kind: Literal["assistant", "tool_calls", "tool_result"]
    content: str = Field(default="", max_length=16000)
    completion: Literal["complete", "interrupted"] = "complete"
    calls: list[ToolCall] = Field(default_factory=list, max_length=16)
    tool_call_id: UUID | None = None
    outcome: Literal["completed", "failed", "unknown"] | None = None
    provenance: Provenance = Field(default_factory=Provenance)

    @model_validator(mode="after")
    def relationships(self) -> Self:
        if self.kind == "tool_calls":
            if not self.calls or self.tool_call_id or self.outcome or self.completion != "complete":
                raise ValueError("Tool-call groups require calls and no result")
        elif self.kind == "tool_result":
            if self.calls or not self.tool_call_id or not self.outcome or self.completion != "complete":
                raise ValueError("Tool results require a call and explicit outcome")
        elif self.calls or self.tool_call_id or self.outcome or not self.content.strip():
            raise ValueError("Assistant messages require text and no tool relationships")
        return self


class CallRecord(ToolCall):
    id: UUID
    message_id: UUID
    turn_id: UUID
    ordinal: int = Field(ge=0)
    operation_id: UUID | None = None
    operation_state: OperationState | None = None

    @model_validator(mode="after")
    def operation_relationship(self) -> Self:
        if self.side_effecting != (self.operation_id is not None and self.operation_state is not None):
            raise ValueError("Missing operation identity/state")
        if not self.side_effecting and (self.operation_id or self.operation_state):
            raise ValueError("Read-only call has an unexpected operation")
        return self


class CommitReceipt(Contract):
    conversation_id: UUID
    user_id: UUID
    message_id: UUID
    turn_id: UUID
    sequence: int = Field(gt=0)
    revision: int = Field(gt=0)
    replayed: bool
    calls: list[CallRecord]

    @model_validator(mode="after")
    def call_relationships(self) -> Self:
        if len({call.id for call in self.calls}) != len(self.calls) or any(
            (call.message_id, call.turn_id, call.ordinal) != (self.message_id, self.turn_id, ordinal)
            for ordinal, call in enumerate(self.calls)
        ):
            raise ValueError("Invalid committed call relationships")
        return self


class HistoryCursor(Contract):
    """Read position only. Never a client-authoritative projection checkpoint."""

    conversation_id: UUID
    revision: int = Field(ge=0)
    after_sequence: int = Field(ge=0)


class MessageRecord(Contract):
    id: UUID
    turn_id: UUID
    sequence: int = Field(gt=0)
    role: Literal["user", "assistant", "tool"]
    kind: Literal["user", "assistant", "tool_calls", "tool_result"]
    content: str
    source: str
    event_id: str
    modality: Literal["text", "voice"]
    completion: Literal["complete", "interrupted"]
    tool_call_id: UUID | None
    outcome: Literal["completed", "failed", "unknown"] | None
    provenance: dict[str, JsonValue]
    calls: list[CallRecord]


class TurnRecord(Contract):
    id: UUID
    status: Literal["accepted", "running", "completed", "interrupted", "cancelled", "failed"]
    modality: Literal["text", "voice"]


class HistoryPage(Contract):
    conversation_id: UUID
    user_id: UUID
    revision: int = Field(ge=0)
    last_sequence: int = Field(ge=0)
    after_sequence: int = Field(ge=0)
    next_sequence: int = Field(ge=0)
    has_more: bool
    messages: list[MessageRecord]
    turns: list[TurnRecord]

    @property
    def cursor(self) -> HistoryCursor:
        return HistoryCursor(conversation_id=self.conversation_id, revision=self.revision,
                             after_sequence=self.next_sequence)

    @model_validator(mode="after")
    def ordering(self) -> Self:
        sequences = [message.sequence for message in self.messages]
        if sequences != sorted(set(sequences)) or any(
            value <= self.after_sequence or value > self.last_sequence for value in sequences
        ):
            raise ValueError("Invalid canonical ordering")
        expected = sequences[-1] if sequences else self.after_sequence
        if self.next_sequence != expected or self.after_sequence > self.last_sequence:
            raise ValueError("Invalid history cursor")
        if self.has_more != (self.next_sequence < self.last_sequence):
            raise ValueError("Invalid continuation flag")
        return self


def _rpc(db: Client, name: str, params: dict[str, JsonValue]) -> JsonValue:
    try:
        result = db.rpc(name, params).execute()
    except APIError as exc:
        code = {"PT404": 404, "PT409": 409, "PT422": 422}.get(exc.code, 503)
        detail = {404: "Record not found", 409: "Canonical history conflict; review or reload required",
                  422: "Invalid canonical event", 503: "Canonical storage unavailable"}[code]
        logger.warning("Canonical storage rejected %s (%s)", name, exc.code)
        raise HTTPException(code, detail) from None
    except Exception as exc:
        logger.error("Canonical storage failed (%s)", type(exc).__name__)
        raise HTTPException(503, "Canonical storage unavailable") from None
    if not result or not isinstance(result.data, dict):
        raise HTTPException(503, "Canonical storage response was not confirmed")
    return result.data


def _owned_db(user_id: UUID, conversation_id: UUID, db: Client | None) -> Client:
    client = db if db is not None else get_supabase()
    require_owned_record("conversations", str(conversation_id), str(user_id), db=client)
    return client


def create_conversation(user_id: UUID, *, db: Client | None = None) -> UUID:
    """Internal authenticated-server boundary; never adopts an existing ID."""
    client = db if db is not None else get_supabase()
    data = _rpc(client, "canonical_create_conversation", {"p_user_id": str(user_id)})
    try:
        if not isinstance(data, dict) or data.get("user_id") != str(user_id):
            raise ValueError("Owner mismatch")
        value = data.get("conversation_id")
        if not isinstance(value, str):
            raise ValueError("Missing conversation identity")
        return UUID(value)
    except ValueError:
        raise HTTPException(503, "Invalid canonical storage response") from None


def commit_event(user_id: UUID, conversation_id: UUID, event: UserTurn | MessageEvent,
                 *, turn_id: UUID | None = None, db: Client | None = None) -> CommitReceipt:
    """Persist only; never executes tools, updates checkpoints or invokes a model."""
    if isinstance(event, UserTurn) != (turn_id is None):
        raise HTTPException(422, "A response requires its canonical turn")
    client = _owned_db(user_id, conversation_id, db)
    payload = event.model_dump(mode="json")
    data = _rpc(client, "canonical_commit_event", {
        "p_user_id": str(user_id), "p_conversation_id": str(conversation_id),
        "p_turn_id": str(turn_id) if turn_id else None, "p_event": payload,
    })
    try:
        receipt = CommitReceipt.model_validate(data)
        if receipt.user_id != user_id or receipt.conversation_id != conversation_id:
            raise ValueError("Owner mismatch")
        if turn_id and receipt.turn_id != turn_id:
            raise ValueError("Turn mismatch")
        expected_calls = event.calls if isinstance(event, MessageEvent) else []
        actual_calls = [ToolCall(name=call.name, arguments=call.arguments, side_effecting=call.side_effecting)
                        for call in receipt.calls]
        if expected_calls != actual_calls:
            raise ValueError("Unconfirmed tool-call group")
        return receipt
    except (ValidationError, ValueError):
        logger.error("Invalid canonical commit receipt")
        raise HTTPException(503, "Invalid canonical storage response") from None


def read_history(user_id: UUID, conversation_id: UUID, *, cursor: HistoryCursor | None = None,
                 limit: int = 100, db: Client | None = None) -> HistoryPage:
    if isinstance(limit, bool) or not 1 <= limit <= 200 or (cursor and cursor.conversation_id != conversation_id):
        raise HTTPException(422, "Invalid history cursor or page size")
    client = _owned_db(user_id, conversation_id, db)
    data = _rpc(client, "canonical_read_history", {
        "p_user_id": str(user_id), "p_conversation_id": str(conversation_id),
        "p_after": cursor.after_sequence if cursor else 0,
        "p_revision": cursor.revision if cursor else None, "p_limit": limit,
    })
    try:
        page = HistoryPage.model_validate(data)
        if page.user_id != user_id or page.conversation_id != conversation_id:
            raise ValueError("Owner mismatch")
        if page.after_sequence != (cursor.after_sequence if cursor else 0):
            raise ValueError("Cursor mismatch")
        if cursor and page.revision != cursor.revision:
            raise ValueError("Snapshot revision mismatch")
        return page
    except (ValidationError, ValueError):
        logger.error("Invalid canonical history response")
        raise HTTPException(503, "Invalid canonical storage response") from None


def reconstruct_history(pages: list[HistoryPage]) -> list[MessageRecord]:
    """Validate complete provider-neutral history, not a LangGraph/LiveKit adapter."""
    def invalid() -> NoReturn:
        raise HTTPException(409, "Incomplete or ambiguous canonical history")

    if not pages:
        invalid()
    first = pages[0]
    position = 0
    messages: list[MessageRecord] = []
    turns: dict[UUID, TurnRecord] = {}
    for index, page in enumerate(pages):
        if (page.user_id, page.conversation_id, page.revision, page.last_sequence) != (
            first.user_id, first.conversation_id, first.revision, first.last_sequence
        ) or page.after_sequence != position or (index < len(pages) - 1 and not page.has_more):
            invalid()
        for turn in page.turns:
            if turn.id in turns and turns[turn.id] != turn:
                invalid()
            turns[turn.id] = turn
        messages.extend(page.messages)
        position = page.next_sequence
    if pages[-1].has_more or position != first.last_sequence:
        invalid()

    identities: set[UUID] = set()
    events: set[tuple[str, str]] = set()
    started: set[UUID] = set()
    calls: dict[UUID, CallRecord] = {}
    results: set[UUID] = set()
    operations: set[UUID] = set()
    endings: dict[UUID, str] = {}
    for message in messages:
        if message.id in identities or (message.source, message.event_id) in events or message.turn_id not in turns:
            invalid()
        if message.turn_id in endings:
            invalid()
        if message.completion == "interrupted" and message.kind != "assistant":
            invalid()
        references = message.provenance.get("references", [])
        if not isinstance(references, list):
            invalid()
        try:
            if any(not isinstance(value, str) or UUID(value) not in identities for value in references):
                invalid()
        except ValueError:
            invalid()
        identities.add(message.id)
        events.add((message.source, message.event_id))
        if message.kind == "user":
            if message.turn_id in started or message.role != "user" or not message.content.strip():
                invalid()
            started.add(message.turn_id)
        elif message.turn_id not in started:
            invalid()
        if message.kind == "tool_calls":
            if message.role != "assistant" or not message.calls:
                invalid()
            for ordinal, call in enumerate(message.calls):
                if call.id in calls or (call.turn_id, call.message_id, call.ordinal) != (
                    message.turn_id, message.id, ordinal
                ):
                    invalid()
                if call.operation_id:
                    if call.operation_id in operations:
                        invalid()
                    operations.add(call.operation_id)
                calls[call.id] = call
        elif message.calls:
            invalid()
        if message.kind == "tool_result":
            call = calls.get(message.tool_call_id) if message.tool_call_id else None
            if not call or call.turn_id != message.turn_id or call.id in results or message.role != "tool":
                invalid()
            if message.outcome not in ("completed", "failed"):
                invalid()
            if call.side_effecting and call.operation_state != message.outcome:
                invalid()
            results.add(call.id)
        elif message.tool_call_id or message.outcome:
            invalid()
        if message.kind == "assistant" and (message.role != "assistant" or not message.content.strip()):
            invalid()
        if message.kind == "assistant":
            endings[message.turn_id] = message.completion
    if set(calls) != results:
        invalid()
    for turn_id in started:
        expected = {"completed": "complete", "interrupted": "interrupted"}.get(turns[turn_id].status)
        if endings.get(turn_id) != expected:
            invalid()
    return messages
