"""Per-turn tool selection: offer the model only the tools this message can plausibly need.

Why: all 24 tool schemas are sent on every model call (about 3,900 tokens as OpenAI counts them, measured). A turn like "who is my sister?" needs
three of them. The selector keeps a small always-on core (the memory lookups) and adds the best matches by embedding similarity plus a few
exact-word triggers for tools whose name is a safety property (the timer sentinel). The tool *implementations* are untouched and every tool stays
registered in the graph; only what the model is *shown* changes.

Safe by construction:
  * Off unless JARVIS_TOOL_REGISTRY=1 (or an eval request asks for it): the default behaviour is unchanged.
  * Any failure (embedding error, missing key, bad input) returns [] which means "offer every tool".
  * Tool names are matched against the real tool list, so a name that drifts out of ALL_TOOLS is simply skipped (a test guards it).
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import re
from collections import OrderedDict

from langchain_core.tools import tool

logger = logging.getLogger(__name__)

# Always offered: the three lookups that most answers need. They cost about 640 tokens together.
CORE = ("search_my_memory", "read_memory_file_tool", "hybrid_search_notes_tool")

# How many tools to add from the similarity ranking on top of the core.
DEFAULT_K = 6

# Extra text that is embedded with each tool so that the way people ASK for it matches it. Data, not logic: edit freely.
HINTS = {
    "get_world_state": "current time, date, weather, temperature, rain, where am I",
    "get_goals": "my goals, what am I working towards, progress",
    "manage_goal": "add, update, complete or drop a goal",
    "web_search": "look it up online, search the web, latest news, who is, what is, current price",
    "get_exchange_rate": "convert currency, dollars to naira, exchange rate",
    "package_version": "latest version of a library or package, newest release, current version on pypi or npm",
    "calculate": "calculate, maths, percent, how much is, add up",
    "time_math": "in 90 minutes, tomorrow at 9, next Friday, how long until, add or subtract minutes from a time, time arithmetic",
    "plan_departure": "what time to leave, be there by, arrive by, get to work on time with a buffer, when should I set off",
    "create_timer": "timer, countdown, set a timer for minutes or seconds",
    "create_reminder": "remind me, reminder tomorrow, call on Friday, at a date and time",
    "send_nudge": "add to my nudges, nudge me",
    "find_nearby_places": "find near me, nearest, restaurant, mechanic, shop, around here",
    "get_route_and_traffic": "directions, how long to get to, route, travel time, traffic to a place",
    "check_traffic_to_saved_location": "how is traffic, leaving for work or home, commute",
    "search_place_by_name": "where is a named place, address of, locate a place",
    "set_named_location": "save this place as home or work, remember this location",
    "add_person": "new person, meet someone, my friend named, add a contact",
    "add_note_for_person": "note about a person, remember that someone likes or works at, tell me about their details",
    "update_person_tool": "rename a person, correct their name, change relationship",
    "portfolio_read": "my portfolio, CV, resume, my projects, what projects do I have, my skills, list my skills, my experience, where do I work now, current job title, employer, my education, cover letter",
    "connected_account": "what's my email address, my email, which Google account is connected, what email do I use",
    "gmail_search": "my email, inbox, find an email from, did I get a message about, unread mail, latest email",
    "gmail_read": "open that email, read the message, what does the email say",
    "gmail_compose_link": "draft an email, write an email to, send an email, compose a message",
    "calendar_list": "my calendar, what's on tomorrow, meetings this week, am I free, schedule, appointments",
    "calendar_create_event": "add to my calendar, schedule a meeting, book an event, put it in my calendar",
    "calendar_update_event": "move my meeting, reschedule the event, change the calendar entry, rename the event",
    "drive_search": "find the doc named, my Google Drive, where is my spreadsheet, find the file",
    "drive_read": "open that doc, read the file, what does the document say, contents of the sheet",
    "drive_list_folder": "what's in my folder, check the folder for a document, list the files in a Drive folder",
    "drive_recent": "my recent files, last document I edited, recent spreadsheets in Drive",
    "drive_create_doc": "write this up as a doc, create a Google Doc, put this in a document",
    "drive_create_sheet": "make me a spreadsheet, create a budget sheet, put this in a Google Sheet, tracker sheet",
    "drive_append_sheet": "add rows to my sheet, log this in the spreadsheet, append to the tracker",
    "notes_add": "take a note, note this down, jot this, write a note in Notion, add to my notes",
    "notes_recent": "my notes, what notes did I take today, latest notes, recent notes in Notion",
    "notes_find": "find my note about, search my notes, what did I write about, in Notion",
    "notes_read": "open that note, read the Notion page, what does the note say",
    "notes_append": "add to that note, append to the note, update my note",
    "save_to_memory": "remember this, save this, note that, I prefer, I like",
    "create_memory_file_tool": "new project, new goal, start a business, a durable topic to keep",
    "update_memory_file_tool": "I moved, I now work at, I changed, I left, update my employer or location",
    "append_to_memory_file_tool": "add a new fact to an existing topic file",
}

# An explicit request to use the internet. Always offers web_search (a miss made the agent say "I can't check the internet", 2026-12-14),
# and faithfulness.dispute_tool reads it as a request, never as a dispute about the user's own location.
SEARCH_INTENT = re.compile(
    r"\b(?:search|check|look|browse|ask)\b.{0,20}\b(?:the\s+)?(?:internet|web|online|google)\b"
    r"|\b(?:look\s+(?:it|that|this|them|him|her)?\s*up|find\b.{0,60}\bonline|on\s+the\s+(?:internet|web)|search\s+online|web\s+search)\b"
    r"|\bgoogle\b(?!\s+(?:drive|calendar|docs?|sheets?|slides|account|maps|photos))",
    re.I)

# Exact-word triggers: if the message matches, the tool is offered regardless of ranking. Kept to cases where a miss would be a visible defect.
TRIGGERS = {
    "create_timer": re.compile(r"\b(timer|countdown|stopwatch)\b|\b(in|for)\s+\d+\s*(sec|second|min|minute|hour|hr)s?\b", re.I),
    "create_reminder": re.compile(r"\bremind(er|ers)?\b", re.I),
    # Any message that mentions a clock time, a deadline or leaving: the model must not do that arithmetic itself.
    "time_math": re.compile(r"\b(remind(er|ers)?|deadline|by \d|at \d|\d\s*(am|pm)|o'?clock|tomorrow|tonight|next (mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I),
    "plan_departure": re.compile(r"\b(be (there|at)|arrive( by)?|what time (should|do) i (leave|set off|head)|when (should|do) i (leave|set off)|on time)\b", re.I),
    "get_exchange_rate": re.compile(r"\b(exchange rate|naira|usd|dollars?|euros?|pounds?|convert)\b", re.I),
    "calculate": re.compile(r"\b(calculate|how much is|percent|%)\b|\d\s*[\+\-\*/x×]\s*\d", re.I),
    "find_nearby_places": re.compile(r"\b(near me|nearby|nearest|around here|closest)\b", re.I),
    "get_route_and_traffic": re.compile(r"\b(directions?|route|traffic|how long to get|drive|be (there|at)|arrive by|leave)\b", re.I),
    "check_traffic_to_saved_location": re.compile(r"\b(traffic|commute|leaving now|about to leave)\b", re.I),
    "portfolio_read": re.compile(
        r"\b(portfolio|c\.?v\.?|r[eé]sum[eé]|my projects?|my skills|add to my portfolio|cover letter|"
        r"where (do|did) i work( now)?|what projects do i have|list (my )?skills?|current (job title|employer|role))\b", re.I),
    "connected_account": re.compile(r"\b(my e-?mail( address)?|e-?mail address|which (google )?account|what e-?mail do i)\b", re.I),
    "gmail_search": re.compile(r"\b(e-?mails?|inbox|gmail|unread mail)\b", re.I),
    "gmail_compose_link": re.compile(r"\b(draft|write|compose|send)\b.{0,30}\b(e-?mail|message to)\b", re.I),
    "calendar_list": re.compile(r"\b(calendar|meetings?|appointments?|agenda|am i free|my schedule|on my schedule)\b", re.I),
    "calendar_create_event": re.compile(r"\b(add|put|schedule|book|set up)\b.{0,40}\b(calendar|meeting|event)\b", re.I),
    "drive_search": re.compile(r"\b(google drive|my drive|(in|on|from|to) (my |the )?drive|the (doc|document|spreadsheet|sheet|file) (named|called))\b", re.I),
    "notes_add": re.compile(r"\b(take (a )?notes?|make a note|note (this|that|it) down|jot (this|that|it)? ?down|add (it |this )?to my notes)\b", re.I),
    "notes_recent": re.compile(r"\b(my notes|notes? (i|I) (took|taken|wrote|made)|recent notes|latest notes|notes? (from )?today)\b", re.I),
    "notes_find": re.compile(r"\b(notion|in my notes|my notes? (about|on))\b", re.I),
    "drive_list_folder": re.compile(r"\b(folder)\b", re.I),
    "drive_create_doc": re.compile(r"\b(google doc|(make|create|write)\b.{0,30}\b(doc|document))\b", re.I),
    "drive_create_sheet": re.compile(r"\b(google sheet|(make|create|start)\b.{0,30}\b(sheet|spreadsheet))\b", re.I),
    "web_search": SEARCH_INTENT,
    "package_version": re.compile(r"\b(?:latest|newest|current|most\s+recent)\b.{0,40}\b(?:version|release)s?\b|\b(?:version|release)\s+of\b", re.I),
}

_vectors: dict[str, list[float]] | None = None
_lock = asyncio.Lock()
_cache: "OrderedDict[str, list[str]]" = OrderedDict()
_CACHE_MAX = 256


RESCUE_TOOL_NAME = "request_more_tools"


@tool(RESCUE_TOOL_NAME)
def request_more_tools(reason: str = "") -> str:
    """Call this only if none of the tools you can see can do what the user asked. All tools are then available on your next step."""
    logger.info("[registry] rescue: the model asked for the full tool set")
    return "All tools are now available. Continue with the request."


def rescue_requested(messages: list) -> bool:
    """True if the model called the rescue tool since the user's latest message (so the full set is shown for the rest of this turn)."""
    for m in reversed(messages):
        kind = m.__class__.__name__
        if kind == "HumanMessage":
            return False
        if kind == "ToolMessage" and getattr(m, "name", None) == RESCUE_TOOL_NAME:
            return True
    return False


def enabled() -> bool:
    return os.getenv("JARVIS_TOOL_REGISTRY", "").strip() == "1"


def _tool_text(tool) -> str:
    first = (tool.description or "").strip().split("\n")[0].strip()
    return f"{tool.name}: {first}. {HINTS.get(tool.name, '')}".strip()


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


async def _embed(texts: list[str]) -> list[list[float]]:
    from openai import AsyncOpenAI
    client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    res = await client.embeddings.create(model="text-embedding-3-small", input=[t[:2000] for t in texts])
    return [d.embedding for d in res.data]


async def _tool_vectors() -> dict[str, list[float]]:
    """Embeds every tool description once per process (24 short texts, one call), then reuses the vectors."""
    global _vectors
    if _vectors is not None:
        return _vectors
    async with _lock:
        if _vectors is None:
            from backend.agent import ALL_TOOLS
            vecs = await _embed([_tool_text(t) for t in ALL_TOOLS])
            _vectors = {t.name: v for t, v in zip(ALL_TOOLS, vecs)}
    return _vectors


def rank(query_vec: list[float], vectors: dict[str, list[float]], exclude: set[str], k: int) -> list[str]:
    scored = sorted(((_cosine(query_vec, v), n) for n, v in vectors.items() if n not in exclude), reverse=True)
    return [n for _, n in scored[:k]]


def triggered(query: str, valid: set[str]) -> list[str]:
    return [n for n, rx in TRIGGERS.items() if n in valid and rx.search(query or "")]


async def select_tool_names(query: str, k: int = DEFAULT_K) -> list[str]:
    """Names of the tools to offer for this message. [] means "offer everything" (the safe default on any problem)."""
    from backend.utils import timing
    query = (query or "").strip()
    if len(query.split()) < 3:          # "yes", "do it", "and then?": too little to rank on; a follow-up may need any tool
        logger.info("[registry] fallback=all reason=short_message")
        return []
    from backend.tools.confirm import is_yes
    if is_yes(query):                   # "yes please create it": the answer to a write preview; the tool that asked must be offered
        logger.info("[registry] fallback=all reason=confirmation")
        return []
    key = f"{k}|{query.lower()}"
    if key in _cache:
        _cache.move_to_end(key)
        return list(_cache[key])
    try:
        with timing.span("tool_select"):
            from backend.agent import ALL_TOOLS
            valid = {t.name for t in ALL_TOOLS}
            vectors, qv = await asyncio.gather(_tool_vectors(), _embed([query]))
            chosen = [n for n in CORE if n in valid]
            forced = [n for n in triggered(query, valid) if n not in chosen]
            chosen += forced
            ranked = rank(qv[0], vectors, set(chosen), k)
            chosen += ranked
        # Names and counts only, never the message text. `forced` = tools added by an exact-word trigger; `ranked` = by similarity.
        logger.info("[registry] offered=%d forced=%s ranked=%s", len(chosen), ",".join(forced) or "-", ",".join(ranked))
    except Exception as exc:
        logger.error("[registry] fallback=all reason=error(%s)", type(exc).__name__)
        return []
    _cache[key] = chosen
    if len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return list(chosen)
