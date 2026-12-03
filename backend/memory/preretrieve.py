"""Deterministic retrieval step that runs BEFORE the model answers (eval Run 2).

Why: Run 1 made the model call both sources itself. Accuracy rose, but tool calls rose 1.1 -> 1.9 per question
(+7% tokens, +13% latency), and one answer (Q12) gave the DAD's birthday for "mum" because an unlabelled
memory line about dad ranked above the right one.

What it does, for each user turn:
  1. Mem0 semantic search (deduplicated) and, when the question names a person or a relationship term, the
     people/notes store, run in parallel.
  2. Every retrieved fact is labelled with who it is about (mum, dad, sister, ... or a known person's name).
  3. When the question asks about one relationship, facts about that relationship come first and facts about
     OTHER people are grouped under an explicit "do not use for this question" heading.
Nothing is written anywhere. Memory FILES are intentionally not pre-loaded (see builder.py: a pre-filter that
picked files by word overlap created false authority); the model still reads them with its tool.
Switch: JARVIS_PRERETRIEVE=0 restores the Run 1 behaviour (plain Mem0 block, model calls the tools).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re

logger = logging.getLogger(__name__)

# group -> words that mean it. Matching is whole-word and case-insensitive ("mum's" matches "mum").
RELATION_WORDS: dict[str, tuple[str, ...]] = {
    "mum": ("mum", "mom", "mother", "mummy", "mommy", "mama"),
    "dad": ("dad", "father", "daddy", "papa"),
    "sister": ("sister", "sis", "sisters"),
    "brother": ("brother", "bro", "brothers"),
    "wife": ("wife",),
    "husband": ("husband",),
    "girlfriend": ("girlfriend", "fiancee"),
    "boyfriend": ("boyfriend", "fiance"),
    "son": ("son",),
    "daughter": ("daughter",),
    "uncle": ("uncle",),
    "aunt": ("aunt", "auntie", "aunty"),
    "cousin": ("cousin", "cousins"),
    "grandmother": ("grandmother", "grandma", "granny", "nana"),
    "grandfather": ("grandfather", "grandpa", "granddad"),
    "boss": ("boss", "manager"),
    "colleague": ("colleague", "coworker"),
    "friend": ("friend", "friends"),
}
_WORD_TO_GROUP = {w: g for g, words in RELATION_WORDS.items() for w in words}
_WORD_RE = re.compile(r"[a-z]+")
_fallback = {"lookups": 0, "no_relation_word": 0}   # per process; the label word list is hardcoded debt (see docs)


def relations_in(text: str) -> list[str]:
    """Relationship groups mentioned in text, in order of first appearance, without duplicates."""
    seen: list[str] = []
    for word in _WORD_RE.findall((text or "").lower().replace("’", "'")):
        group = _WORD_TO_GROUP.get(word)
        if group and group not in seen:
            seen.append(group)
    return seen


def format_block(question: str, mem_rows: list[dict], note_rows: list[dict]) -> str:
    """Pure function: the text injected into the system prompt. Empty string when nothing was retrieved."""
    asked = relations_in(question)
    if not asked:
        # Counted so the hardcoded word list can be judged on data. Numbers only: the question text is never logged.
        _fallback["no_relation_word"] += 1
        logger.info("[preretrieve] label_fallback no_relation_word=%d of %d lookups",
                    _fallback["no_relation_word"], _fallback["lookups"] + 1)
    _fallback["lookups"] += 1
    about_asked: list[str] = []
    about_other: list[str] = []
    unlabelled: list[str] = []

    def place(text: str, kind: str):
        text = " ".join((text or "").split())
        if not text:
            return
        groups = relations_in(text)
        if not groups:
            unlabelled.append(f"- ({kind}) {text}")
        elif asked and any(g in asked for g in groups):
            about_asked.append(f"- [{'/'.join(groups)}] ({kind}) {text}")
        elif asked:
            about_other.append(f"- [{'/'.join(groups)}] ({kind}) {text}")
        else:
            about_asked.append(f"- [{'/'.join(groups)}] ({kind}) {text}")

    for row in mem_rows:
        place(row.get("memory", ""), "memory")
    for row in note_rows:
        if row.get("type") in ("error", "empty"):
            continue
        place(row.get("content", ""), row.get("type") or "note")

    if not (about_asked or about_other or unlabelled):
        return ""
    lines = ["## RETRIEVED FACTS (searched for you before this answer; both memory and the people/notes store)"]
    if asked:
        lines.append(f"The question is about: {', '.join(asked)}. Answer ONLY from facts about that person.")
        lines.append(f"FACTS ABOUT {' / '.join(a.upper() for a in asked)}:" if about_asked else
                     f"FACTS ABOUT {' / '.join(a.upper() for a in asked)}: (none found)")
    else:
        lines.append("FACTS (each tagged with who it is about):")
    lines += about_asked
    if about_other:
        lines.append("FACTS ABOUT OTHER PEOPLE (NOT who was asked about: never use these to answer):")
        lines += about_other
    if unlabelled:
        lines.append("FACTS WITH NO PERSON TAG (use only if they clearly fit the question):")
        lines += unlabelled
    return "\n".join(lines)


def enabled() -> bool:
    return os.getenv("JARVIS_PRERETRIEVE", "1").strip() != "0"


async def _mem0(question: str, user_id: str, top_k: int) -> list[dict]:
    from backend.memory.mem0_client import search_deduped
    from backend.utils import timing
    try:
        with timing.span("retr_mem0"):
            return (await asyncio.to_thread(search_deduped, question, user_id, top_k)).get("results", [])
    except Exception as exc:
        logger.error("preretrieve mem0 failed (%s)", type(exc).__name__)
        return []


async def _notes(question: str, user_id: str) -> list[dict]:
    from backend.tools.relationship_tools import hybrid_search_notes
    from backend.utils import timing
    try:
        with timing.span("retr_notes"):
            return await hybrid_search_notes(question, user_id)
    except Exception as exc:
        logger.error("preretrieve notes failed (%s)", type(exc).__name__)
        return []


async def _names_mentioned(question: str, user_id: str) -> bool:
    """True when the question contains a known person's first or full name (same rule hybrid_search_notes uses)."""
    from backend.db.postgres import get_supabase

    def _query() -> bool:
        rows = get_supabase().table("people").select("name").eq("user_id", user_id).execute().data or []
        q = question.lower()
        return any(r["name"].lower() in q or r["name"].lower().split()[0] in q for r in rows if r.get("name"))

    from backend.utils import timing
    try:
        with timing.span("retr_names"):
            return await asyncio.to_thread(_query)
    except Exception:
        return False


async def build_block(question: str, user_id: str, mem_top_k: int = 8) -> str:
    """Retrieve and format. Never raises: on any failure the model simply falls back to its tools."""
    try:
        wants_people = bool(relations_in(question)) or await _names_mentioned(question, user_id)
        tasks = [_mem0(question, user_id, mem_top_k)]
        if wants_people:
            tasks.append(_notes(question, user_id))
        from backend.portfolio import enabled as portfolio_on, retrieve as portfolio
        wants_portfolio = portfolio_on() and portfolio.is_career_question(question)
        if wants_portfolio:
            tasks.append(portfolio.search(user_id, question, k=4))        # never raises: [] when not synced
        results = await asyncio.gather(*tasks)
        block = format_block(question, results[0], results[1] if wants_people else [])
        if wants_portfolio and results[-1]:
            block = (block + "\n\n" if block else "") + portfolio.format_block(results[-1])
        return block
    except Exception as exc:
        logger.error("preretrieve failed (%s)", type(exc).__name__)
        return ""
