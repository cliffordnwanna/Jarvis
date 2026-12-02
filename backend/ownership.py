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


def require_owned_notes(rows: list[dict], user_id: str, *, db=None) -> list[dict]:
    """Batch form of require_owned_record("relationship_notes", id, user_id) for a whole result set, with the same strictness:
    every note must exist AND belong to user_id, its stored person must match the row's person, and that person must belong to
    user_id. Two queries in total (the per-note form needed two EACH). Anything off -> 404, a storage error -> 503."""
    if not rows:
        return rows
    db = db if db is not None else get_supabase()
    ids = [record_uuid(row["id"]) for row in rows]
    try:
        notes = db.table("relationship_notes").select("id, person_id").in_("id", ids).eq("user_id", user_id).execute().data or []
    except Exception as exc:
        logger.error("Ownership lookup failed for relationship_notes (%s)", type(exc).__name__)
        raise HTTPException(503, "Storage unavailable") from None
    by_id = {str(note["id"]): note for note in notes}
    person_ids: set[str] = set()
    for row, row_id in zip(rows, ids):
        note = by_id.get(row_id)
        if note is None or note.get("person_id") != row.get("person_id"):
            raise HTTPException(404, "Record not found")
        if note.get("person_id"):
            person_ids.add(record_uuid(note["person_id"]))
    if person_ids:
        try:
            people = db.table("people").select("id").in_("id", sorted(person_ids)).eq("user_id", user_id).execute().data or []
        except Exception as exc:
            logger.error("Ownership lookup failed for people (%s)", type(exc).__name__)
            raise HTTPException(503, "Storage unavailable") from None
        if {str(person["id"]) for person in people} != person_ids:
            raise HTTPException(404, "Record not found")
    return rows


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


def persist_turn(conversation_id: str, user_id: str, role: str, content: str, source: str | None = None, extra_meta: dict | None = None) -> None:
    """source ('text' | 'voice') is stored in messages.meta so the other modality can tell where a turn came from.
    extra_meta is merged into meta (Deep research stores its per-run usage there for the daily cap)."""
    if role not in ("user", "assistant") or not content.strip():
        raise HTTPException(422, "Invalid conversation turn")
    db = get_supabase()
    require_owned_record("conversations", conversation_id, user_id, db=db)
    try:
        row = {"conversation_id": record_uuid(conversation_id), "user_id": user_id, "role": role, "content": content}
        if source or extra_meta:
            row["meta"] = {**({"source": source} if source else {}), **(extra_meta or {})}
        result = db.table("messages").insert(row).execute()
        if not result or not result.data:
            raise HTTPException(503, "Conversation turn was not saved")
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Turn persistence failed (%s)", type(exc).__name__)
        raise HTTPException(503, "Conversation turn was not saved") from None


def recent_turns(conversation_id: str, user_id: str, limit: int = 12) -> list[dict]:
    """Last `limit` turns of an owned conversation, oldest first: [{role, content, source, created_at}].
    Read-only. Never raises: history is context, so a failure means 'no history', not a broken session."""
    try:
        db = get_supabase()
        rows = (db.table("messages").select("role, content, meta, created_at")
                .eq("conversation_id", record_uuid(conversation_id)).eq("user_id", user_id)
                .order("created_at", desc=True).limit(max(1, min(limit, 50))).execute().data or [])
    except Exception as exc:
        logger.error("Recent turns unavailable (%s)", type(exc).__name__)
        return []
    return [{"role": r["role"], "content": r["content"], "source": (r.get("meta") or {}).get("source"),
             "created_at": r.get("created_at")} for r in reversed(rows) if r.get("role") in ("user", "assistant")]


def voice_turns_missing_from_text(turns: list[dict]) -> list[dict]:
    """Turns spoken by voice AFTER the last text-origin assistant turn: the text agent's own checkpoint does not
    contain them, so they are shown to it as context. Pure function over recent_turns() output."""
    last_text = max((i for i, t in enumerate(turns) if t.get("source") != "voice"), default=-1)
    return [t for t in turns[last_text + 1:] if t.get("source") == "voice"]
