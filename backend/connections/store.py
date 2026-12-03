"""Rows of the `connections` table (service role only). Reads use limit(1): maybe_single() returns None, not a response, when no row matches."""
from datetime import datetime, timezone

from backend.db.postgres import get_supabase

TABLE = "connections"


def _db(db):
    return db if db is not None else get_supabase()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get(user_id: str, provider: str, db=None) -> dict:
    rows = _db(db).table(TABLE).select("*").eq("user_id", user_id).eq("provider", provider).limit(1).execute().data
    return (rows or [{}])[0]


def list_for_user(user_id: str, db=None) -> list[dict]:
    return _db(db).table(TABLE).select("*").eq("user_id", user_id).execute().data or []


def save(user_id: str, provider: str, db=None, **fields) -> None:
    client = _db(db)
    if client.table(TABLE).select("id").eq("user_id", user_id).eq("provider", provider).limit(1).execute().data:
        client.table(TABLE).update({**fields, "updated_at": _now()}).eq("user_id", user_id).eq("provider", provider).execute()
    else:
        client.table(TABLE).insert({"user_id": user_id, "provider": provider, **fields}).execute()


def find_pending(state: str, db=None) -> dict | None:
    rows = _db(db).table(TABLE).select("*").eq("pending_state", state).limit(1).execute().data
    return (rows or [None])[0]


def clear_secret(user_id: str, provider: str, db=None, status: str = "pending", error: str | None = None) -> None:
    save(user_id, provider, db, refresh_token_enc=None, pending_state=None, pending_verifier_enc=None, pending_expires_at=None,
         status=status, last_error=error)
