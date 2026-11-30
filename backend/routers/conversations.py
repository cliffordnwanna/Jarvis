from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional
from uuid import UUID, uuid4
from backend.auth import get_current_user
from backend.db.postgres import get_supabase
from backend.ownership import ensure_conversation, require_owned_record
from backend.db.checkpointer import delete_owned_conversation

router = APIRouter()


class ConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Optional[UUID] = None


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)


@router.post("")
async def create_conversation(body: ConversationCreate, user_id: str = Depends(get_current_user)):
    conversation_id = str(body.id or uuid4())
    ensure_conversation(conversation_id, user_id)
    return require_owned_record("conversations", conversation_id, user_id)


@router.get("")
async def list_conversations(user_id: str = Depends(get_current_user)):
    db = get_supabase()
    res = db.table("conversations")\
        .select("id, title, created_at, last_message_at")\
        .eq("user_id", user_id)\
        .order("last_message_at", desc=True)\
        .execute()
    return res.data or []


@router.get("/{conversation_id}")
async def get_conversation(conversation_id: UUID, user_id: str = Depends(get_current_user)):
    return require_owned_record("conversations", str(conversation_id), user_id)


@router.get("/{conversation_id}/messages")
async def get_conversation_messages(conversation_id: UUID, user_id: str = Depends(get_current_user)):
    conversation_id = str(conversation_id)
    db = get_supabase()
    require_owned_record("conversations", conversation_id, user_id, db=db)
    res = db.table("messages")\
        .select("role, content, created_at")\
        .eq("conversation_id", conversation_id)\
        .eq("user_id", user_id)\
        .order("created_at", desc=False)\
        .execute()
    return {"messages": res.data or []}


@router.patch("/{conversation_id}")
async def update_conversation(conversation_id: UUID, body: ConversationUpdate, user_id: str = Depends(get_current_user)):
    conversation_id = str(conversation_id)
    db = get_supabase()
    require_owned_record("conversations", conversation_id, user_id, db=db)
    res = db.table("conversations")\
        .update({"title": body.title})\
        .eq("id", conversation_id)\
        .eq("user_id", user_id)\
        .execute()
    if not res or not res.data:
        raise HTTPException(404, "Record not found")
    return res.data[0]


@router.delete("/{conversation_id}")
async def delete_conversation(conversation_id: UUID, request: Request, user_id: str = Depends(get_current_user)):
    await delete_owned_conversation(request.app.state.graph, str(conversation_id), user_id)
    return {"status": "deleted"}
