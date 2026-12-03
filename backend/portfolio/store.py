"""Database access for the portfolio tables (migration 007). Synchronous (Supabase REST); async callers use asyncio.to_thread.

Chunk replacement is not a SQL transaction (the REST client has none). It is built so the table is never empty during a sync and a failed
sync leaves a usable previous version: upsert the new chunks, delete the ones that no longer exist, then verify the count.
"""
from datetime import datetime, timezone

KEEP_SNAPSHOTS = 10


def _db(db=None):
    if db is not None:
        return db
    from backend.db.postgres import get_supabase
    return get_supabase()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# --- sync state -------------------------------------------------------------------------------------------------------
def get_state(user_id: str, db=None) -> dict:
    row = _db(db).table("portfolio_sync_state").select("*").eq("user_id", user_id).limit(1).execute().data
    return (row or [{}])[0]          # .limit(1), not .maybe_single(): maybe_single returns None (not a response) when there is no row, which crashed /portfolio/status


def set_state(user_id: str, db=None, **fields) -> None:
    table = _db(db).table("portfolio_sync_state")
    if table.select("user_id").eq("user_id", user_id).limit(1).execute().data:
        _db(db).table("portfolio_sync_state").update({**fields, "updated_at": _now()}).eq("user_id", user_id).execute()
    else:
        _db(db).table("portfolio_sync_state").insert({"user_id": user_id, **fields}).execute()


# --- snapshots --------------------------------------------------------------------------------------------------------
def save_snapshot(user_id: str, version: int, content: dict, content_hash: str, db=None) -> None:
    client = _db(db)
    if not client.table("portfolio_snapshots").select("id").eq("user_id", user_id).eq("version", version).execute().data:
        client.table("portfolio_snapshots").insert({"user_id": user_id, "version": version, "content": content, "content_hash": content_hash}).execute()
    rows = client.table("portfolio_snapshots").select("id,version").eq("user_id", user_id).execute().data or []
    for row in sorted(rows, key=lambda r: r["version"], reverse=True)[KEEP_SNAPSHOTS:]:
        client.table("portfolio_snapshots").delete().eq("id", row["id"]).execute()


def latest_snapshot(user_id: str, db=None) -> dict | None:
    rows = _db(db).table("portfolio_snapshots").select("*").eq("user_id", user_id).execute().data or []
    return max(rows, key=lambda r: r["version"]) if rows else None


# --- chunks -----------------------------------------------------------------------------------------------------------
def replace_chunks(user_id: str, version: int, chunks: list[dict], db=None) -> int:
    """chunks: [{chunk_id, section, content, content_hash, embedding}]. Returns the number stored; raises if the count does not match."""
    client = _db(db)
    existing = {r["chunk_id"]: r for r in (client.table("portfolio_chunks").select("*").eq("user_id", user_id).execute().data or [])}
    for c in chunks:
        row = {"user_id": user_id, "chunk_id": c["chunk_id"], "section": c["section"], "portfolio_version": version, "source": "portfolio",
               "content": c["content"], "content_hash": c["content_hash"], "embedding": c.get("embedding")}
        if c["chunk_id"] in existing:
            client.table("portfolio_chunks").update(row).eq("user_id", user_id).eq("chunk_id", c["chunk_id"]).execute()
        else:
            client.table("portfolio_chunks").insert(row).execute()
    keep = {c["chunk_id"] for c in chunks}
    for chunk_id in existing:
        if chunk_id not in keep:
            client.table("portfolio_chunks").delete().eq("user_id", user_id).eq("chunk_id", chunk_id).execute()
    stored = client.table("portfolio_chunks").select("chunk_id").eq("user_id", user_id).execute().data or []
    if len(stored) != len(chunks):
        raise RuntimeError(f"portfolio chunk count mismatch: stored {len(stored)}, expected {len(chunks)}")
    return len(stored)


def load_chunks(user_id: str, db=None) -> list[dict]:
    return _db(db).table("portfolio_chunks").select("*").eq("user_id", user_id).execute().data or []


# --- oauth ------------------------------------------------------------------------------------------------------------
def get_oauth(user_id: str, db=None) -> dict:
    return (_db(db).table("portfolio_oauth").select("*").eq("user_id", user_id).limit(1).execute().data or [{}])[0]


def save_oauth(user_id: str, db=None, **fields) -> None:
    client = _db(db)
    if client.table("portfolio_oauth").select("user_id").eq("user_id", user_id).limit(1).execute().data:
        client.table("portfolio_oauth").update({**fields, "updated_at": _now()}).eq("user_id", user_id).execute()
    else:
        client.table("portfolio_oauth").insert({"user_id": user_id, **fields}).execute()


def find_pending(state: str, db=None) -> dict | None:
    return (_db(db).table("portfolio_oauth").select("*").eq("pending_state", state).limit(1).execute().data or [None])[0]


def clear_connection(user_id: str, db=None) -> None:
    """Disconnect: forget the token (the derived chunks stay until the next sync decides otherwise; they are a cache of public text)."""
    _db(db).table("portfolio_oauth").update({"refresh_token_enc": None, "connected_at": None, "pending_state": None,
                                             "pending_verifier_enc": None, "updated_at": _now()}).eq("user_id", user_id).execute()
