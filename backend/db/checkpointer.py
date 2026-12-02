"""
LangGraph conversation persistence via PostgresSaver.
Conversations survive browser refresh and server restarts.
"""
from __future__ import annotations
import os
from typing import Optional
from psycopg_pool import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langchain_core.runnables import RunnableConfig
from fastapi import HTTPException
from backend.ownership import record_uuid, require_owned_record, require_safe_cascade

_pool: Optional[AsyncConnectionPool] = None
_checkpointer: Optional[AsyncPostgresSaver] = None


async def owned_graph_config(graph: CompiledStateGraph, conversation_id: str, user_id: str) -> RunnableConfig:
    conversation_id = record_uuid(conversation_id)
    user_id = record_uuid(user_id)
    require_owned_record("conversations", conversation_id, user_id)
    scoped: RunnableConfig = {"configurable": {"thread_id": f"{user_id}:{conversation_id}", "user_id": user_id}, "recursion_limit": 16}
    legacy: RunnableConfig = {"configurable": {"thread_id": conversation_id, "user_id": user_id}, "recursion_limit": 16}
    # Existing owned checkpoints keep their original keys; new threads are
    # namespaced. Never infer ownership of orphaned/legacy state from its ID.
    for config in (scoped, legacy):
        state = await graph.aget_state(config)
        if state.values:
            if state.values.get("user_id") != user_id:
                raise HTTPException(404, "Record not found")
            return config
    return scoped


async def delete_owned_conversation(graph: CompiledStateGraph, conversation_id: str, user_id: str) -> None:
    from backend.db.postgres import get_supabase
    conversation_id = record_uuid(conversation_id)
    db = get_supabase()
    require_owned_record("conversations", conversation_id, user_id, db=db)
    require_safe_cascade("conversations", conversation_id, user_id, db=db)
    for thread_id in (f"{user_id}:{conversation_id}", conversation_id):
        state = await graph.aget_state({"configurable": {"thread_id": thread_id}})
        if state.values and state.values.get("user_id") != user_id:
            raise HTTPException(404, "Record not found")
        if state.values:
            await graph.checkpointer.adelete_thread(thread_id)
    # Deep-research state for this conversation (its key embeds the authenticated user id and the conversation id just verified as owned).
    await graph.checkpointer.adelete_thread(f"research:{user_id}:{conversation_id}")
    result = db.table("conversations").delete().eq("id", conversation_id).eq("user_id", user_id).execute()
    if not result or not result.data:
        raise HTTPException(404, "Record not found")


async def get_checkpointer() -> AsyncPostgresSaver:
    """Return the singleton checkpointer, creating it on first call."""
    global _pool, _checkpointer

    if _checkpointer is not None:
        return _checkpointer

    database_url = os.getenv("DATABASE_URL", "")
    if not database_url:
        raise ValueError("DATABASE_URL must be set (Supabase Project Settings → Database → Connection string)")

    conn_string = (
        database_url
        .replace("postgresql+asyncpg://", "postgresql://")
        .replace("postgresql+psycopg2://", "postgresql://")
    )

    _pool = AsyncConnectionPool(
        conninfo=conn_string,
        # Serverless hosts run many short-lived instances: keep each pool tiny via env
        # (DB_POOL_MIN=1, DB_POOL_MAX=2). Defaults keep the previous ceiling of 10.
        min_size=int(os.getenv("DB_POOL_MIN", "4")),
        max_size=int(os.getenv("DB_POOL_MAX", "10")),
        kwargs={
            "autocommit": True,
            # In psycopg, 0 means "prepare EVERY statement on first use" (fine on a direct or
            # session-pooler connection) and None means "never prepare". The Supabase transaction
            # pooler (:6543) rejects named prepared statements ("_pg3_1 already exists"), so set
            # DB_DISABLE_PREPARE=1 whenever DATABASE_URL points at :6543.
            "prepare_threshold": None if os.getenv("DB_DISABLE_PREPARE") == "1" else 0,
        },
        open=False,
    )
    await _pool.open()

    _checkpointer = AsyncPostgresSaver(_pool)
    await _checkpointer.setup()  # creates checkpoint tables if they don't exist

    return _checkpointer


async def close_checkpointer() -> None:
    """Gracefully close the connection pool on shutdown."""
    global _pool, _checkpointer
    if _pool:
        await _pool.close()
    _pool = None
    _checkpointer = None
