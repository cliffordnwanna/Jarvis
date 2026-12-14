from fastapi import APIRouter, Depends
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timedelta, timezone
from backend.auth import get_current_user
from backend.db.postgres import get_supabase
from backend.ownership import record_uuid, require_owned_record, written_row, attach_owned_people

router = APIRouter()


class ReminderCreate(BaseModel):
    title: str
    scheduled_at: str
    person_id: Optional[str] = None
    event_type: str = "check_in"
    context: dict = {}


@router.post("")
async def create_reminder(reminder: ReminderCreate, user_id: str = Depends(get_current_user)):
    db = get_supabase()
    if reminder.person_id:
        reminder.person_id = record_uuid(reminder.person_id)
        require_owned_record("people", reminder.person_id, user_id, db=db)
    data = {
        "user_id": user_id,
        "title": reminder.title,
        "scheduled_at": reminder.scheduled_at,
        "event_type": reminder.event_type,
        "nudge_sent": False,
        "context": reminder.context,
        "person_id": reminder.person_id,
    }
    res = db.table("relationship_events").insert(data).execute()
    return written_row(res)


@router.get("")
async def list_reminders(overdue_days: float = 0, user_id: str = Depends(get_current_user)):
    """Unfinished reminders from now on. overdue_days > 0 (clamped to 30) also returns unfinished ones that came due in the last N days (the
    app's strip shows "overdue 2 days"); anything older is stale and never listed."""
    overdue_days = min(max(float(overdue_days or 0), 0.0), 30.0)
    db = get_supabase()
    since = datetime.now(timezone.utc) - timedelta(days=overdue_days)
    res = db.table("relationship_events")\
        .select("*")\
        .eq("user_id", user_id)\
        .is_("completed_at", "null")\
        .gte("scheduled_at", since.isoformat())\
        .order("scheduled_at")\
        .execute()
    return attach_owned_people(res.data or [], user_id, db=db)


@router.post("/{reminder_id}/done")
async def mark_done(reminder_id: str, user_id: str = Depends(get_current_user)):
    """Done = completed_at set (the same write DELETE has always made; nothing is removed)."""
    reminder_id = record_uuid(reminder_id)
    db = get_supabase()
    require_owned_record("relationship_events", reminder_id, user_id, db=db)
    written_row(db.table("relationship_events")\
        .update({"completed_at": datetime.now(timezone.utc).isoformat()})\
        .eq("id", reminder_id)\
        .eq("user_id", user_id)\
        .execute())
    return {"status": "done", "id": reminder_id}


@router.delete("/{reminder_id}")
async def delete_reminder(reminder_id: str, user_id: str = Depends(get_current_user)):
    reminder_id = record_uuid(reminder_id)
    db = get_supabase()
    require_owned_record("relationship_events", reminder_id, user_id, db=db)
    written_row(db.table("relationship_events")\
        .update({"completed_at": datetime.now(timezone.utc).isoformat()})\
        .eq("id", reminder_id)\
        .eq("user_id", user_id)\
        .execute())
    return {"status": "deleted"}
