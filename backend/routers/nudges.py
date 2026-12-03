import os
from fastapi import APIRouter, Depends
from datetime import datetime, timedelta, timezone
from backend.auth import get_current_user
from backend.db.postgres import get_supabase
from backend.ownership import record_uuid, require_owned_record, written_row

router = APIRouter()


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
    for row in res.data or []:
        if row.get("person_id"):
            require_owned_record("people", row["person_id"], user_id, db=db)
    return res.data or []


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
