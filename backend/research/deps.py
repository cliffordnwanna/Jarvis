"""The four outside calls the research graph makes, behind one object so tests (and the eval) can swap them.

  llm_json(model, system, user, max_out) -> (dict, usd)      one JSON-mode chat completion, priced from its real usage
  search(query)                          -> list[dict]        [{title, url, snippet}] from Tavily (basic, 5 results); a snippet is a lead, not evidence
  fetch(url)                             -> fetch.Page        safe page fetch (see fetch.py)
  memory(goal, user_id)                  -> list[str]         the owner's stored facts most related to the goal (read-only)
"""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from backend.models import out_limit
from backend.research import config, fetch


async def _no_versions(goal: str):
    return None


@dataclass
class Deps:
    llm_json: Callable[..., Awaitable[tuple[dict, float]]]
    search: Callable[[str], Awaitable[list[dict]]]
    fetch: Callable[[str], Awaitable[fetch.Page]]
    memory: Callable[[str, str], Awaitable[list[str]]]
    # versions(goal) -> (answer text, versions.Lookup) | None: a latest-version question answered from PyPI / npm / GitHub, before any search
    versions: Callable[[str], Awaitable[Any]] = _no_versions


_client: Any = None


async def _llm_json(model: str, system: str, user: str, max_out: int = 900) -> tuple[dict, float]:
    global _client
    if _client is None:
        from openai import AsyncOpenAI
        _client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    response = await _client.chat.completions.create(
        model=model, response_format={"type": "json_object"}, **out_limit(model, max_out),
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
    )
    try:
        data = json.loads(response.choices[0].message.content or "{}")
    except json.JSONDecodeError:
        data = {}
    return (data if isinstance(data, dict) else {}), config.price_of(model, response.usage)


async def _search(query: str) -> list[dict]:
    key = os.getenv("TAVILY_API_KEY")
    if not key:
        raise RuntimeError("web search is not configured")
    from tavily import TavilyClient

    def _go():
        return TavilyClient(api_key=key).search(query=query, search_depth="basic", max_results=5, include_answer=False)

    result = await asyncio.to_thread(_go)
    return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": (r.get("content") or "")[:300]}
            for r in result.get("results", []) if r.get("url")]


async def _memory(goal: str, user_id: str) -> list[str]:
    from backend.memory.mem0_client import search_deduped

    def _go():
        return search_deduped(goal, user_id, 5).get("results", [])

    try:
        rows = await asyncio.to_thread(_go)
    except Exception:
        return []
    return [r.get("memory", "") for r in rows if r.get("memory")]


def live() -> Deps:
    from backend.research.versions import latest_answer
    return Deps(llm_json=_llm_json, search=_search, fetch=fetch.fetch_page, memory=_memory, versions=latest_answer)
