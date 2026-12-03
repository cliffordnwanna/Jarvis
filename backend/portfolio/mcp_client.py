"""Calls tools on the LivePortfolio MCP server (Streamable HTTP, bearer token) with the official Python MCP SDK.

Read path only: `call_tool` is used with portfolio_get. Write tools are deliberately not wrapped here.
"""
import json

from backend.portfolio import mcp_url

TIMEOUT_S = 20


class PortfolioError(Exception):
    """A short, safe message (never a token, never portfolio text)."""


async def call_tool(access_token: str, name: str, arguments: dict | None = None) -> dict:
    import asyncio
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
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
