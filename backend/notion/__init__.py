"""Notion through its hosted MCP server (https://mcp.notion.com/mcp), connected like LivePortfolio (OAuth 2.1, dynamic client registration,
PKCE). Off unless NOTION_MCP=1.

The model sees five small wrapper tools (backend/notion/notes.py), not Notion's own tool list: Notion's 6 allowlisted tools cost about
11.7k prompt tokens (spike, 2026-12-14), the wrappers a fraction of that, and a change Notion makes to its tools cannot silently change what
the model is offered. NOTION_RAW_TOOLS=1 (off) is an escape hatch that exposes the allowlisted Notion tools directly instead.
The MCP tools the wrappers call are pinned by a snapshot test against a recorded fixture (scripts/notion_mcp_fixture.py refreshes it).
"""
import os

PROVIDER = "notion"
LABEL = "Notion"
NOTES_DB = "JARVIS Notes"
NOTES_PARENT = "JARVIS"
# What the owner allows JARVIS to use (owner's addendum, 2026-12-14). Everything else on the server (move, duplicate, delete, databases,
# attachments, calendar, comments other than create) stays off. notion-ai-search is not offered on the owner's plan.
DEFAULT_ALLOWLIST = ("notion-search", "notion-ai-search", "notion-fetch", "notion-create-pages", "notion-update-page",
                     "notion-create-comment", "notion-get-self")
# The MCP tools the wrappers themselves call (a subset of what the server offers; pinned by the snapshot test).
WRAPPER_CALLS = ("notion-search", "notion-fetch", "notion-create-pages", "notion-update-page", "notion-query-data-sources", "notion-get-self")


def enabled() -> bool:
    return os.getenv("NOTION_MCP", "").strip() == "1"


def raw_enabled() -> bool:
    return enabled() and os.getenv("NOTION_RAW_TOOLS", "").strip() == "1"


def mcp_url() -> str:
    return os.getenv("NOTION_MCP_URL", "https://mcp.notion.com/mcp").strip()


def allowlist() -> tuple[str, ...]:
    raw = os.getenv("NOTION_MCP_TOOLS", "").strip()
    return tuple(n.strip() for n in raw.split(",") if n.strip()) if raw else DEFAULT_ALLOWLIST


class NotionError(Exception):
    """A short message that is safe to show the owner and to let the model repeat (never a token, never note text)."""


class NotConnected(NotionError):
    pass
