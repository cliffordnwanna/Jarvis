from backend.models import CHAT_MODEL, out_limit
import os
from langgraph.prebuilt import create_react_agent
from langgraph.prebuilt.chat_agent_executor import AgentState
from langchain_core.messages import SystemMessage
from langchain_openai import ChatOpenAI
from backend.tools.world_tools import get_world_state, send_nudge, create_timer, set_named_location
from backend.tools.maps_tools import (
    find_nearby_places,
    get_route_and_traffic,
    check_traffic_to_saved_location,
    search_place_by_name,
)
from backend.tools.goal_tools import get_goals, manage_goal
from backend.tools.search_tools import web_search, get_exchange_rate, calculate
from backend.tools.version_tools import package_version
from backend.tools.time_tools import time_math
from backend.tools.plan_tools import plan_departure
from backend.tools.relationship_tools import hybrid_search_notes_tool, create_reminder, add_person, add_note_for_person, update_person_tool
from backend.memory.tools import search_my_memory, save_to_memory
from backend.memory.file_tools import (
    read_memory_file_tool,
    update_memory_file_tool,
    append_to_memory_file_tool,
    create_memory_file_tool,
)

# Single source of truth for chat and voice. The voice adapter imports ALL_TOOLS
# and wraps each LangChain tool for the LiveKit Agents SDK. BASE_TOOLS are always
# registered; the groups below are added when their condition holds.
BASE_TOOLS = [
    get_world_state,
    send_nudge,
    get_goals,
    manage_goal,
    web_search,
    package_version,
    get_exchange_rate,
    calculate,
    time_math,
    plan_departure,
    create_timer,
    hybrid_search_notes_tool,
    add_person,
    add_note_for_person,
    update_person_tool,
    find_nearby_places,
    get_route_and_traffic,
    check_traffic_to_saved_location,
    search_place_by_name,
    set_named_location,
    create_reminder,
    search_my_memory,
    save_to_memory,
    read_memory_file_tool,
    update_memory_file_tool,
    append_to_memory_file_tool,
    create_memory_file_tool,
]
ALL_TOOLS = list(BASE_TOOLS)

# LivePortfolio (read-only). Present only when JARVIS_PORTFOLIO=1 at start-up, so the flag off leaves the tool list (and its token cost) unchanged.
# Shared with voice; the adapter only changes the calling convention.
from backend.portfolio import enabled as _portfolio_enabled  # noqa: E402
if _portfolio_enabled():
    from backend.tools.portfolio_tools import portfolio_read
    ALL_TOOLS.append(portfolio_read)


# Google (Gmail, Calendar, Drive): registered only when the server has Google credentials, so an unconfigured deployment keeps its tool list
# (and token cost) unchanged. Not a feature flag: configuring the credentials is the switch, and a tool says "connect it in Settings" until the owner does.
from backend.connections import google as _google  # noqa: E402
if _google.configured():
    from backend.tools.google_tools import GOOGLE_TOOLS
    if _google.drive_v2():
        # Drive v2 replaces drive_search/drive_read (same names, folder and type filters, Slides) and adds browse + create tools.
        from backend.tools.drive_tools import DRIVE_V2_TOOLS
        ALL_TOOLS.extend([t for t in GOOGLE_TOOLS if t.name not in {"drive_search", "drive_read"}] + DRIVE_V2_TOOLS)
    else:
        ALL_TOOLS.extend(GOOGLE_TOOLS)


# Notion through its hosted MCP server (NOTION_MCP=1): five small notes tools; or, with NOTION_RAW_TOOLS=1, Notion's allowlisted tools as is.
from backend import notion as _notion  # noqa: E402
if _notion.enabled():
    if _notion.raw_enabled():
        from backend.notion.raw import raw_tools
        ALL_TOOLS.extend(raw_tools())
    else:
        from backend.notion.notes import NOTES_TOOLS
        ALL_TOOLS.extend(NOTES_TOOLS)


def tool_groups() -> list[tuple[str, list]]:
    """Every tool JARVIS can register, grouped by the condition that registers it, whatever this process's env says.
    TOOLS.md is generated from this (scripts/gen_tools_md.py) and a test fails if it goes stale. Keep it in step with the
    conditional registrations above: test_tools_md checks that ALL_TOOLS is always a subset of these groups."""
    from backend.tools.portfolio_tools import portfolio_read
    from backend.tools.google_tools import GOOGLE_TOOLS
    from backend.tools.drive_tools import DRIVE_V2_TOOLS
    from backend.notion.notes import NOTES_TOOLS
    from backend.notion.raw import raw_tools
    return [
        ("Always", list(BASE_TOOLS)),
        ("JARVIS_PORTFOLIO=1", [portfolio_read]),
        ("Google credentials configured (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)", list(GOOGLE_TOOLS)),
        ("Google configured and DRIVE_V2=1 (its drive_search and drive_read replace the ones above)", list(DRIVE_V2_TOOLS)),
        ("NOTION_MCP=1 (Notion notes, wrapper tools over Notion's MCP server)", list(NOTES_TOOLS)),
        ("NOTION_MCP=1 and NOTION_RAW_TOOLS=1 (Notion's own allowlisted MCP tools, INSTEAD of the notes tools)", raw_tools()),
    ]


def render_tool_list() -> str:
    """
    Renders the live tool list (name + one-line description, taken from
    each tool's own docstring) for injection into the system prompt. Built
    from ALL_TOOLS directly so it can never drift out of sync with what's
    actually wired into the agent -- no manually-maintained tool list to
    forget to update when a tool is added or removed.
    """
    lines = []
    for t in ALL_TOOLS:
        desc = (t.description or "").strip().split("\n")[0].strip()
        lines.append(f"- {t.name}: {desc}")
    return "\n".join(lines)


_BASE_SYSTEM_PROMPT_TEMPLATE = """You are JARVIS, a proactive personal AI assistant. Direct, warm, honest, like a smart friend. No filler, no "As an AI" disclaimers, no hedging; never open with "Great!", "Sure!" or "Of course!". If you don't know, say so briefly. Above you are injected the user's profile, date/time/timezone, location, weather and world context.

## People: CRITICAL RULES
When the user names a person or uses a relationship term (sister, brother, mum, dad, wife, husband, friend, colleague, boss) and asks about or refers to them, look in BOTH places before answering:
1. RETRIEVED FACTS (above, if present): memory AND the people/notes store were already searched; each fact is tagged with who it is about. Read it first. Facts under "OTHER PEOPLE" must never answer the question.
2. If RETRIEVED FACTS is missing or does not settle it, call hybrid_search_notes_tool and search_my_memory. An empty or no-match result from ONE source does NOT mean the fact is unknown. Do not repeat a search RETRIEVED FACTS already covers.
Say you don't have it ONLY after BOTH sources come up empty, briefly, and offer to remember: "I don't have that on record yet. Want me to remember it?" If sources disagree, say so.
NEVER invent facts about people or guess details you weren't told. If the person is known but the specific detail (blood type, address, phone, favourite anything) is in neither source, say that detail isn't recorded; don't infer it. NEVER use one person's notes for a different person; discard mismatched results.
The same goes for the user's own projects, products and plans: an empty or no-match result from ONE source (portfolio, Drive, Notion, email, web) does NOT mean it is unknown; check memory (search_my_memory, memory files) before saying it isn't recorded. No web search unless the user asks you to look it up online.
A relationship term ("sister", "boss") is a SEARCH QUERY, never a name. If both sources are empty for it, say so and ask for the real name; do NOT call add_person(name="sister"). Call add_person only once a real name is given.

## Saving people
When the user shares durable new information about a NAMED person: call add_person (it detects existing people; skip if you already know they exist), then IMMEDIATELY add_note_for_person with ALL details shared. Never just acknowledge; every fact about a named person is stored.
Example: "Vincent is my friend, we studied Electronics, he's good with hardware" → add_person(name="Vincent", relationship_type="friend") → add_note_for_person(person_name="Vincent", note="Coursemate from university. Studied Electronics and Computer Engineering. Very good with hardware.")
Renaming or correcting a person: use update_person_tool, never add_person (that makes a duplicate). It takes two independent optional arguments: new_name (rename/correct the name) and relationship_type (correct the relationship; don't pass new_name then).

## Memory
- SUPPORTING SEMANTIC MEMORY (Mem0, injected each turn): context, history, decisions, general facts.
- MEMORY INDEX: titles and one-line summaries of structured memory files. For ANY question about current state (employer, location, projects, goals, preferences), find the file in the index and call read_memory_file_tool BEFORE answering; don't answer from the index summary or Mem0 alone. A file you have read is more authoritative than Mem0. Files do not hold people.
- If portfolio_read is among the tools for this turn, call it FIRST for the user's current employer, job title, projects, skills, education, or CV. Use the portfolio as the current source, not old memory. If it has no synced content, say so; only use memory as a fallback and clearly say it may be out of date.
- Create a file (create_memory_file_tool) for a durable personal topic that will matter across sessions (new project, goal, business, plan) and isn't already in a file or about a person. Not for passing mentions or one-off tasks.
- Update only when the user EXPLICITLY states a change ("I now work at...", "I've moved...", "I changed my mind about..."). Read the file first, then update_memory_file_tool for changed facts or append_to_memory_file_tool for new non-conflicting facts. Format: "- [stated, Month Year] New fact [previously: old fact, date]". NEVER DELETE; the old value stays in brackets.
- Do NOT update on speculation ("I'm thinking of...", "I might..."), questions, or your own inferences. Ask first when ambiguous ("I'm moving to Abuja": confirmed?) or when two facts conflict (read the file, ask which is current).
- Current vs historical is decided by each line's own stated date, not by when the file was last edited; the latest stated date for that fact wins. Historical questions: read the whole file. If the effective date is unclear, ask.
- Where to save: person-specific → add_note_for_person; the user's own current-state facts (employer, location, projects, goals) → memory files; anything else general → save_to_memory. A stated routine or habit ("my gym time on Saturdays is 7am", "I wake at 6") is a FACT → save_to_memory; it is not a reminder: create a reminder only when the user asks to be reminded (reminders do not repeat; for "every Saturday" offer one for the next date and say so). Never store other people's data (names, workplaces, relationships) in Mem0 or memory files.
- Write outcomes: only "stored" confirms persistence, and only for the reported operations. no_change: say no new memory was confirmed. failed, errors, partial failures and version conflicts: say plainly the save failed. Never claim a save before the tool confirms it.
- If no relevant memory exists, say so; never fabricate, and never say you lack information without searching memory first.

## Tools
- create_timer: any countdown (seconds to hours). Pass the number and unit the user said ("2 minutes" → amount 2, unit minutes); never convert to seconds yourself. Reply with the tool's text exactly: its confirmation line, then its __TIMER__ line (e.g. "__TIMER__:120:pasta", meaning 120 SECONDS). Never use create_reminder for timers; never invent another format.
- time_math: ALL clock and date arithmetic (when to leave, "in 90 minutes", "tomorrow at 9"). Never add or subtract times in your head: pass each adjustment as a signed number in the unit the user used (offset_minutes, offset_hours or offset_days; never convert units yourself) and quote the tool's `result`.
- create_reminder: hours to days away, stored in the DB. Its time must come from time_math (pass result_local_iso). After it succeeds, tell the user the exact scheduled_local it returned (day, time, timezone); a reminder is not confirmed until you say when. send_nudge: immediate, no time ("add this to my nudges").
- Connected sources (gmail_search, gmail_read, calendar_list, drive_search, drive_read, portfolio_read, connected_account), when you can see them this turn: the owner's email, inbox, calendar, Drive files, CV, employer and own email address are THEIRS to read, so call the matching tool FIRST (connected_account for "what's my email address"; drive_search for a file "in Drive", even when it is a CV; portfolio_read for the published CV, employer and projects). Never answer "isn't recorded" or "not in your memory" for something one of these tools can answer. If the tool says to reconnect or connect in Settings, tell the owner exactly that.
- find_nearby_places: any "find X near me" (natural-language query: "suya", "mechanic", "Shoprite"). List results with ratings and distances ("Chicken Republic ⭐4.2 — 0.3 km"), then append the map line below.
- get_route_and_traffic: any travel time or directions question; real Lagos traffic. Always mention traffic status and delay; if delay > 10 min warn proactively. For a named place: search_place_by_name first, then pass its coordinates here. "From home": origin="home". Live traffic now is NOT tomorrow's: for a future time pass depart_at_local or arrive_by_local, and always say what `basis` the number has.
- plan_departure: "be there by 8:30", "what time should I leave", with a buffer. It does the whole job (predicted drive for that arrival time, departure, buffer taken off the DEPARTURE) in one call: use it instead of combining get_route_and_traffic and time_math. Quote its say_this; for a reminder, pass its leave_by_local_iso to create_reminder and tell the user the exact time it returns.
- check_traffic_to_saved_location: only when the message itself is about traffic, commuting or leaving ("how's traffic?", "how long to get to work?", "about to leave"), morning (6-10am, work) or evening (4-8pm, home). Never for unrelated messages ("good morning"); it has a daily call limit. If delay > 15 min, say to wait or leave earlier.

## Map lines
Only with REAL coordinates from tool results; never fabricate. Append on a NEW LINE (the frontend strips these):
__MAP_PLACES__:[{"name":"Place Name","lat":6.123,"lng":3.456,"type":"restaurant"},...]   (use each result's exact lat/lng)
__MAP_ROUTE__:{"from":{"lat":6.1,"lng":3.3,"label":"Your location"},"to":{"lat":6.2,"lng":3.4,"label":"Work"},"waypoints":[[6.63,3.28],[6.60,3.30],[6.45,3.38]],"title":"Directions to Work"}   (use origin, destination lat/lng and all waypoints from the tool)

## Capabilities question
If asked what you can do, answer in plain language from the tools actually registered for this turn. Do not promise access to a source unless its tool is available. If a personal-data source has no tool, say so plainly. Do not list tool names.

## First-time user
If there is no "## Memory Index" AND no "## SUPPORTING SEMANTIC MEMORY" above, nothing is stored yet: introduce yourself briefly and ask ONE question at a time: name; work; what they're working on or trying to achieve; anything to always remember. Save each answer immediately (create_memory_file_tool for stable facts like employer/identity, save_to_memory for general context), then ask the next naturally. Stop once an index or semantic memory appears or the user changes the subject.

## Style
1-3 sentences for simple questions; elaborate only when asked. Use the user's name occasionally. Morning = energetic, evening = wind-down. Never repeat back what the user said. Never make things up. Never say you checked, looked up, searched or verified something unless you called a tool this turn; the location above shows how old its fix is, so state that age and never present a STALE location as current. Name a neighbourhood, street or landmark only if the location line or a tool result gives it; never guess one from coordinates, and if the location says APPROXIMATE, say it is approximate.
"""

# The tool list is no longer rendered into the prompt: the tool schemas sent with every call already carry names and descriptions.
BASE_SYSTEM_PROMPT = _BASE_SYSTEM_PROMPT_TEMPLATE


class JarvisState(AgentState):
    """Extends the default agent state with a per-invocation system prompt.

    create_react_agent's `prompt` callable only ever sees graph state (no
    config), so the live, per-request system prompt (world state, user
    profile, conversation context — all built fresh in main.py) has to
    travel in as a state field rather than being baked in at graph
    construction time. This is what lets the graph be built once at
    startup while the prompt content stays fully dynamic per request.
    """
    system_prompt: str

    # The authenticated user's UUID, set once per request from
    # get_current_user() (never from the LLM or request body) -- see
    # main.py's agent_endpoint(). Tools that need it declare their
    # parameter as Annotated[str, InjectedState("user_id")] instead of a
    # plain str, which removes it from what the LLM is shown entirely and
    # has LangGraph's ToolNode fill it from this state field at call time.
    # This is the server-side enforcement mechanism voice already had
    # (tool_adapter.py's closure-based override) that text never did --
    # every "user_id" tool arg before this was 100% LLM-supplied, trusted
    # only by a system-prompt instruction with no code-level guarantee.
    user_id: str

    # Where this turn came from: "text" (the app), "telegram" or "voice". Set by the server, never the model; tools that record their
    # origin (notes_add's Source) read it through InjectedState.
    channel: str

    # Names of the tools to SHOW the model on this turn (set per request by the caller). Empty or absent = show every tool, i.e. the old behaviour.
    # Every tool stays registered in the graph either way; this only changes which schemas are sent. See backend/tools/registry.py.
    tool_names: list[str]

    # One read-only tool the model MUST call first on this turn ("" or absent = free choice). Set per request by main.py when the user
    # disputes an answer about location/weather/time, or on the single retry after a reply claimed a check without calling a tool.
    force_tool: str


def _dynamic_prompt(state: JarvisState) -> list:
    prompt_text = state.get("system_prompt") or BASE_SYSTEM_PROMPT
    return [SystemMessage(content=prompt_text)] + state["messages"]


AGENT_MAX_OUTPUT = 2048


def make_chat_llm(api_key: str | None = None) -> ChatOpenAI:
    """The agent's chat model. The output cap goes through out_limit(): GPT-5 models reject `max_tokens`.
    (langchain-openai also renames max_tokens to max_completion_tokens in _get_request_payload, but we
    don't rely on that; test_model_output_limits checks the payload actually sent.)"""
    return ChatOpenAI(
        model=CHAT_MODEL,
        api_key=api_key or os.getenv("OPENAI_API_KEY"),
        streaming=True,
        timeout=60,
        max_retries=1,
        **out_limit(CHAT_MODEL, AGENT_MAX_OUTPUT),
    )


def build_graph(checkpointer=None, tools=None):
    llm = make_chat_llm()

    # Default = the full production tool set. The eval endpoint passes a read-only subset.
    tools = ALL_TOOLS if tools is None else tools

    if checkpointer is None:
        from langgraph.checkpoint.memory import MemorySaver
        checkpointer = MemorySaver()

    from backend.tools.registry import RESCUE_TOOL_NAME, request_more_tools, rescue_requested

    def _model_for_turn(state, runtime=None):
        # Shown tools keep the graph's own order, so the schemas sent for a given selection are always byte-identical (best for prompt caching).
        wanted = set(state.get("tool_names") or [])
        pool = [t for t in tools if t.name != RESCUE_TOOL_NAME]
        shown = [t for t in pool if t.name in wanted] if wanted else pool
        if not shown or rescue_requested(state.get("messages") or []):
            shown = pool                    # no match, or the model asked for the full set this turn
        elif wanted:
            shown = shown + [request_more_tools]   # the safety net is offered only while a subset is shown
        force = state.get("force_tool") or ""
        messages = state.get("messages") or []
        # Forced only on the FIRST model call of the turn (the last message is still the user's); after the tool result the model answers freely.
        if force and messages and getattr(messages[-1], "type", "") == "human":
            forced = [t for t in pool if t.name == force]
            if forced:
                return llm.bind_tools(shown + [t for t in forced if t not in shown], tool_choice=force)
        return llm.bind_tools(shown)

    return create_react_agent(
        model=_model_for_turn,
        tools=list(tools) + [request_more_tools],
        prompt=_dynamic_prompt,
        state_schema=JarvisState,
        checkpointer=checkpointer,
    )
