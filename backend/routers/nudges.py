import logging
import os
from fastapi import APIRouter, Depends
from datetime import datetime, timedelta, timezone
from pydantic import BaseModel, ConfigDict, Field, field_validator
from backend.auth import get_current_user
from backend.db.postgres import get_supabase
from backend.ownership import record_uuid, require_owned_record, written_row

router = APIRouter()
logger = logging.getLogger(__name__)


class SeenInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[str] = Field(max_length=100)

    @field_validator("ids")
    @classmethod
    def _uuids(cls, ids: list[str]) -> list[str]:
        return [record_uuid(i) for i in ids]


def _delivered_on_telegram(db, user_id: str, ids: list[str]) -> set[str]:
    """Nudges already sent on Telegram count as seen (notification_deliveries, migration 010)."""
    if not ids:
        return set()
    try:
        rows = db.table("notification_deliveries").select("nudge_id").eq("user_id", user_id).eq("status", "sent").in_("nudge_id", ids).execute().data or []
    except Exception as exc:
        logger.warning("[nudges] delivery lookup failed (%s)", type(exc).__name__)
        return set()
    return {r["nudge_id"] for r in rows}


def _store_seen(db, user_id: str, ids: list[str]) -> int:
    rows = db.table("nudge_history").update({"seen_at": datetime.now(timezone.utc).isoformat()}) \
        .eq("user_id", user_id).is_("seen_at", "null").in_("id", ids).execute().data or []
    return len(rows)


@router.get("")
async def list_nudges(limit: int = 20, user_id: str = Depends(get_current_user)):
    db = get_supabase()
    # Only recent nudges: 326 undismissed rows from June onwards (222 old morning briefings) made the bell say "9+" permanently. Nothing is
    # deleted or dismissed; older rows simply are not listed or counted. NUDGE_VISIBLE_DAYS overrides the 7 days.
    cutoff = (datetime.now(timezone.utc) - timedelta(days=float(os.getenv("NUDGE_VISIBLE_DAYS", "7") or 7))).isoformat()
    res = db.table("nudge_history") \
        .select("*") \
        .eq("user_id", user_id) \
        .is_("dismissed_at", "null") \
        .gte("delivered_at", cutoff) \
        .order("delivered_at", desc=True) \
        .limit(limit) \
        .execute()
    rows = res.data or []
    for row in rows:
        if row.get("person_id"):
            require_owned_record("people", row["person_id"], user_id, db=db)
    # `seen` drives the bell's badge: seen in the app (seen_at, migration 013) or already delivered on Telegram. Opening Today marks seen.
    telegram = _delivered_on_telegram(db, user_id, [r["id"] for r in rows])
    for row in rows:
        row["seen"] = bool(row.get("seen_at")) or row["id"] in telegram
    return rows


@router.post("/seen")
async def mark_seen(body: SeenInput, user_id: str = Depends(get_current_user)):
    """Marks the nudges the owner has looked at (Today opened) as seen. Before migration 013 there is no seen_at column: nothing is stored,
    the app keeps its own per-device record, and Telegram deliveries still count as seen."""
    if not body.ids:
        return {"stored": True, "count": 0}
    try:
        return {"stored": True, "count": _store_seen(get_supabase(), user_id, body.ids)}
    except Exception as exc:
        logger.warning("[nudges] seen not stored (%s)", type(exc).__name__)
        return {"stored": False, "reason": "seen_at is not available yet (migration 013 not applied)"}


@router.delete("/{nudge_id}")
async def dismiss_nudge(nudge_id: str, user_id: str = Depends(get_current_user)):
    nudge_id = record_uuid(nudge_id)
    db = get_supabase()
    require_owned_record("nudge_history", nudge_id, user_id, db=db)
    written_row(db.table("nudge_history") \
        .update({"dismissed_at": datetime.now(timezone.utc).isoformat()}) \
        .eq("id", nudge_id) \
        .eq("user_id", user_id) \
        .execute())
    return {"status": "dismissed", "id": nudge_id}


@router.delete("")
async def dismiss_all(user_id: str = Depends(get_current_user)):
    db = get_supabase()
    pending = db.table("nudge_history").select("person_id").eq("user_id", user_id).is_("dismissed_at", "null").execute()
    for row in pending.data or []:
        if row.get("person_id"):
            require_owned_record("people", row["person_id"], user_id, db=db)
    db.table("nudge_history") \
        .update({"dismissed_at": datetime.now(timezone.utc).isoformat()}) \
        .eq("user_id", user_id) \
        .is_("dismissed_at", "null") \
        .execute()
    return {"status": "all dismissed"}


@router.post("/{nudge_id}/action")
async def action_nudge(nudge_id: str, user_id: str = Depends(get_current_user)):
    nudge_id = record_uuid(nudge_id)
    db = get_supabase()
    require_owned_record("nudge_history", nudge_id, user_id, db=db)
    written_row(db.table("nudge_history") \
        .update({"actioned": True}) \
        .eq("id", nudge_id) \
        .eq("user_id", user_id) \
        .execute())
    return {"status": "actioned"}
