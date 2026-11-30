"""Ownership checks for service-role database access."""
import logging
from uuid import UUID

from fastapi import HTTPException
from postgrest.exceptions import APIError

from backend.db.postgres import get_supabase

logger = logging.getLogger(__name__)


def written_row(result) -> dict:
    if not result or not result.data:
        raise HTTPException(503, "Write was not confirmed")
    return result.data[0]


def attach_owned_people(rows: list[dict], user_id: str, *, db=None) -> list[dict]:
    """Never hydrate a foreign parent from a pre-existing inconsistent child row."""
    db = db if db is not None else get_supabase()
    for row in rows:
        if row.get("user_id") != user_id:
            raise HTTPException(503, "Stored ownership mismatch")
        person_id = row.get("person_id")
        person = require_owned_record("people", person_id, user_id, db=db) if person_id else None
        row["people"] = {"id": person["id"], "name": person["name"]} if person else None
    return rows


def record_uuid(value: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(422, "Invalid record ID") from None


def require_safe_cascade(table: str, record_id: str, user_id: str, *, db) -> None:
    """Do not cascade-delete another owner's pre-existing inconsistent rows."""
    children = {
        "people": [(name, "person_id") for name in ("relationship_notes", "relationship_events", "interaction_log", "nudge_history")],
        "conversations": [("messages", "conversation_id")],
    }
    for child, foreign_key in children[table]:
        result = db.table(child).select("id").eq(foreign_key, record_id).neq("user_id", user_id).limit(1).execute()
        if result and result.data:
            logger.error("Cascade rejected: inconsistent ownership in %s", child)
            raise HTTPException(404, "Record not found")


def require_owned_record(table: str, record_id: str, user_id: str, *, db=None) -> dict:
    record_id = record_uuid(record_id)
    db = db if db is not None else get_supabase()
    try:
        result = db.table(table).select("*").eq("id", record_id).eq("user_id", user_id).maybe_single().execute()
    except Exception as exc:
        logger.error("Ownership lookup failed for %s (%s)", table, type(exc).__name__)
        raise HTTPException(503, "Storage unavailable") from None
    if not result or not result.data:
        raise HTTPException(404, "Record not found")
    parent = {"relationship_notes": ("people", "person_id"),
              "relationship_events": ("people", "person_id"),
              "interaction_log": ("people", "person_id"),
              "nudge_history": ("people", "person_id"),
              "messages": ("conversations", "conversation_id")}.get(table)
    if parent and result.data.get(parent[1]):
        require_owned_record(parent[0], result.data[parent[1]], user_id, db=db)
    return result.data


def ensure_conversation(conversation_id: str, user_id: str, title: str = "New conversation") -> bool:
    conversation_id = record_uuid(conversation_id)
    db = get_supabase()
    try:
        result = db.table("conversations").select("id, user_id").eq("id", conversation_id).maybe_single().execute()
        if result and result.data:
            if result.data["user_id"] != user_id:
                raise HTTPException(404, "Record not found")
            return False
        result = db.table("conversations").insert({"id": conversation_id, "user_id": user_id, "title": title}).execute()
        if not result or not result.data:
            raise HTTPException(503, "Conversation was not saved")
        return True
    except HTTPException:
        raise
    except APIError as exc:
        if exc.code == "23505":
            require_owned_record("conversations", conversation_id, user_id, db=db)
            return False
        logger.error("Conversation creation failed (%s)", type(exc).__name__)
        raise HTTPException(503, "Storage unavailable") from None
    except Exception as exc:
        logger.error("Conversation creation failed (%s)", type(exc).__name__)
        raise HTTPException(503, "Storage unavailable") from None


def persist_turn(conversation_id: str, user_id: str, role: str, content: str) -> None:
    if role not in ("user", "assistant") or not content.strip():
        raise HTTPException(422, "Invalid conversation turn")
    db = get_supabase()
    require_owned_record("conversations", conversation_id, user_id, db=db)
    try:
        result = db.table("messages").insert({
            "conversation_id": record_uuid(conversation_id), "user_id": user_id,
            "role": role, "content": content,
        }).execute()
        if not result or not result.data:
            raise HTTPException(503, "Conversation turn was not saved")
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Turn persistence failed (%s)", type(exc).__name__)
        raise HTTPException(503, "Conversation turn was not saved") from None
