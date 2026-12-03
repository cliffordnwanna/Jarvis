"""Calls tools on the LivePortfolio MCP server (Streamable HTTP, bearer token) with the official Python MCP SDK.

Read path only: `call_tool` is used with portfolio_get. Write tools are deliberately not wrapped here.
"""
import asyncio
import json
import logging

from backend.portfolio import mcp_url

logger = logging.getLogger(__name__)

# Imported at the top of the module, not inside call_tool: on Vercel the API bundle is over the standard size and the build "optimizes
# dependencies", and a package that is only imported inside a function (as mcp was) failed with ImportError at the first sync on production
# (2026-12-03) while every offline test passed. A guarded import keeps the app booting if the package is ever missing; the sync then fails with a
# clear log line instead.
try:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    _IMPORT_ERROR: ImportError | None = None
except ImportError as _exc:                            # pragma: no cover - exercised by a test that patches the flag
    ClientSession = streamablehttp_client = None       # type: ignore[assignment]
    _IMPORT_ERROR = _exc

TIMEOUT_S = 20


class PortfolioError(Exception):
    """A short, safe message (never a token, never portfolio text)."""


async def call_tool(access_token: str, name: str, arguments: dict | None = None) -> dict:
    if _IMPORT_ERROR is not None:
        logger.error("[portfolio] the MCP client package could not be imported: %s", _IMPORT_ERROR)      # module names only: safe, and the detail we were missing
        raise PortfolioError("LivePortfolio client is not available on this server")
    try:
        async with asyncio.timeout(TIMEOUT_S):
            async with streamablehttp_client(mcp_url(), headers={"Authorization": f"Bearer {access_token}"}) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(name, arguments or {})
    except TimeoutError:
        raise PortfolioError("LivePortfolio did not answer in time") from None
    except PortfolioError:
        raise
    except Exception as exc:                       # transport / auth errors: the class name only, never the message (it can echo headers)
        raise PortfolioError(f"LivePortfolio call failed ({type(exc).__name__})") from None
    return parse_result(result)


def parse_result(result) -> dict:
    """structuredContent if the server sends it, else the JSON in the first text block."""
    if getattr(result, "isError", False):
        raise PortfolioError("LivePortfolio refused the call")
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict) and structured:
        return structured
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                data = json.loads(text)
            except ValueError:
                raise PortfolioError("LivePortfolio returned text that is not JSON") from None
            if isinstance(data, dict):
                return data
    raise PortfolioError("LivePortfolio returned no content")
