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

from backend.routers import context, nudges, people, goals, memory, llm, briefing, voice, reminders, users, conversations, internal, eval_api
from backend.scheduler import start_scheduler
from backend.auth import get_current_user, require_development_access
from backend.db.cache import cache_get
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
        "https://89.167.93.25.sslip.io",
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
app.include_router(reminders.router, prefix="/reminders", tags=["reminders"])
app.include_router(users.router, prefix="/users", tags=["users"])
app.include_router(conversations.router, prefix="/conversations", tags=["conversations"])
app.include_router(internal.router, prefix="/internal", tags=["internal"])
app.include_router(eval_api.router, prefix="/internal/eval", tags=["eval"])


from fastapi import Request
from fastapi.responses import StreamingResponse
from backend.agent import build_graph
from backend.db.checkpointer import get_checkpointer, close_checkpointer, owned_graph_config
from backend.ownership import ensure_conversation, persist_turn, require_owned_record, written_row
from backend.context.builder import build_context, _count_tokens
from backend.utils.titles import generate_title
from backend.memory.mem0_client import remember as mem0_remember, get_all_authoritative as mem0_get_all, delete_all as mem0_delete_all
from openai import AsyncOpenAI
import asyncio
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
        profile = res.data or {}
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


async def persist_message(conversation_id: str, user_id: str, role: str, content: str) -> None:
    persist_turn(conversation_id, user_id, role, content, source="text")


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
    summary, layered context). Moved out of agent_endpoint unchanged so the eval endpoint uses the exact
    production prompt. Returns (system_prompt, context_result)."""
    from datetime import datetime, timezone, timedelta
    from zoneinfo import ZoneInfo

    now_utc = datetime.now(timezone.utc)
    tomorrow_str = (now_utc + timedelta(days=1)).strftime("%Y-%m-%d")

    world_state = await cache_get(user_id)

    # If cache is empty, the frontend may still be posting /context/update —
    # wait briefly and retry once before building the system prompt
    if not world_state:
        import asyncio as _asyncio
        await _asyncio.sleep(2)
        world_state = await cache_get(user_id)

    # Use user's local timezone from cached world state if available
    user_tz_str = "UTC"
    if world_state:
        user_tz_str = world_state.get("temporal", {}).get("timezone", "UTC") or "UTC"
    try:
        user_tz = ZoneInfo(user_tz_str)
        now_local = datetime.now(user_tz)
    except Exception:
        now_local = now_utc

    today_str = now_local.strftime("%A, %B %d, %Y")
    time_str = now_local.strftime("%H:%M")
    tomorrow_str = (now_local + timedelta(days=1)).strftime("%Y-%m-%d")

    day_after_str = (now_local + timedelta(days=2)).strftime("%Y-%m-%d")

    if world_state:
        temporal = world_state.get("temporal", {})
        location = world_state.get("location", {})
        weather  = world_state.get("environment", {}).get("weather", {})

        time_of_day = temporal.get("time_of_day", "")
        district    = location.get("district", "")
        city        = location.get("city", "")
        state       = location.get("state", "")
        country     = location.get("country", "")
        _loc_parts = []
        if district and district.lower() != city.lower():
            _loc_parts.append(district)
        if city:
            _loc_parts.append(city)
        if state and state.lower() != city.lower():
            _loc_parts.append(state)
        if country:
            _loc_parts.append(country)
        location_str = ", ".join(_loc_parts)

        temp_c         = weather.get("temp_c")
        feels_like     = weather.get("feels_like_c")
        condition      = weather.get("condition", "")
        description    = weather.get("description", "") or condition
        rain_1h        = weather.get("forecast_1h_rain_prob", 0) or 0
        precip_mm      = weather.get("precipitation_mm", 0) or 0
        is_raining     = precip_mm > 0.1
        tomorrow_rain  = weather.get("tomorrow_rain_prob", 0) or 0
        tomorrow_cond  = weather.get("tomorrow_condition", "")
        uv             = weather.get("uv_index", 0)
        humidity       = weather.get("humidity_pct", 0)
        wind           = weather.get("wind_speed_kmh", 0)

        if is_raining:
            rain_status = f"Raining now ({precip_mm}mm). {int(rain_1h * 100)}% chance next hour."
        elif rain_1h > 0.5:
            rain_status = f"No rain now but {int(rain_1h * 100)}% chance in the next hour."
        else:
            rain_status = f"No rain. {int(rain_1h * 100)}% chance next hour."

        lat = location.get("lat") or world_state.get("_meta", {}).get("lat")
        lng = location.get("lng") or world_state.get("_meta", {}).get("lng")
        coords_line = f"GPS coordinates: {lat}, {lng}\n" if lat and lng else ""

        world_context = (
            f"DATE: {today_str} | TIME: {time_str} ({user_tz_str}) | {time_of_day}\n"
            f"Today ISO: {now_local.strftime('%Y-%m-%d')} | Tomorrow: {tomorrow_str} | Day after: {day_after_str}\n"
            f"For dates beyond tomorrow, calculate from today's ISO date and day-of-week.\n"
            f"LOCATION: {location_str}{(' | GPS: ' + str(lat) + ', ' + str(lng)) if lat and lng else ''}\n"
            f"WEATHER: {temp_c}°C (feels {feels_like}°C), {description}. {rain_status} Tomorrow: {tomorrow_cond} {int(tomorrow_rain * 100)}% rain.\n"
        )
    else:
        world_context = (
            f"DATE: {today_str} | TIME: {time_str}\n"
            f"Today ISO: {now_local.strftime('%Y-%m-%d')} | Tomorrow: {tomorrow_str} | Day after: {day_after_str}\n"
            "Location/weather not available — user needs to grant location permission.\n"
        )

    profile = await get_user_profile(user_id)
    user_name = profile.get("display_name") or ""

    # On a fresh session (no checkpointed history yet for this thread), load
    # the last saved conversation summary as a bridge for continuity
    conversation_context = ""
    summary = load_active_conversation_summary(thread_id, user_id)
    if summary:
        conversation_context = (
            "CONVERSATION SUMMARY (this conversation only):\n"
            + summary
            + "\n\n"
        )

    # Turns spoken by voice in this conversation that the text agent's own history does not contain.
    try:
        from backend.ownership import recent_turns, voice_turns_missing_from_text
        voice_turns = voice_turns_missing_from_text(await asyncio.to_thread(recent_turns, thread_id, user_id, 12))
    except Exception:
        voice_turns = []
    if voice_turns:
        conversation_context += (
            "RECENT VOICE EXCHANGE (spoken in this same conversation; continue naturally from it):\n"
            + "\n".join(f"{'User' if t['role'] == 'user' else 'You'}: {t['content'][:400]}" for t in voice_turns[-8:])
            + "\n\n"
        )

    # Pre-formatted profile text (name + home/work route-tool hints) — kept
    # as rich text from the existing logic rather than build_context()'s
    # simpler internal formatter, so proactive traffic/weather tool-call
    # guidance isn't silently lost.
    name_line = f"USER'S NAME: {user_name} — address them by this name.\n" if user_name else ""
    home_lat  = profile.get("home_lat")
    home_lng  = profile.get("home_lng")
    home_addr = profile.get("home_address") or "Home"
    work_lat  = profile.get("work_lat")
    work_lng  = profile.get("work_lng")
    work_addr = profile.get("work_address") or "Work"
    home_line = (
        f"Home: {home_addr} (coordinates: {home_lat}, {home_lng})\n"
        f"→ For directions home: get_route_and_traffic(user_id, dest_lat={home_lat}, dest_lng={home_lng}, destination_label='Home')\n"
        if home_lat and home_lng else ""
    )
    work_line = (
        f"Work: {work_addr} (coordinates: {work_lat}, {work_lng})\n"
        f"→ For directions to work: get_route_and_traffic(user_id, dest_lat={work_lat}, dest_lng={work_lng}, destination_label='Work')\n"
        if work_lat and work_lng else ""
    )
    profile_text = (f"USER ID (use this exact UUID for ALL tool calls that need user_id): {user_id}\n"
                     + name_line + home_line + work_line) or None
    world_state_text = (conversation_context + world_context) or None


    from backend.db.postgres import get_supabase
    context_result = await build_context(
        user_id=user_id,
        conversation_id=thread_id,
        current_message=user_turn_content,
        world_state=world_state,
        supabase=get_supabase(),
        profile_text=profile_text,
        world_state_text=world_state_text,
    )
    system_prompt = context_result.text
    return system_prompt, context_result


@app.post("/agent")
async def agent_endpoint(body: AgentInput, background_tasks: BackgroundTasks, user_id: str = Depends(get_current_user)):
    raw_messages = [message.model_dump() for message in body.messages]
    thread_id = str(body.thread_id or uuid4())
    is_first_message = await get_or_create_conversation(thread_id, user_id)
    graph_config = await owned_graph_config(app.state.graph, thread_id, user_id)

    # The checkpointer owns conversation history for this thread — only the
    # newest user message needs to go to the graph; LangGraph replays the
    # rest from Postgres via thread_id. prepare_messages()'s summarization
    # logic operated on a full client-sent array, which no longer applies
    # here; it's left in place but unused by this endpoint.
    user_turn = raw_messages[-1] if raw_messages else None
    messages = [user_turn] if user_turn else []

    if is_first_message and user_turn and user_turn.get("content"):
        background_tasks.add_task(_update_title_async, thread_id, user_id, user_turn["content"])

    user_turn_content = user_turn.get("content", "") if user_turn else ""
    system_prompt, context_result = await build_turn_system_prompt(user_id, thread_id, user_turn_content)

    async def stream():
        graph = app.state.graph
        assistant_content = ""
        try:
            async with asyncio.timeout(120):
                async for chunk in graph.astream(
                    {"messages": messages, "system_prompt": system_prompt, "user_id": user_id},
                    config=graph_config,
                    stream_mode="messages",
                ):
                    msg, metadata = chunk
                    if metadata.get("langgraph_node") == "tools":
                        continue  # never yield raw tool results
                    content = msg.content if hasattr(msg, "content") else str(msg)
                    # Preserve standalone whitespace in token-level streaming.
                    if not isinstance(content, str) or not content:
                        continue
                    stripped = content.strip()
                    if stripped.startswith('{"error"') or stripped.startswith('[{'):
                        continue
                    assistant_content += content
                    yield f"data: {json.dumps({'content': content})}\n\n"
        except Exception as exc:
            logger.error("Agent stream failed (%s)", type(exc).__name__)
            yield f"data: {json.dumps({'error': 'The response was interrupted. It has not been confirmed saved.'})}\n\n"
            return
        try:
            await persist_message(thread_id, user_id, "user", user_turn_content)
            await persist_message(thread_id, user_id, "assistant", assistant_content)
        except Exception as exc:
            logger.error("Conversation persistence failed (%s)", type(exc).__name__)
            yield f"data: {json.dumps({'error': 'Conversation history could not be saved. The response may not be available after reloading.'})}\n\n"
            return

        # Extraction remains awaited and non-destructive. DONE confirms the
        # turn was persisted; failures are reported before stream completion.
        if user_turn_content and assistant_content:
            outcome = await mem0_remember([
                {"role": "user", "content": user_turn_content},
                {"role": "assistant", "content": assistant_content},
            ], user_id=user_id)
            yield f"data: {json.dumps({'memory_status': outcome['status'], 'detail': outcome['detail']})}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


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
