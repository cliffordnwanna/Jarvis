"""Calls Notion's hosted MCP tools (Streamable HTTP, bearer token) with the official MCP SDK. One session per wrapper call (a wrapper may make
several calls in it). 429 / rate-limit answers are retried twice with backoff (1 s, then 3 s); anything else becomes a short NotionError.
Never logs arguments, results or tokens: tool names and outcome classes only.
"""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager

from backend.notion import NotionError, mcp_url

logger = logging.getLogger(__name__)

try:                                                   # imported at module level for the Vercel bundle (see backend/portfolio/mcp_client.py)
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    _IMPORT_ERROR: ImportError | None = None
except ImportError as _exc:                            # pragma: no cover
    ClientSession = streamablehttp_client = None       # type: ignore[assignment]
    _IMPORT_ERROR = _exc

TIMEOUT_S = 30
BACKOFF_S = (1.0, 3.0)


def _rate_limited(text: str) -> bool:
    t = (text or "").lower()
    return "429" in t or "rate limit" in t or "rate_limited" in t or "too many requests" in t


def parse(result):
    """structuredContent when the server sends it, else the JSON in the text blocks, else the joined text."""
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict) and structured:
        return structured
    text = "\n".join(t for t in (getattr(b, "text", None) for b in (getattr(result, "content", None) or [])) if t)
    try:
        return json.loads(text)
    except ValueError:
        return text


class Session:
    def __init__(self, session):
        self._s = session

    async def call(self, name: str, arguments: dict):
        for attempt in range(len(BACKOFF_S) + 1):
            try:
                result = await self._s.call_tool(name, arguments)
            except Exception as exc:
                if _rate_limited(str(exc)):
                    if attempt < len(BACKOFF_S):
                        await asyncio.sleep(BACKOFF_S[attempt])
                        continue
                    break
                raise NotionError(f"Notion {name} failed ({type(exc).__name__})") from None
            if getattr(result, "isError", False):
                text = "\n".join(t for t in (getattr(b, "text", None) for b in (result.content or [])) if t)
                if _rate_limited(text):
                    if attempt < len(BACKOFF_S):
                        logger.warning("[notion] %s rate limited; retry %d", name, attempt + 1)
                        await asyncio.sleep(BACKOFF_S[attempt])
                        continue
                    break
                logger.info("[notion] %s returned an error", name)
                raise NotionError(f"Notion refused {name}: {text[:200]}" if text else f"Notion refused {name}")
            return parse(result)
        raise NotionError("Notion is rate limiting requests right now; try again in a minute")


@asynccontextmanager
async def open_session(access_token: str):
    if _IMPORT_ERROR is not None:
        logger.error("[notion] the MCP client package could not be imported: %s", _IMPORT_ERROR)
        raise NotionError("the Notion client is not available on this server")
    try:
        async with asyncio.timeout(TIMEOUT_S):
            async with streamablehttp_client(mcp_url(), headers={"Authorization": f"Bearer {access_token}"}) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield Session(session)
    except TimeoutError:
        raise NotionError("Notion did not answer in time") from None
    except NotionError:
        raise
    except Exception as exc:                           # transport / auth errors (often an ExceptionGroup): the class name only
        raise NotionError(f"Notion call failed ({type(exc).__name__})") from None


@asynccontextmanager
async def session_for(user_id: str):
    from backend.notion import oauth
    token = await oauth.access_token(user_id)
    async with open_session(token) as s:
        yield s


async def get_self(access_token: str) -> dict:
    async with open_session(access_token) as s:
        out = await s.call("notion-get-self", {})
    return out if isinstance(out, dict) else {}
