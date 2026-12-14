from backend.models import BACKGROUND_MODEL, out_limit
import os
from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Depends, BackgroundTasks
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing import Literal
from uuid import UUID, uuid4
from fastapi.middleware.cors import CORSMiddleware

from backend.routers import context, nudges, people, goals, memory, llm, briefing, voice, reminders, users, conversations, internal, eval_api, transcribe
from backend.routers import research as research_api, portfolio as portfolio_api, connections as connections_api, telegram as telegram_api
from backend.scheduler import start_scheduler
from backend.auth import get_current_user, require_development_access
from backend.db.cache import cache_get, cache_get_or_recent
from backend.middleware.rate_limit import rate_limit_middleware
from backend.middleware.request_safety import RequestSafetyMiddleware

app = FastAPI(title="JARVIS v3", version="3.0.0")

app.middleware("http")(rate_limit_middleware)
app.add_middleware(RequestSafetyMiddleware)

# Last registered is outermost: CORS must wrap validation and error responses.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "https://jarvis-eta-self.vercel.app",
        # Comma-separated extra origins (e.g. the new Vercel frontend domain), set via env.
        *[o.strip() for o in os.getenv("EXTRA_CORS_ORIGINS", "").split(",") if o.strip()],
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(context.router, prefix="/context", tags=["context"])
app.include_router(nudges.router, prefix="/nudges", tags=["nudges"])
app.include_router(people.router, prefix="/people", tags=["people"])
app.include_router(goals.router, prefix="/goals", tags=["goals"])
app.include_router(memory.router, prefix="/memory", tags=["memory"])
app.include_router(llm.router, prefix="/llm", tags=["llm"])
app.include_router(briefing.router, prefix="/briefing", tags=["briefing"])
app.include_router(voice.router, prefix="/voice", tags=["voice"])
app.include_router(transcribe.router, tags=["speech"])   # POST /transcribe, POST /speak
app.include_router(reminders.router, prefix="/reminders", tags=["reminders"])
app.include_router(users.router, prefix="/users", tags=["users"])
app.include_router(conversations.router, prefix="/conversations", tags=["conversations"])
app.include_router(internal.router, prefix="/internal", tags=["internal"])
app.include_router(eval_api.router, prefix="/internal/eval", tags=["eval"])
app.include_router(research_api.router, tags=["research"])   # POST /agent/deep (404 unless JARVIS_RESEARCH=1)
app.include_router(connections_api.router, prefix="/connections", tags=["connections"])   # Google (Gmail, Calendar, Drive); callback is the one public route
app.include_router(portfolio_api.router, prefix="/portfolio", tags=["portfolio"])   # all 404 unless JARVIS_PORTFOLIO=1
app.include_router(telegram_api.router, prefix="/telegram", tags=["telegram"])   # 404 / inert unless TELEGRAM_ENABLED=1; webhook = secret header


from fastapi import Request
from fastapi.responses import StreamingResponse
from backend.agent import build_graph
from backend import faithfulness
from backend import genui
from backend.db.checkpointer import get_checkpointer, close_checkpointer, owned_graph_config
from backend.ownership import ensure_conversation, persist_turn, require_owned_record, written_row
from backend.context.builder import build_context, _count_tokens
from backend.utils.titles import generate_title
from backend.memory.write_policy import USER_ONLY_RULES, SHORT_REPLY_CHARS, extraction_messages
from backend.memory.mem0_client import remember as mem0_remember, get_all_authoritative as mem0_get_all, delete_all as mem0_delete_all
from openai import AsyncOpenAI
import asyncio
import time
import json
import logging

logger = logging.getLogger(__name__)


@app.on_event("startup")
async def startup_event():
    # Fails loudly at boot instead of as a confusing failed chat request
    # later -- ChatOpenAI/AsyncOpenAI don't validate the key until the
    # first real API call, so a missing key previously surfaced only when
    # a user's first message silently errored.
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is not set -- the agent cannot start without it.")

    # On hosts without a long-lived process (Vercel) set DISABLE_INPROCESS_SCHEDULER=1 and
    # drive the jobs through POST /internal/jobs/{name} (pg_cron). Never run both.
    if os.getenv("DISABLE_INPROCESS_SCHEDULER") == "1":
        print("✓ In-process scheduler disabled (external trigger expected)")
    else:
        start_scheduler()
        print("✓ Background scheduler started")

    checkpointer = await get_checkpointer()
    app.state.graph = build_graph(checkpointer=checkpointer)
    print("✓ Agent graph built once at startup (PostgresSaver checkpointer)")


@app.on_event("shutdown")
async def shutdown_event():
    await close_checkpointer()
    print("✓ Checkpointer connection pool closed")

_openai = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))

MAX_RECENT = 10
SUMMARY_THRESHOLD = 20


async def prepare_messages(messages: list, user_id: str = None) -> list:
    if len(messages) <= MAX_RECENT:
        return messages

    old = messages[:-MAX_RECENT]
    recent = messages[-MAX_RECENT:]

    if len(messages) <= SUMMARY_THRESHOLD:
        return messages  # between 10-20, send all

    old_text = "\n".join(
        f"{m['role'].upper()}: {m['content'][:300]}" for m in old
    )
    try:
        res = await _openai.chat.completions.create(
            model=BACKGROUND_MODEL,
            messages=[{
                "role": "user",
                "content": (
                    "Summarise this conversation. Extract:\n"
                    "1. Key facts the user shared about themselves\n"
                    "2. Decisions or plans made\n"
                    "3. People mentioned and what was said about them\n"
                    "4. Goals or tasks discussed\n\n"
                    "Be specific and factual. Max 5 bullet points.\n\n"
                    + old_text
                )
            }],
            **out_limit(BACKGROUND_MODEL, 400),
        )
        summary = res.choices[0].message.content
        print(f"[context] summarised {len(old)} older messages into {len(summary)} chars")

        # Persist summary to Supabase so it survives session refreshes
        if user_id:
            try:
                from backend.db.postgres import get_supabase
                from datetime import datetime, timezone
                db = get_supabase()
                db.table("conversations").upsert({
                    "user_id": user_id,
                    "summary": summary,
                    "message_count": len(messages),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }, on_conflict="user_id").execute()
            except Exception as e:
                print(f"[context] summary save failed: {e}")

        return [{"role": "user", "content": f"[Earlier conversation summary:\n{summary}]"}] + recent
    except Exception as e:
        print(f"[context] summarisation failed: {e}")
        return recent


# Module-level cache — one DB hit per user per backend restart
_user_profile_cache: dict = {}


def bust_profile_cache(user_id: str) -> None:
    _user_profile_cache.pop(user_id, None)

async def get_user_profile(user_id: str) -> dict:
    if user_id in _user_profile_cache:
        return _user_profile_cache[user_id]
    from backend.db.postgres import get_supabase
    db = get_supabase()
    try:
        res = db.table("users")\
            .select("display_name, timezone, morning_nudge_time, home_lat, home_lng, home_address, work_lat, work_lng, work_address")\
            .eq("id", user_id)\
            .maybe_single()\
            .execute()
        profile = (res.data if res else None) or {}
        _user_profile_cache[user_id] = profile
        print(f"[profile] Loaded for {user_id}: name={profile.get('display_name')}")
        return profile
    except Exception as e:
        print(f"[profile] Fetch error: {e}")
        return {}


def load_active_conversation_summary(conversation_id: str, user_id: str) -> str | None:
    """Summary of the ACTIVE conversation only. Any doubt -> omit, never fall back
    to another conversation's summary."""
    try:
        row = require_owned_record("conversations", conversation_id, user_id)
    except Exception as exc:
        logger.warning("Summary omitted; conversation not verified (%s)", type(exc).__name__)
        return None
    if row.get("id") != conversation_id or row.get("user_id") != user_id:
        return None
    summary = row.get("summary")
    return summary if isinstance(summary, str) and summary.strip() else None


def _previous_assistant_message(thread_id: str, user_id: str) -> str | None:
    """The assistant's last message in this conversation (call BEFORE the current turn is saved). Context for extraction only."""
    from backend.ownership import recent_turns
    for turn in reversed(recent_turns(thread_id, user_id, 4)):
        if turn.get("role") == "assistant" and turn.get("content"):
            return turn["content"]
    return None


async def persist_message(conversation_id: str, user_id: str, role: str, content: str, extra_meta: dict | None = None) -> None:
    persist_turn(conversation_id, user_id, role, content, source="text", extra_meta=extra_meta)


async def get_or_create_conversation(conversation_id: str, user_id: str) -> bool:
    """
    Ensures a conversations row exists for this id. The frontend generates
    the id client-side (crypto.randomUUID()) and this call makes it durable
    on first use — so the same id works as both the LangGraph thread_id and
    the conversations.id foreign key messages point at.

    Returns True if this call created the row (i.e. this is the first
    message in the conversation) — the signal used to trigger title
    generation, which is more reliable than counting messages afterward.
    """
    return ensure_conversation(conversation_id, user_id)


async def _update_title_async(conversation_id: str, user_id: str, first_message: str) -> None:
    """Fire-and-forget: generate and save a real title. Non-fatal on failure."""
    try:
        from backend.db.postgres import get_supabase
        require_owned_record("conversations", conversation_id, user_id)
        title = await generate_title(first_message)
        db = get_supabase()
        written_row(db.table("conversations").update({"title": title}).eq("id", conversation_id).eq("user_id", user_id).execute())
    except Exception as e:
        print(f"[title] update failed ({type(e).__name__})")


class ChatMessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=16000)


class AgentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messages: list[ChatMessageInput] = Field(min_length=1, max_length=100)
    thread_id: UUID | None = None

    @model_validator(mode="after")
    def validate_user_turn(self):
        if self.messages[-1].role != "user" or not self.messages[-1].content.strip():
            raise ValueError("The last message must be a nonempty user turn")
        return self


async def build_turn_system_prompt(user_id: str, thread_id: str, user_turn_content: str):
    """Everything the /agent endpoint injects into the system prompt (world state, profile, active-conversation
    summary, layered context). The text formatting lives in backend/context/turn_prompt.py so voice shares it.
    Returns (system_prompt, context_result)."""
    from backend.context.turn_prompt import format_turn_texts
    from backend.utils import timing

    async def _timed(name, awaitable):
        with timing.span(name):
            return await awaitable

    def _voice_turns_for_text():
        from backend.ownership import recent_turns, voice_turns_missing_from_text
        try:
            return voice_turns_missing_from_text(recent_turns(thread_id, user_id, 12))
        except Exception:
            return []

    # The four lookups are independent, so they run together instead of one after another (each is a network round trip).
    #  - world state: fresh cache, else a short bounded wait for the page's /context/update, else a recent (<=1 h) value. Never a fixed sleep.
    #  - profile (process-cached), summary of the ACTIVE conversation only (any doubt -> omit), and turns spoken by voice in this
    #    conversation that the text agent's own history does not contain.
    world_state, profile, summary, voice_turns = await asyncio.gather(
        _timed("world_state", cache_get_or_recent(user_id, get=cache_get)),
        _timed("profile", get_user_profile(user_id)),
        _timed("summary_lookup", asyncio.to_thread(load_active_conversation_summary, thread_id, user_id)),
        _timed("recent_turns", asyncio.to_thread(_voice_turns_for_text)),
    )
    extra_context = ""
    if voice_turns:
        extra_context = (
            "RECENT VOICE EXCHANGE (spoken in this same conversation; continue naturally from it):\n"
            + "\n".join(f"{'User' if t['role'] == 'user' else 'You'}: {t['content'][:400]}" for t in voice_turns[-8:])
            + "\n\n"
        )

    profile_text, world_state_text = format_turn_texts(user_id, world_state, profile, summary, extra_context)

    from backend.db.postgres import get_supabase
    with timing.span("build_context_total"):
        context_result = await build_context(
            user_id=user_id,
            conversation_id=thread_id,
            current_message=user_turn_content,
            world_state=world_state,
            supabase=get_supabase(),
            profile_text=profile_text,
            world_state_text=world_state_text,
        )
    return context_result.text, context_result


def _session_capabilities(system_prompt: str, tool_names: list[str]) -> str:
    """What the model is told it can do: EVERY registered tool, not the per-turn subset in tool_names. With the subset, a tool that was not
    ranked into this turn read as "not available" and the model refused ("I can't check the internet", 2026-12-14); the rescue tool
    (request_more_tools) brings any registered tool into the turn."""
    from backend.agent import ALL_TOOLS
    from backend.voice.honesty import with_session_capabilities

    return with_session_capabilities(system_prompt, [tool.name for tool in ALL_TOOLS], channel="chat")


@app.post("/agent")
async def agent_endpoint(request: Request, body: AgentInput, background_tasks: BackgroundTasks, user_id: str = Depends(get_current_user)):
    from backend.utils import timing
    request_started = time.perf_counter()
    # Deep auto-routing (flag JARVIS_DEEP_AUTO, needs JARVIS_RESEARCH too; both off by default): a research question goes to the Deep graph, which
    # streams the same SSE shape plus progress events. Memory, tool and chat turns never leave this function.
    from backend.research import router as deep_router
    # Rules only (free, offline): did the gate see an outside-world factual question or research phrase? Used for the "Verify with sources" action.
    outside_fact = bool(body.messages) and deep_router.classify(body.messages[-1].content)[0] in ("deep", "ambiguous")
    if body.messages and await routes_to_deep(user_id, body.messages[-1].content):
        return await research_api.run_deep(request, background_tasks, user_id, body)
    timing.start()
    raw_messages = [message.model_dump() for message in body.messages]
    thread_id = str(body.thread_id or uuid4())
    with timing.span("ensure_conversation"):
        is_first_message = await get_or_create_conversation(thread_id, user_id)

    # The checkpointer owns conversation history for this thread — only the
    # newest user message needs to go to the graph; LangGraph replays the
    # rest from Postgres via thread_id.
    user_turn = raw_messages[-1] if raw_messages else None
    if is_first_message and user_turn and user_turn.get("content"):
        background_tasks.add_task(_update_title_async, thread_id, user_id, user_turn["content"])
    user_turn_content = user_turn.get("content", "") if user_turn else ""

    turn = await prepare_text_turn(user_id, thread_id, user_turn_content, is_first_message, request_started)

    async def stream():
        first_content_logged = False
        async for kind, value in text_turn_events(turn):
            if kind == "text":
                if not first_content_logged:
                    first_content_logged = True       # time from request start to the first text the user can read
                    logger.info("[timing] agent first_text_ms=%d before_model_ms=%d",
                                int((time.perf_counter() - request_started) * 1000), turn.timings.get("before_model_total", 0))
                yield f"data: {json.dumps({'content': value})}\n\n"
            elif kind == "web":
                # Tells the app whether to offer "Verify with sources": the web was used, or the gate saw an outside-world factual question.
                if value or outside_fact:
                    yield f"data: {json.dumps({'web': True})}\n\n"
            elif kind == "error":
                yield f"data: {json.dumps({'error': value})}\n\n"
                return
            elif kind == "memory":
                yield f"data: {json.dumps({'memory_status': value['status'], 'detail': value['detail']})}\n\n"
            elif kind == "tool":
                # {"name", "status": "start" | "done"}: the app's activity line. Names only, never arguments or results.
                yield f"data: {json.dumps({'tool': {'name': value['name'], 'status': value['status']}})}\n\n"
            elif kind == "ui":
                # A card (backend/genui.py, JARVIS_GENUI=1 only): validated, clipped fields; the app renders them as plain text.
                yield f"data: {json.dumps({'ui': value})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


async def routes_to_deep(user_id: str, content: str) -> bool:
    """The Deep auto-router decision (flags JARVIS_DEEP_AUTO and JARVIS_RESEARCH, both off by default), shared by /agent and Telegram."""
    from backend.research import router as deep_router, config as research_config
    if not (content and deep_router.enabled() and research_config.enabled()):
        return False
    from backend.research import deps as research_deps
    live = research_deps.live()
    route, reason = await deep_router.decide(content, deep_router.nano_route, lambda q: live.memory(q, user_id))
    logger.info("[router] route=%s reason=%s", route, reason)
    return route == "deep"


TURN_INTERRUPTED = "The response was interrupted. It has not been confirmed saved."
TURN_NOT_SAVED = "Conversation history could not be saved. The response may not be available after reloading."


class TextTurn:
    """Everything one text turn needs before the model runs. Built by prepare_text_turn; consumed by text_turn_events. The app's /agent
    endpoint and the Telegram inbox job (backend/telegram_inbox.py) both go through these two functions, so the agent, tools, memory policy
    and honesty rules are the same on every text channel."""

    def __init__(self, **fields):
        self.__dict__.update(fields)
        self.content = ""              # the text that was released to the user, in full
        self.tools_used: list[str] = []


async def prepare_text_turn(user_id: str, thread_id: str, user_turn_content: str, is_first_message: bool,
                            started: float | None = None, source: str = "text", extra_meta: dict | None = None) -> TextTurn:
    from backend.utils import timing
    started = started if started is not None else time.perf_counter()
    with timing.span("graph_config"):
        graph_config = await owned_graph_config(app.state.graph, thread_id, user_id)
    from backend.tools import registry
    # Tool selection runs alongside the context build (no added wait). [] = offer every tool (flag off, or any selection problem).
    (system_prompt, _context_result), tool_names = await asyncio.gather(
        build_turn_system_prompt(user_id, thread_id, user_turn_content),
        registry.select_tool_names(user_turn_content) if registry.enabled() else _no_tool_filter(),
    )
    system_prompt = _session_capabilities(system_prompt, tool_names)
    timing.mark("before_model_total", int((time.perf_counter() - started) * 1000))
    timings = timing.snapshot()
    timing.log_line("agent", timings)       # numbers only; read with `vercel logs`

    # A user who says the last answer about location/weather/time is wrong (or says "check") gets get_world_state forced for this turn.
    forced_tool = faithfulness.dispute_tool(user_turn_content)
    previous_reply = ""
    if not forced_tool and not is_first_message and faithfulness.needs_previous_reply(user_turn_content):
        # "That's wrong, check again" names no topic: what to re-check is whatever the last answer was about.
        try:
            previous_reply = await asyncio.to_thread(_previous_assistant_message, thread_id, user_id) or ""
        except Exception as exc:
            logger.warning("[faithfulness] previous reply unavailable (%s)", type(exc).__name__)
        forced_tool = faithfulness.dispute_tool(user_turn_content, previous_reply)
    if forced_tool:
        logger.info("[faithfulness] dispute forced=%s", forced_tool)
    return TextTurn(user_id=user_id, thread_id=thread_id, user_turn_content=user_turn_content, graph_config=graph_config,
                    system_prompt=system_prompt, tool_names=tool_names, forced_tool=forced_tool, previous_reply=previous_reply,
                    timings=timings, source=source, extra_meta=extra_meta)


async def text_turn_events(turn: TextTurn):
    """Runs one turn and yields events: ("text", str) as it may be shown, ("tool", {"name", "status"}) when a tool starts and is done (name
    only), ("web", bool) once after the model, ("error", message) and then stops, ("memory", outcome) after the turn is saved.
    turn.content collects the released text; turn.tools_used the tools called. Consumers ignore kinds they do not use (Telegram: text only)."""
    graph = app.state.graph
    user_id, thread_id, user_turn_content = turn.user_id, turn.thread_id, turn.user_turn_content
    messages = [{"role": "user", "content": user_turn_content}] if user_turn_content else []
    # Memory write policy (backend/memory/write_policy.py): extraction reads the USER's words only. A short reply ("yes", "the Lekki one")
    # also gets the assistant's PREVIOUS message as context; looked up now, alongside the model, before this turn is saved.
    prev_assistant_task = None
    if user_turn_content and len(user_turn_content.strip()) <= SHORT_REPLY_CHARS:
        prev_assistant_task = asyncio.create_task(asyncio.to_thread(_previous_assistant_message, thread_id, user_id))
    run = {"web": False, "tools": False, "gate": None}

    async def one_pass(force: str):
        """One run of the graph. Yields the text that may be sent (str), and ("tool", {"name", "status"}) when a tool starts and when it is
        done: the tool's NAME only, never its arguments or result (UI pass C1: the app shows "Checking your calendar..."). Text is held
        (first sentence only) while no tool has been called, so a reply that claims "I checked ..." without a tool call never reaches the
        screen (backend/faithfulness.py)."""
        gate = run["gate"] = faithfulness.ClaimGate()
        run["tools"] = False
        announced: set = set()
        async with asyncio.timeout(120):
            async for chunk in graph.astream(
                {"messages": messages, "system_prompt": turn.system_prompt, "user_id": user_id, "tool_names": turn.tool_names, "force_tool": force,
                 "channel": getattr(turn, "source", None) or "text"},
                config=turn.graph_config,
                stream_mode="messages",
            ):
                msg, metadata = chunk
                if metadata.get("langgraph_node") == "tools":
                    run["tools"] = True
                    name = getattr(msg, "name", None)
                    if name:
                        turn.tools_used.append(name)
                        yield ("tool", {"name": name, "status": "done"})
                        if genui.enabled():
                            card = genui.card_for(name, msg)          # from the tool's artifact: a side channel the model never sees
                            if card:
                                yield ("ui", card)
                    if name == "web_search":
                        run["web"] = True
                    continue  # never yield raw tool results
                calls = getattr(msg, "tool_call_chunks", None) or getattr(msg, "tool_calls", None)
                if calls:
                    run["tools"] = True
                    for call in calls:
                        # A streamed call carries its name in the first piece only; later pieces add arguments (never sent anywhere).
                        name, key = call.get("name"), call.get("id") or call.get("index")
                        if name and key not in announced:
                            announced.add(key)
                            yield ("tool", {"name": name, "status": "start"})
                content = msg.content if hasattr(msg, "content") else str(msg)
                # Preserve standalone whitespace in token-level streaming.
                if not isinstance(content, str) or not content:
                    continue
                stripped = content.strip()
                if stripped.startswith('{"error"') or stripped.startswith('[{'):
                    continue
                out = gate.feed(content, run["tools"])
                if out:
                    yield out
        tail = gate.finish(run["tools"])
        if tail:
            yield tail

    def _released(item):
        if isinstance(item, tuple):          # ("tool", {...}) or ("ui", card): passed on as it is
            return item
        turn.content += item
        return ("text", item)

    try:
        async for text in one_pass(turn.forced_tool):
            yield _released(text)
        gate = run["gate"]
        if gate.flagged and not run["tools"]:
            # The reply opened by claiming a check/action with no tool call. Nothing of it was sent. Retry ONCE with the relevant read-only
            # tool forced; with no such tool, say plainly that nothing was checked.
            retry_tool = faithfulness.dispute_tool(user_turn_content, turn.previous_reply) or faithfulness.claim_tool(gate.text, user_turn_content)
            logger.info("[faithfulness] claim_without_call held=1 retry_tool=%s", retry_tool or "none")
            if retry_tool and await faithfulness.drop_last_turn(graph, turn.graph_config):
                async for text in one_pass(retry_tool):
                    yield _released(text)
                if run["gate"].flagged and not run["tools"]:
                    rewritten = faithfulness.honest_rewrite(run["gate"].text)
                    await faithfulness.replace_last_ai(graph, turn.graph_config, rewritten)
                    yield _released(rewritten)
            else:
                rewritten = faithfulness.honest_rewrite(gate.text)
                await faithfulness.replace_last_ai(graph, turn.graph_config, rewritten)
                yield _released(rewritten)
        elif not run["tools"] and faithfulness.has_claim(turn.content):
            logger.info("[faithfulness] claim_without_call late=1")      # later than the first sentence: logged, cannot be unsent
    except Exception as exc:
        logger.error("Agent stream failed (%s)", type(exc).__name__)
        yield ("error", TURN_INTERRUPTED)
        return
    denied = faithfulness.capability_denial(turn.content)
    if denied:
        # A reply said a capability is missing. Reason code, tool names only: was the tool registered, offered this turn, and was a tool forced?
        from backend.agent import ALL_TOOLS
        registered = denied in {t.name for t in ALL_TOOLS}
        offered = (not turn.tool_names) or denied in turn.tool_names
        reason = "not_registered" if not registered else ("offered_but_refused" if offered else "registered_not_offered")
        logger.warning("[capability] denial tool=%s reason=%s forced=%s", denied, reason, turn.forced_tool or "-")
    yield ("web", run["web"])
    try:
        if turn.source == "text" and not turn.extra_meta:
            await persist_message(thread_id, user_id, "user", user_turn_content)
            await persist_message(thread_id, user_id, "assistant", turn.content)
        else:
            await asyncio.to_thread(persist_turn, thread_id, user_id, "user", user_turn_content, turn.source, turn.extra_meta)
            await asyncio.to_thread(persist_turn, thread_id, user_id, "assistant", turn.content, turn.source, turn.extra_meta)
    except Exception as exc:
        logger.error("Conversation persistence failed (%s)", type(exc).__name__)
        yield ("error", TURN_NOT_SAVED)
        return

    # Extraction remains awaited and non-destructive. DONE confirms the
    # turn was persisted; failures are reported before stream completion.
    if user_turn_content and turn.content:
        previous = None
        if prev_assistant_task is not None:
            try:
                previous = await prev_assistant_task
            except Exception:
                previous = None
        if os.getenv("JARVIS_MEMORY_POLICY", "").strip().lower() == "legacy":
            # Rollback switch: the old extraction (this turn's user AND assistant text, no rules). Set the env var and redeploy.
            outcome = await mem0_remember([{"role": "user", "content": user_turn_content},
                                           {"role": "assistant", "content": turn.content}], user_id=user_id)
        else:
            outcome = await mem0_remember(extraction_messages(user_turn_content, previous), user_id=user_id, instructions=USER_ONLY_RULES)
        yield ("memory", outcome)


async def _no_tool_filter() -> list:
    return []


@app.get("/health")
async def health():
    return {"status": "ok", "version": "3.0.0"}


@app.get("/test/morning-briefing")
async def test_morning_briefing():
    # Global jobs are never callable from the public API, even in development.
    raise HTTPException(404, "Not found")


@app.get("/world-state")
async def get_world_state(user_id: str = Depends(get_current_user)):
    state = await cache_get(user_id)
    if not state:
        return {"status": "empty", "message": "No world state yet. POST to /context/update first."}
    return state


# TEMPORARY — debug/dev endpoints. Remove before Phase 3.
@app.get("/debug/context", dependencies=[Depends(require_development_access)])
async def debug_context(user_id: str = Depends(get_current_user)):
    from backend.db.postgres import get_supabase
    result = await build_context(
        user_id=user_id,
        conversation_id="debug-test",
        current_message="test message",
        world_state=None,
        supabase=get_supabase(),
    )
    return {
        "token_count": result.total_tokens,
        "layers": [
            {"name": l.name, "included": l.included,
             "tokens": l.token_count, "reason": l.reason}
            for l in result.layers
        ],
        "text_preview": result.text[:500],
    }


@app.get("/debug/memories", dependencies=[Depends(require_development_access)])
async def debug_memories(user_id: str = Depends(get_current_user)):
    """
    List all stored Mem0 memories via direct Postgres — development only.
    Uses direct SQL, not Mem0's own get_all(): confirmed by direct testing
    that get_all() underreports real row counts in this config.
    """
    memories = await mem0_get_all(user_id)
    return {
        "count": len(memories),
        "memories": memories,
    }


@app.delete("/debug/memories", dependencies=[Depends(require_development_access)])
async def clear_all_memories(user_id: str = Depends(get_current_user)):
    """Wipe all Mem0 memories — use to start fresh."""
    deleted = await mem0_delete_all(user_id)
    return {"deleted": deleted}
