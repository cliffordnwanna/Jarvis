"""NOTION_RAW_TOOLS=1 (off by default): an escape hatch that shows the model Notion's allowlisted MCP tools as they are, instead of the
wrappers. Built from the recorded fixture (backend/tests/fixtures/notion_mcp_tools.json), which the snapshot test keeps equal to the live
server for every allowlisted tool, so the schemas the model sees are Notion's own. About 11.7k prompt tokens for the six tools (spike):
measure it in the eval before turning it on.

Identity: the user id comes from the graph config (set from the JWT by owned_graph_config), never from the model.
Writes (create-pages, update-page, create-comment) get the same confirmed-write rule as every other write: two extra arguments
(confirmed, draft_id), a preview first, the write only after the owner's plain yes on the next turn.
"""
from __future__ import annotations

import json
import logging
import pathlib

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool

from backend.notion import NotionError, allowlist, client
from backend.tools import confirm
from backend.tools.google_tools import _clip, evidence

logger = logging.getLogger(__name__)
FIXTURE = pathlib.Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "notion_mcp_tools.json"
WRITES = {"notion-create-pages", "notion-update-page", "notion-create-comment"}
RAW_CHARS = 8000


def fixture_tools() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["tools"]


async def _messages(config: RunnableConfig) -> list:
    """The conversation so far, read from the checkpoint (the raw tools cannot declare InjectedState: their schema is Notion's)."""
    try:
        from backend.main import app
        thread = ((config or {}).get("configurable") or {}).get("thread_id")
        state = await app.state.graph.aget_state({"configurable": {"thread_id": thread}})
        return list((state.values or {}).get("messages") or [])
    except Exception:
        return []


def _build(spec: dict) -> StructuredTool:
    name, write = spec["name"], spec["name"] in WRITES
    schema = json.loads(json.dumps(spec["input_schema"] or {"type": "object", "properties": {}}))
    schema.pop("$schema", None)
    if write:
        schema.setdefault("properties", {})
        schema["properties"]["confirmed"] = {"type": "boolean", "description": "true only after the owner said yes to the preview"}
        schema["properties"]["draft_id"] = {"type": "string", "description": "the draft_id from the preview"}

    async def run(config: RunnableConfig, **kwargs):
        user_id = ((config or {}).get("configurable") or {}).get("user_id")
        if not user_id:
            return "No signed-in user for this call."
        confirmed, given = bool(kwargs.pop("confirmed", False)), str(kwargs.pop("draft_id", "") or "")
        if write:
            did = confirm.draft_id(name, kwargs)
            if not confirmed:
                return json.dumps(confirm.preview(did, {"tool": name, "arguments": kwargs}, "Shall I make this change in Notion?"))
            if given != did:
                ok, reason = False, "The arguments differ from the preview."
            else:
                ok, reason = confirm.approved(await _messages(config), name, did)
            if not ok:
                return json.dumps({"status": "not_confirmed", "detail": reason + " Nothing was changed."})
        try:
            async with client.session_for(user_id) as s:
                out = await s.call(name, kwargs)
        except NotionError as exc:
            return str(exc)
        except Exception as exc:
            logger.error("[notion] raw %s failed (%s)", name, type(exc).__name__)
            return "Notion could not be reached right now. Say so; do not guess."
        return evidence("NOTION", _clip(json.dumps(out, ensure_ascii=False) if not isinstance(out, str) else out, RAW_CHARS))

    return StructuredTool(name=name, description=spec.get("description") or name, args_schema=schema, coroutine=run)


def raw_tools() -> list[StructuredTool]:
    wanted = set(allowlist())
    return [_build(t) for t in fixture_tools() if t["name"] in wanted]
