"""POST /agent/deep: the explicit "Deep" mode. Same auth, conversation and persistence as /agent, but the turn is answered by the research graph
(backend/research/graph.py) and the stream carries progress events. Off (404) unless JARVIS_RESEARCH=1.

SSE events:  {"progress": "Reading 3 pages"} ... {"content": "<answer, markdown>"} ... {"error": "..."} ... data: [DONE]
Research state is checkpointed under its own thread key ("research:<user>:<conversation>") in the same Postgres saver, so a follow-up resumes with
its evidence; the stored state carries the owner's user_id and a different user's request for the same key is refused.
"""
from __future__ import annotations

import asyncio
import json
import logging
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from backend.auth import get_current_user
from backend.research import config, usage

logger = logging.getLogger(__name__)
router = APIRouter()


def research_thread(user_id: str, conversation_id: str) -> str:
    return f"research:{user_id}:{conversation_id}"


def get_research_graph(app):
    """Built once per process on first use, on the same checkpointer as the chat graph."""
    graph = getattr(app.state, "research_graph", None)
    if graph is None:
        from backend.research import deps, graph as research
        graph = research.build_research_graph(deps.live(), app.state.graph.checkpointer)
        app.state.research_graph = graph
    return graph


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


async def _remember_in_chat(app, thread_id: str, user_id: str, goal: str, answer: str) -> None:
    """Put the Deep question and its final answer (with its Sources list) into the normal chat thread, so a plain-chat follow-up ("which of those
    is newest?") sees them. Only the checked answer goes in, never raw pages. Failure is logged and never breaks the turn."""
    try:
        from langchain_core.messages import AIMessage, HumanMessage
        from backend.db.checkpointer import owned_graph_config
        chat = app.state.graph
        cfg = await owned_graph_config(chat, thread_id, user_id)
        await chat.aupdate_state(
            cfg,
            {"messages": [HumanMessage(content=goal), AIMessage(content=answer, additional_kwargs={"deep_research": True})], "user_id": user_id},
            as_node="agent",
        )
    except Exception as exc:
        logger.error("[research] could not add the answer to the chat thread (%s)", type(exc).__name__)


@router.post("/agent/deep")
async def agent_deep(request: Request, background_tasks: BackgroundTasks, user_id: str = Depends(get_current_user)):
    if not config.enabled():
        raise HTTPException(404, "Not found")
    from backend import main as app_main            # lazy: main imports this router
    body = app_main.AgentInput.model_validate(await request.json())
    return await run_deep(request, background_tasks, user_id, body)


DEEP_INTERRUPTED = "The research run was interrupted. Nothing was saved."
DEEP_NOT_SAVED = "The answer could not be saved to the conversation."


async def deep_events(app, user_id: str, thread_id: str, content: str, source: str = "text"):
    """One Deep turn as events, shared by the app (run_deep below: SSE) and Telegram (backend/telegram_inbox.py: collected).
    Yields ("goal", goal) first, then ("limit", message) and stops when the daily cap is reached, or ("ready", None); then ("progress", text)...,
    ("fatal", message) and stops if the run fails (nothing saved), ("error", message) if only saving failed, then ("content", answer).
    Raises HTTPException(404) before anything is yielded when the research thread belongs to another user."""
    from backend import main as app_main
    from backend.research import graph as research
    from backend.research.router import strip_prefix
    graph = get_research_graph(app)
    run_config = {"configurable": {"thread_id": research_thread(user_id, thread_id)}, "recursion_limit": 40}
    prior = await graph.aget_state(run_config)
    if prior.values and prior.values.get("user_id") != user_id:
        raise HTTPException(404, "Record not found")
    goal = strip_prefix(content) or content
    yield ("goal", goal)
    limit_message = await asyncio.to_thread(usage.check, user_id)
    if limit_message:
        yield ("limit", limit_message)
        return
    yield ("ready", None)                              # nothing has run yet; the caller may now start its response
    try:
        async with asyncio.timeout(config.budget().max_seconds + 30):
            async for chunk in graph.astream(research.initial_input(user_id, goal), run_config, stream_mode="custom"):
                if isinstance(chunk, dict) and chunk.get("progress"):
                    yield ("progress", chunk["progress"])
        state = (await graph.aget_state(run_config)).values
    except Exception as exc:
        logger.error("Deep research failed (%s)", type(exc).__name__)
        yield ("fatal", DEEP_INTERRUPTED)
        return
    answer = state.get("answer") or "I couldn't produce a checked answer."
    bd = state.get("budget", {})
    logger.info("[research] status=%s route=%s searches=%s fetches=%s llm_calls=%s usd=%.4f seconds=%.1f ledger=%s fallback=%s timings=%s",
                state.get("status"), state.get("route"), bd.get("searches"), bd.get("fetches"), bd.get("llm_calls"), bd.get("usd", 0),
                config.now() - bd.get("started", config.now()), len(state.get("ledger") or []), state.get("synth_fallback"), state.get("timings"))
    deep_meta = {"deep": {"searches": int(bd.get("searches") or 0), "fetches": int(bd.get("fetches") or 0)}}
    try:
        if source == "text":
            await app_main.persist_message(thread_id, user_id, "user", goal)
            await app_main.persist_message(thread_id, user_id, "assistant", answer, extra_meta=deep_meta)
        else:
            await asyncio.to_thread(app_main.persist_turn, thread_id, user_id, "user", goal, source)
            await asyncio.to_thread(app_main.persist_turn, thread_id, user_id, "assistant", answer, source, deep_meta)
    except Exception as exc:
        logger.error("Deep research persistence failed (%s)", type(exc).__name__)
        yield ("error", DEEP_NOT_SAVED)
    else:
        await _remember_in_chat(app, thread_id, user_id, goal, answer)
    yield ("content", answer)


async def run_deep(request: Request, background_tasks: BackgroundTasks, user_id: str, body):
    """The Deep turn itself. Called by POST /agent/deep and by the /agent auto-router (backend/research/router.py)."""
    from backend import main as app_main
    thread_id = str(body.thread_id or uuid4())
    is_first = await app_main.get_or_create_conversation(thread_id, user_id)
    events = deep_events(request.app, user_id, thread_id, body.messages[-1].content)
    _, goal = await anext(events)                      # ownership is checked here, before any response starts
    kind, limit_message = await anext(events)          # ("limit", message) or ("ready", None): the research run has not started
    if kind == "limit":
        async def refused():
            yield _sse({"content": limit_message})
            yield "data: [DONE]\n\n"
        return StreamingResponse(refused(), media_type="text/event-stream")
    if is_first:
        background_tasks.add_task(app_main._update_title_async, thread_id, user_id, goal)

    async def stream():
        async for kind, value in events:
            if kind == "progress":
                yield _sse({"progress": value})
            elif kind == "fatal":
                yield _sse({"error": value})
                return
            elif kind == "error":
                yield _sse({"error": value})
            elif kind == "content":
                yield _sse({"content": value})
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")
