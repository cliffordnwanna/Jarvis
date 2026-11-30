from fastapi import APIRouter, Depends, Request
from uuid import UUID
from backend.auth import get_current_user
from backend.db.postgres import get_supabase
from backend.ownership import require_owned_record
from backend.db.checkpointer import delete_owned_conversation

router = APIRouter()


@router.get("/conversations")
async def list_conversations(limit: int = 20, user_id: str = Depends(get_current_user)):
    db = get_supabase()
    res = db.table("conversations") \
        .select("id, title, created_at, last_message_at") \
        .eq("user_id", user_id) \
        .order("last_message_at", desc=True) \
        .limit(limit) \
        .execute()
    return res.data or []


@router.get("/conversations/{conversation_id}")
async def get_conversation(conversation_id: UUID, user_id: str = Depends(get_current_user)):
    conversation_id = str(conversation_id)
    db = get_supabase()
    conv = require_owned_record("conversations", conversation_id, user_id, db=db)
    msgs = db.table("messages") \
        .select("*") \
        .eq("conversation_id", conversation_id) \
        .eq("user_id", user_id) \
        .order("created_at") \
        .execute()
    return {"conversation": conv, "messages": msgs.data or []}


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(conversation_id: UUID, request: Request, user_id: str = Depends(get_current_user)):
    await delete_owned_conversation(request.app.state.graph, str(conversation_id), user_id)
    return {"status": "deleted"}


@router.post("/search")
async def search_memory(body: dict, user_id: str = Depends(get_current_user)):
    from backend.rag import search_rag
    query = body.get("query", "")
    if not query:
        return []
    results = await search_rag(query=query, user_id=user_id)
    return results
