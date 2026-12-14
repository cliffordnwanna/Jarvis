"""Eval-only endpoint: runs the REAL production agent path for one fixed user and returns the answer plus what
was retrieved, so retrieval and answers can be scored. Never writes.

Safety:
  * Disabled (401) unless EVAL_SECRET (>= 24 chars) AND EVAL_USER_ID are set. Remove the env var to switch it off.
  * Bearer EVAL_SECRET, constant-time compare. Not a user API: no user JWT is accepted.
  * Write tools are NOT given to the agent; nothing is persisted (in-memory checkpointer, random thread id,
    no conversation row, no Mem0 extraction).
  * Returned snippets mask long digit runs (phone numbers).
"""
import asyncio
import hmac
import logging
import os
import re
import time
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)
router = APIRouter()

# Everything that can change stored data or trigger side effects. The agent never sees these in eval mode.
WRITE_TOOLS = {
    "send_nudge", "manage_goal", "add_person", "add_note_for_person", "update_person_tool",
    "set_named_location", "create_reminder", "save_to_memory", "update_memory_file_tool",
    "append_to_memory_file_tool", "create_memory_file_tool", "calendar_create_event", "calendar_update_event",
    "drive_create_doc", "drive_create_sheet", "drive_append_sheet",
    "notes_add", "notes_append", "notion-create-pages", "notion-update-page", "notion-create-comment",
}
# Confirmed-write tools (backend/tools/confirm.py): their stub answers a first call with the real preview shape, so the eval sees the agent ask.
PREVIEW_FIRST = {"drive_create_doc", "drive_create_sheet", "drive_append_sheet", "notes_add", "notes_append"}
_graph = None
_graph_production = None


class EvalTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=2000)


class EvalAsk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)
    history: list[EvalTurn] = Field(default_factory=list, max_length=30)
    # "eval" (default): 13 read tools, as in every run so far. "production": all 24 tool schemas, write tools stubbed (nothing is written).
    shape: str = Field(default="eval", pattern="^(eval|production)$")
    # true: use the per-turn tool selection (backend/tools/registry.py) for this request even if JARVIS_TOOL_REGISTRY is off in production.
    registry: bool = False


def _mask(text: str, limit: int) -> str:
    text = re.sub(r"\d{7,}", "<digits>", re.sub(r"\s+", " ", text or ""))
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _authorize(authorization: str | None) -> str:
    secret = os.getenv("EVAL_SECRET", "")
    user_id = os.getenv("EVAL_USER_ID", "")
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if len(secret) < 24 or not user_id or not hmac.compare_digest(supplied.encode(), secret.encode()):
        raise HTTPException(401, "Unauthorized")
    try:
        return str(UUID(user_id))
    except ValueError:
        raise HTTPException(503, "Eval user not configured") from None


def eval_tools() -> list:
    from backend.agent import ALL_TOOLS
    return [t for t in ALL_TOOLS if t.name not in WRITE_TOOLS]


DRY_RUN_REPLY = "Stored (dry run: nothing was written)."


def production_tools() -> list:
    """All of ALL_TOOLS with the SAME names, descriptions and argument schemas the model sees in production, but write tools
    replaced by stubs that only return a fixed string. The model's input tokens and tool choices match production; nothing is written."""
    from langchain_core.tools import StructuredTool
    from backend.agent import ALL_TOOLS

    def stub(t):
        async def _dry(**kwargs):
            if t.name == "create_reminder" and kwargs:
                # Run the real time validation and write guard (nothing is written), and answer in the real reply's shape, so the eval sees
                # the refusals and the confirmation (exact local time and timezone) that production gives.
                from backend.tools import time_tools
                from backend.tools.relationship_tools import NOT_ASKED, reminder_requested
                if not reminder_requested(kwargs.get("messages")):
                    return {"status": "not_created", "reason": "no_reminder_asked", "detail": NOT_ASKED}
                try:
                    moment, _zone, _assumed, local = await time_tools.prepare_write_time(kwargs.get("user_id"), kwargs.get("scheduled_at", ""), kwargs.get("messages"))
                except time_tools.TimeError as exc:
                    return {"status": "error", "detail": f"Reminder was not created: {exc}"}
                return {"status": "reminder_created", "title": kwargs.get("title"), "scheduled_local": local,
                        "scheduled_at_utc": moment.isoformat(), "person": "general", "dry_run": "nothing was written"}
            if t.name in PREVIEW_FIRST and not kwargs.get("confirmed"):
                from backend.tools import confirm
                shown = {k: v for k, v in kwargs.items() if k not in ("user_id", "messages", "state", "confirmed", "draft_id")}
                return confirm.preview(confirm.draft_id(t.name, shown), {**shown, "dry_run": "nothing was written"}, "Shall I go ahead?")
            return DRY_RUN_REPLY
        return StructuredTool(name=t.name, description=t.description, args_schema=t.args_schema, coroutine=_dry)

    return [stub(t) if t.name in WRITE_TOOLS else t for t in ALL_TOOLS]


def _get_graph(shape: str = "eval"):
    global _graph, _graph_production
    from langgraph.checkpoint.memory import MemorySaver
    from backend.agent import build_graph
    if shape == "production":
        if _graph_production is None:
            _graph_production = build_graph(checkpointer=MemorySaver(), tools=production_tools())
        return _graph_production
    if _graph is None:
        _graph = build_graph(checkpointer=MemorySaver(), tools=eval_tools())
    return _graph


async def _mem0_hits(question: str, user_id: str) -> list[dict]:
    """Same search the context builder runs (top_k=5, filtered to the user), with ids and scores."""
    from backend.memory.mem0_client import search_deduped  # same deduped search the production path uses

    def _search():
        return search_deduped(question, user_id, 5)

    try:
        rows = (await asyncio.get_event_loop().run_in_executor(None, _search)).get("results", [])
    except Exception as exc:
        logger.error("eval mem0 search failed (%s)", type(exc).__name__)
        return []
    return [{"id": str(r.get("id"))[:8], "score": round(float(r.get("score") or 0), 3),
             "text": _mask(r.get("memory", ""), 200)} for r in rows]


async def _run_agent(question: str, history: list[dict], user_id: str, system_prompt: str, shape: str = "eval",
                     tool_names: list[str] | None = None) -> dict:
    graph = _get_graph(shape)
    thread_id = str(uuid4())
    messages = [{"role": h["role"], "content": h["content"]} for h in history] + [{"role": "user", "content": question}]
    result = await asyncio.wait_for(graph.ainvoke(
        {"messages": messages, "system_prompt": system_prompt, "user_id": user_id, "tool_names": tool_names or []},
        config={"configurable": {"thread_id": thread_id, "user_id": user_id}, "recursion_limit": 16},
    ), timeout=90)
    answer, tools, tokens_in, tokens_out, cached = "", [], 0, 0, 0
    pending = {}
    for m in result["messages"]:
        kind = m.__class__.__name__
        if kind == "AIMessage":
            usage = getattr(m, "usage_metadata", None) or {}
            tokens_in += usage.get("input_tokens", 0)
            tokens_out += usage.get("output_tokens", 0)
            cached += (usage.get("input_token_details") or {}).get("cache_read", 0)
            for call in getattr(m, "tool_calls", None) or []:
                entry = {"name": call["name"], "args": call.get("args") or {}, "output": ""}   # args let a scorer check what was asked of each tool
                tools.append(entry)
                pending[call["id"]] = entry
            if isinstance(m.content, str) and m.content.strip():
                answer = m.content
        elif kind == "ToolMessage":
            entry = pending.get(getattr(m, "tool_call_id", None))
            if entry is not None:
                entry["output"] = _mask(str(m.content), 700)
    return {"answer": answer, "tools": tools, "usage": {"input": tokens_in, "output": tokens_out, "cached": cached}}


def _authorize_dep(authorization: str | None = Header(default=None)) -> str:
    # As a dependency, auth runs BEFORE request-body validation (an unauthenticated empty body gets 401, not 422).
    return _authorize(authorization)


@router.post("/ask")
async def ask(body: EvalAsk, user_id: str = Depends(_authorize_dep)):
    from backend import main as app_main  # lazy: main imports this router
    from backend.utils import timing
    started = time.perf_counter()
    timing.start()
    thread_id = str(uuid4())
    from backend.tools import registry
    use_registry = body.registry or registry.enabled()
    async def _none():
        return []
    (system_prompt, context), tool_names = await asyncio.gather(
        app_main.build_turn_system_prompt(user_id, thread_id, body.question),
        registry.select_tool_names(body.question) if use_registry else _none(),
    )
    context_ms = int((time.perf_counter() - started) * 1000)   # world state + profile + retrieval + prompt assembly (what /agent pays before the model starts)
    hits, run = await asyncio.gather(
        _mem0_hits(body.question, user_id),
        _run_agent(body.question, [h.model_dump() for h in body.history], user_id, system_prompt, body.shape, tool_names),
    )
    return {
        "answer": run["answer"],
        "mem0_hits": hits,
        "tools": run["tools"],
        "context_tokens": context.total_tokens,
        "context_ms": context_ms,
        "timings": timing.snapshot(),   # ms per step; overlapping steps can sum to more than context_ms
        "usage": run["usage"],
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "tools_offered": len(tool_names) if tool_names else len(production_tools() if body.shape == "production" else eval_tools()),
        "tool_names": tool_names,
    }


class ResearchAsk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)


_research_graph = None


@router.post("/research")
async def research_ask(body: ResearchAsk, user_id: str = Depends(_authorize_dep)):
    """Runs the deep-research graph for the eval user: real search, fetch and models, but an in-memory checkpointer and no conversation row.
    Works whether or not JARVIS_RESEARCH is on (the secret is the gate), so the eval can run before the product flag is ever switched on."""
    global _research_graph
    from langgraph.checkpoint.memory import MemorySaver
    from backend.research import config as rconfig, deps, graph as research
    if _research_graph is None:
        _research_graph = research.build_research_graph(deps.live(), MemorySaver())
    started = time.perf_counter()
    run_config = {"configurable": {"thread_id": str(uuid4())}, "recursion_limit": 40}
    await asyncio.wait_for(_research_graph.ainvoke(research.initial_input(user_id, body.question), run_config), timeout=rconfig.budget().max_seconds + 30)
    s = (await _research_graph.aget_state(run_config)).values
    bd = s.get("budget", {})
    return {
        "answer": s.get("answer", ""), "status": s.get("status"), "route": s.get("route"),
        "ledger": [{"claim": e["claim"], "url": e["url"], "title": e["title"], "quote": e["quote"]} for e in s.get("ledger", [])],
        "fetched": s.get("fetched", []), "failed": s.get("failed", []), "log": s.get("log", []), "rejected": s.get("rejected", {}),
        "notes": s.get("notes", []), "synth_fallback": s.get("synth_fallback", False), "timings": s.get("timings", {}),
        "budget": {k: v for k, v in bd.items() if k != "started"}, "latency_ms": int((time.perf_counter() - started) * 1000),
    }
