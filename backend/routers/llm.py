"""
LLM streaming proxy — preserves the /llm/chat/completions endpoint from v2 (Fix 5).
Injects system prompt from rag/system_prompt.md and optionally RAG context.
"""
from __future__ import annotations

import json
import os
import asyncio
import logging
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from backend.auth import get_current_user
from backend.models import BACKGROUND_MODEL, CHAT_MODEL, out_limit

from backend.rag import build_rag_context, similarity_search

router = APIRouter()
logger = logging.getLogger(__name__)


ALLOWED_MODELS = {CHAT_MODEL, BACKGROUND_MODEL}


class ProxyMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant", "system"]
    content: str = Field(min_length=1, max_length=16000)


class CompletionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = CHAT_MODEL   # must be one of the configured models (backend/models.py), so the allowlist cannot go stale
    messages: list[ProxyMessage] = Field(min_length=1, max_length=100)
    max_tokens: int = Field(default=1024, ge=1, le=4096)
    temperature: float = Field(default=0.7, ge=0, le=2)
    stream: bool = True
    n: Literal[1] = 1

    @model_validator(mode="after")
    def bounded_context(self):
        if self.model not in ALLOWED_MODELS:
            raise ValueError("Model not allowed")
        if sum(len(message.content) for message in self.messages) > 64000:
            raise ValueError("Conversation exceeds context limit")
        return self

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_BASE = "https://api.openai.com/v1"

_PROMPT_SENTINEL = "JARVIS v3 — system prompt"
_RAG_SENTINEL = "JARVIS v3 — retrieved memory"


def _load_system_prompt() -> str | None:
    env_prompt = os.getenv("JARVIS_SYSTEM_PROMPT")
    if env_prompt:
        return env_prompt.strip()

    repo_root = Path(__file__).resolve().parents[2]
    for candidate in ["rag/system_prompt.md", "rag/system_short.md"]:
        p = repo_root / candidate
        try:
            return p.read_text(encoding="utf-8").strip()
        except Exception:
            continue
    return None


def _inject_system_prompt(payload: dict) -> dict:
    prompt = _load_system_prompt()
    if not prompt:
        return payload

    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        return payload

    for m in messages[:3]:
        if isinstance(m, dict) and m.get("role") == "system":
            if _PROMPT_SENTINEL in str(m.get("content", "")):
                return payload

    payload["messages"] = [
        {"role": "system", "content": f"{_PROMPT_SENTINEL}\n\n{prompt}"},
        *messages,
    ]
    return payload


async def _inject_rag(payload: dict, user_id: str | None = None) -> dict:
    if os.getenv("RAG_ENABLED", "true").lower() not in ("1", "true", "yes"):
        return payload
    if not os.getenv("SUPABASE_URL") or not os.getenv("OPENAI_API_KEY"):
        return payload

    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        return payload

    for m in messages[:5]:
        if isinstance(m, dict) and _RAG_SENTINEL in str(m.get("content", "")):
            return payload

    last_user = None
    for m in reversed(messages):
        if isinstance(m, dict) and m.get("role") == "user":
            last_user = str(m.get("content", "")).strip()
            break
    if not last_user or not user_id:
        return payload

    top_k = int(os.getenv("RAG_TOP_K", "5"))
    min_sim = float(os.getenv("RAG_MIN_SIMILARITY", "0.0"))
    max_chars = int(os.getenv("RAG_MAX_CONTEXT_CHARS", "2000"))

    try:
        results = await similarity_search(user_id=user_id, query=last_user, top_k=top_k)
        results = [r for r in results if r.get("similarity", 0) >= min_sim]
        ctx = build_rag_context(results, max_chars=max_chars)
        if ctx:
            payload["messages"] = [
                {"role": "system", "content": f"{_RAG_SENTINEL}\n\n{ctx}"},
                *messages,
            ]
    except Exception as exc:
        logger.warning("Proxy retrieval unavailable (%s)", type(exc).__name__)

    return payload


@router.post("/chat/completions")
async def proxy_chat_completions(body: CompletionInput, user_id: str = Depends(get_current_user)):
    payload = _inject_system_prompt(body.model_dump())
    payload.update(out_limit(payload["model"], payload.pop("max_tokens")))   # GPT-5 models reject max_tokens
    deadline = asyncio.get_running_loop().time() + 90
    try:
        async with asyncio.timeout_at(deadline):
            payload = await _inject_rag(payload, user_id=user_id)
    except TimeoutError:
        raise HTTPException(504, "AI request timed out") from None
    if sum(len(message["content"]) for message in payload["messages"]) > 80000:
        raise HTTPException(422, "Combined context exceeds limit")
    client = httpx.AsyncClient(timeout=90.0)
    try:
        request = client.build_request("POST", f"{OPENAI_BASE}/chat/completions", headers={
            "Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json",
        }, json=payload)
        async with asyncio.timeout_at(deadline):
            response = await client.send(request, stream=True)
        if response.status_code >= 400:
            await response.aclose()
            raise HTTPException(502, "AI provider rejected the request")
        if not body.stream:
            try:
                async with asyncio.timeout_at(deadline):
                    await response.aread()
                return JSONResponse(response.json())
            finally:
                await response.aclose()
                await client.aclose()
    except (httpx.HTTPError, ValueError, TimeoutError):
        await client.aclose()
        raise HTTPException(502, "AI provider unavailable") from None
    except BaseException:
        await client.aclose()
        raise

    async def stream():
        try:
            async with asyncio.timeout_at(deadline):
                async for chunk in response.aiter_bytes():
                    yield chunk
        except (httpx.HTTPError, TimeoutError) as exc:
            logger.warning("Proxy stream failed (%s)", type(exc).__name__)
            yield 'data: {"error":{"message":"AI response interrupted"}}\n\n'
        finally:
            await response.aclose()
            await client.aclose()

    return StreamingResponse(stream(), media_type="text/event-stream")


@router.get("/models")
async def proxy_models(user_id: str = Depends(get_current_user)):
    return {
        "object": "list",
        "data": [{"id": name, "object": "model"} for name in sorted(ALLOWED_MODELS)],
    }
