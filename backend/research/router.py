"""Should this chat turn go to Deep research? Decided on the server, inside /agent, so the composer needs no toggle.

Order (first match wins), all deterministic except the last step:
  1. "/deep <question>" forces Deep (the prefix is removed).
  2. Anything about the user's own world or an action (reminders, timers, people, goals, calendar, maths, money conversion, directions, "what do you know
     about me", "do you remember") stays in normal chat. Memory and tools are never routed to the web.
  3. An explicit research phrase ("research", "look up", "compare", "latest", "find out", "sources for", "what's the salary for") goes to Deep.
  4. A question that looks like an outside-world factual question but has no clear phrase is AMBIGUOUS: one cheap nano call decides, and any
     error or timeout means normal chat. Everything else is normal chat.
Embedding similarity was considered, but this app does not compute a message embedding on the normal path (only when the tool registry is on), so
adding one would add latency to every turn; the rules above cost nothing and the eval measures them (eval/run_router_eval.py).
"""
from __future__ import annotations

import asyncio
import os
import re
from typing import Awaitable, Callable

DEEP_PREFIX = re.compile(r"^\s*/deep\b[:\s]*", re.I)

# Stay in chat: the user's own world, memory, actions and tools.
_CHAT = re.compile(
    r"\b(remind|reminder|timer|alarm|stopwatch|schedule|calendar|appointment|meeting|birthday|anniversary|todo|to-do|note that|remember (?:that|this)|"
    r"do you remember|what do you know|what did i|did i (?:tell|say|mention)|tell me about my|my (?:wife|husband|partner|girlfriend|boyfriend|mum|mom|dad|"
    r"brother|sister|friend|friends|boss|manager|team|goal|goals|plan|plans|day|week|morning|evening|memory|memories|nudges?|contacts?|people)|"
    r"add (?:a )?(?:person|contact|goal|note|event)|"
    # Connected sources (Gmail, Drive, the portfolio) are the owner's own data: a tool answers, never the web ("latest" must not send them to Deep).
    r"e-?mails?|inbox|gmail|google drive|my drive|drive for|portfolio|c\.?v\.?|r[eé]sum[eé]|where (?:do|did) i work|"
    r"directions?|route|how long (?:will|does) it take to (?:get|drive|walk)|traffic|leave by|depart|"
    r"convert|exchange rate|how much is \d|calculate|what is \d|\d+\s*[-+*/x×÷%]\s*\d+|"
    r"weather|forecast|what time|what day|what(?:'s| is) the (?:date|time)|good (?:morning|evening|night)|thanks?|thank you)\b",
    re.I,
)

# Research phrases: the user is asking to look things up in the outside world.
_DEEP = re.compile(
    r"\b(research|look (?:it |this |that )?up|look up|find out|search (?:for|the web|online)|search up|google|"
    r"compare|comparison|versus|vs\.?|pros and cons|current (?:price|rate|salary|state|version|law|rules?)|up[- ]to[- ]date|"
    r"news (?:about|on)|what(?:'s| is) happening|sources?|with (?:links|citations|references)|cite|evidence|according to|"
    r"salary (?:range|for)|how much (?:does|do|is|are) .{3,60}(?:earn|cost|pay|charge)|requirements? (?:for|to)|eligib|visa|subclass|"
    r"market (?:size|share)|statistics|statistic|study|studies|review of|reviews of|best .{3,40} (?:in|for|of) 20\d\d)\b",
    re.I,
)

# Looks like an outside-world factual question but names no research phrase: let nano decide.
_FACTUAL = re.compile(r"^\s*(?:in (?:what|which)|what|who|when|where|which|how (?:many|much|old|tall|big|long)|is|are|was|were|did|does|do)\b", re.I)
_ACTION_START = re.compile(r"^\s*(?:call|text|message|email|whatsapp|ring|phone)\b", re.I)
_PERSONAL = re.compile(r"\b(?:i|me|my|mine|we|our|you|your)\b", re.I)
# Weak research words: "the latest news" is research, "my latest invoice" is the owner's own world.
_SOFT_DEEP = re.compile(r"\b(?:latest|most recent|newest)\b", re.I)
_OWN = re.compile(r"\b(?:i|me|my|mine)\b|\b(?:i'm|i've|i'd)\b", re.I)

NANO_SYSTEM = (
    "Decide if a chat message needs a researched, cited web answer. Reply JSON {\"route\": \"deep\"|\"chat\"}. "
    "deep: asks for facts about the outside world that a fresh web lookup would settle and a citation would help: time-sensitive things (prices, rules, "
    "versions, news), niche or numeric facts, and any factual question about a specific company, software product, programming language, person or law "
    "(who created it, when it was founded or released), even a famous one, because a citation helps. "
    "chat: generic textbook knowledge with no named product or company (a country's capital, basic science, arithmetic, how a common thing works). "
    "chat: anything about the user, their people, memory, plans, tools, small talk, opinions, writing help. ALSO chat when the question is about a specific "
    "named person, place, project, product, business or tenant that could belong to the user's own life (a private-sounding or unfamiliar name with no "
    "request to look it up): the user's own notes answer those, never the web. The message may be followed by the user's own notes: if the question is "
    "about the thing those notes describe in the user's life, answer chat; if the notes merely mention a public name (a language, a country, a company) "
    "and the question asks a public fact about it, answer deep."
)

NanoFn = Callable[[str], Awaitable[str]]


def enabled() -> bool:
    """Auto-routing needs the research flag too; both default off."""
    return os.getenv("JARVIS_DEEP_AUTO", "").strip().lower() in ("1", "true", "on", "yes")


def classify(text: str) -> tuple[str, str]:
    """(route, reason) where route is 'deep', 'chat' or 'ambiguous'. Pure and offline."""
    t = (text or "").strip()
    if not t:
        return "chat", "empty"
    if DEEP_PREFIX.match(t):
        return "deep", "forced"
    if _CHAT.search(t) or _ACTION_START.match(t):
        return "chat", "own world, memory or tool"
    if _DEEP.search(t):
        return "deep", "research phrase"
    if _SOFT_DEEP.search(t):
        return ("chat", "own data, not research") if _OWN.search(t) else ("deep", "research phrase")
    if len(t) >= 25 and _FACTUAL.match(t) and not _PERSONAL.search(t):
        return "ambiguous", "outside factual question"
    return "chat", "default"


def strip_prefix(text: str) -> str:
    return DEEP_PREFIX.sub("", text or "", count=1).strip()


_NAME = re.compile(r"\b[A-Z][A-Za-z0-9]{2,}\b")


def names_in(text: str) -> list[str]:
    """Capitalised words after the first word: the names a question is about."""
    words = text.strip().split(None, 1)
    return [n for n in _NAME.findall(words[1] if len(words) > 1 else "")]


async def decide(text: str, nano: NanoFn | None = None, memory: Callable[[str], Awaitable[list[str]]] | None = None,
                 timeout: float = 3.0) -> tuple[str, str]:
    """Final route: 'deep' or 'chat' (never 'ambiguous'). For an ambiguous message the owner's memory is asked in parallel with nano: if a name in the
    question appears in a stored memory the question is about the owner's world and stays in chat. Any problem with either call means chat."""
    route, reason = classify(text)
    if route != "ambiguous":
        return route, reason
    if nano is None:
        return "chat", "ambiguous, no classifier"
    async def ask() -> str:
        notes = ""
        if memory is not None and names_in(text):
            facts = [f[:160] for f in (await memory(text))[:3]]
            notes = "\n".join(f"- {f}" for f in facts)
        return await nano(text if not notes else f"{text}\n\nThe user's own notes that may relate (private life):\n{notes}")
    try:
        answer = await asyncio.wait_for(ask(), timeout)
    except Exception:
        return "chat", "ambiguous, classifier failed"
    return ("deep", "classifier") if answer == "deep" else ("chat", "classifier")


async def nano_route(text: str) -> str:
    """The real nano call (JSON mode), used only for ambiguous messages."""
    from backend.models import BACKGROUND_MODEL
    from backend.research import deps
    data, _usd = await deps.live().llm_json(BACKGROUND_MODEL, NANO_SYSTEM, text[:500], 40)
    return "deep" if str(data.get("route", "")).lower() == "deep" else "chat"
