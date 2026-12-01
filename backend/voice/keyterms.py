"""Names for the speech recogniser to listen for (Deepgram Nova-3 keyterm prompting), DERIVED from the user's own data.

Nothing here is a hardcoded name or word list:
  * the user's display name,
  * every name in the people table (each word of it),
  * proper nouns mined from the stored memory text: a word counts when it is capitalised in the MIDDLE of a sentence and is never seen
    in lower case anywhere in the same text (so "Obiageli" qualifies, "The" and "Her" do not). Ranked by how often it occurs.
Deepgram limits keyterms to 500 tokens per request, so the list is trimmed to an estimated token budget as well as a term count.
Cached for TRANSCRIBE_KEYTERM_CACHE_SECONDS (default 600) per process.
"""
from __future__ import annotations

import logging
import os
import re
import time
from collections import Counter

logger = logging.getLogger(__name__)
_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")
_cache: dict[str, tuple[float, list[str]]] = {}


def _clean(word: str) -> str:
    word = word.replace("’", "'")
    if word.endswith("'s"):
        word = word[:-2]
    return word.strip("'-")


def mine_proper_nouns(texts: list[str]) -> list[str]:
    """Capitalised mid-sentence words never seen in lower case, most frequent first."""
    capitalised: Counter = Counter()
    lower_seen: set[str] = set()
    for text in texts:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
            words = [_clean(w) for w in _WORD.findall(sentence)]
            for i, w in enumerate(words):
                if len(w) < 3:
                    continue
                if w[0].islower():
                    lower_seen.add(w.lower())
                elif i > 0:                       # position 0 is capitalised by grammar, not because it is a name
                    capitalised[w] += 1
    return [w for w, _ in capitalised.most_common() if w.lower() not in lower_seen]


def _estimate_tokens(term: str) -> int:
    return max(2, len(term) // 2 + 1)            # deliberately pessimistic: unusual names split into many tokens


def trim_terms(terms: list[str], max_terms: int, max_tokens: int) -> list[str]:
    out, seen, used = [], set(), 0
    for term in terms:
        key = term.lower()
        if key in seen or len(term) < 3:
            continue
        cost = _estimate_tokens(term)
        if len(out) >= max_terms or used + cost > max_tokens:
            break
        seen.add(key)
        out.append(term)
        used += cost
    return out


def build_from_data(display_name: str, people_names: list[str], memory_texts: list[str],
                    max_terms: int = 60, max_tokens: int = 400) -> list[str]:
    """Pure: people and the user's own name first (most important), then mined proper nouns."""
    ordered: list[str] = []
    for name in [display_name, *people_names]:
        ordered += [_clean(w) for w in _WORD.findall(name or "")]
    ordered += mine_proper_nouns(memory_texts)
    return trim_terms(ordered, max_terms, max_tokens)


def _load(user_id: str) -> list[str]:
    from backend.db.postgres import get_supabase
    db = get_supabase()
    profile = db.table("users").select("display_name").eq("id", user_id).maybe_single().execute()
    display = ((profile.data if profile else None) or {}).get("display_name") or ""
    people = [p["name"] for p in (db.table("people").select("name").eq("user_id", user_id).execute().data or []) if p.get("name")]
    memories = (db.table("jarvis_memories").select("payload").eq("payload->>user_id", user_id).limit(400).execute().data or [])
    texts = [(m.get("payload") or {}).get("data", "") for m in memories]
    return build_from_data(
        display, people, texts,
        max_terms=int(os.getenv("TRANSCRIBE_MAX_KEYTERMS", "60")),
        max_tokens=int(os.getenv("TRANSCRIBE_MAX_KEYTERM_TOKENS", "400")),
    )


def keyterms_for(user_id: str) -> list[str]:
    """Cached, never raises: on any failure the clip is simply transcribed without keyterms."""
    ttl = float(os.getenv("TRANSCRIBE_KEYTERM_CACHE_SECONDS", "600"))
    hit = _cache.get(user_id)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    try:
        terms = _load(user_id)
    except Exception as exc:
        logger.error("keyterms unavailable (%s)", type(exc).__name__)
        return []
    _cache[user_id] = (time.time(), terms)
    return terms
