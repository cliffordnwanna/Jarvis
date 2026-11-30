from fastapi import APIRouter, Depends
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timezone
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
async def list_reminders(user_id: str = Depends(get_current_user)):
    db = get_supabase()
    now = datetime.now(timezone.utc)
    res = db.table("relationship_events")\
        .select("*")\
        .eq("user_id", user_id)\
        .is_("completed_at", "null")\
        .gte("scheduled_at", now.isoformat())\
        .order("scheduled_at")\
        .execute()
    return attach_owned_people(res.data or [], user_id, db=db)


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
