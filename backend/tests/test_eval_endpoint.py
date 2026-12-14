import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from backend.middleware import rate_limit
from backend.routers import eval_api
from backend.tests.support import main

SECRET = "e" * 32
USER = "00000000-0000-4000-8000-0000000000e1"


class EvalEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        rate_limit._request_counts.clear()
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)

    def _env(self, **values):
        return patch.dict(os.environ, values, clear=False)

    async def _ask(self, token=SECRET, question="who is my sister?"):
        headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
        return await self.client.post("/internal/eval/ask", json={"question": question}, headers=headers)

    async def test_disabled_unless_both_env_vars_set(self):
        with self._env(EVAL_SECRET="", EVAL_USER_ID=USER):
            self.assertEqual((await self._ask()).status_code, 401)
        with self._env(EVAL_SECRET=SECRET, EVAL_USER_ID=""):
            self.assertEqual((await self._ask()).status_code, 401)

    async def test_wrong_or_missing_secret_rejected_and_nothing_runs(self):
        run = AsyncMock()
        with self._env(EVAL_SECRET=SECRET, EVAL_USER_ID=USER), patch.object(eval_api, "_run_agent", run):
            self.assertEqual((await self._ask(token="nope")).status_code, 401)
            self.assertEqual((await self._ask(token=None)).status_code, 401)
            self.assertEqual((await self._ask(token="eyJ.user.jwt")).status_code, 401)
        run.assert_not_awaited()

    async def test_write_tools_are_never_offered(self):
        from backend.agent import ALL_TOOLS
        names = {t.name for t in ALL_TOOLS}
        # the calendar writes exist only when Google credentials are set, the Drive writes only with DRIVE_V2=1 too
        conditional = {"calendar_create_event", "calendar_update_event", "drive_create_doc", "drive_create_sheet", "drive_append_sheet",
                       "notes_add", "notes_append", "notion-create-pages", "notion-update-page", "notion-create-comment"}     # NOTION_MCP only
        self.assertTrue(eval_api.WRITE_TOOLS - conditional <= names, "WRITE_TOOLS names drifted from the real tool names")
        from backend.tools.drive_tools import DRIVE_WRITE_TOOLS
        self.assertTrue({t.name for t in DRIVE_WRITE_TOOLS} <= eval_api.WRITE_TOOLS, "a Drive write tool is missing from WRITE_TOOLS")
        offered = {t.name for t in eval_api.eval_tools()}
        self.assertFalse(offered & eval_api.WRITE_TOOLS)
        self.assertIn("search_my_memory", offered)  # read tools stay available

    async def test_production_shape_has_the_same_schemas_but_writes_are_stubs(self):
        import json
        from langchain_core.utils.function_calling import convert_to_openai_tool
        from backend.agent import ALL_TOOLS
        prod = eval_api.production_tools()
        self.assertEqual([t.name for t in prod], [t.name for t in ALL_TOOLS])             # all 24, same order
        for real, shaped in zip(ALL_TOOLS, prod):                                         # identical schema = identical input tokens
            self.assertEqual(json.dumps(convert_to_openai_tool(real), sort_keys=True), json.dumps(convert_to_openai_tool(shaped), sort_keys=True))
        for t in prod:
            if t.name in eval_api.WRITE_TOOLS:                                            # a write tool never reaches the real implementation
                self.assertIsNone(t.func)
                self.assertEqual(await t.coroutine(), eval_api.DRY_RUN_REPLY)             # (create_reminder validates only when given arguments)

    async def test_dry_run_reminder_runs_the_real_time_checks_and_confirms_like_production(self):
        from datetime import datetime, timezone
        from backend.tools import time_tools
        stub = next(t for t in eval_api.production_tools() if t.name == "create_reminder")
        now = datetime(2026, 12, 2, 17, 30, tzinfo=timezone.utc)
        with patch.object(time_tools, "user_timezone", AsyncMock(return_value="Africa/Lagos")), patch.object(time_tools, "utc_now", return_value=now):
            ok = await stub.coroutine(user_id="u", title="t", scheduled_at="2026-12-03T07:20:00+01:00", messages=None)
            bad = await stub.coroutine(user_id="u", title="t", scheduled_at="2026-12-02T09:00:00", messages=None)
        self.assertEqual(ok["status"], "reminder_created")
        self.assertIn("Africa/Lagos", ok["scheduled_local"])
        self.assertEqual(bad["status"], "error")

    async def test_happy_path_returns_answer_hits_and_tools_without_persisting(self):
        fake_ctx = SimpleNamespace(total_tokens=1234)
        with self._env(EVAL_SECRET=SECRET, EVAL_USER_ID=USER), \
             patch.object(main, "build_turn_system_prompt", AsyncMock(return_value=("PROMPT", fake_ctx))), \
             patch.object(eval_api, "_mem0_hits", AsyncMock(return_value=[{"id": "abc12345", "score": 0.5, "text": "hit"}])), \
             patch.object(eval_api, "_run_agent", AsyncMock(return_value={"answer": "Dalia", "tools": [], "usage": {"input": 1, "output": 1, "cached": 0}})) as run:
            r = await self._ask()
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["answer"], "Dalia")
        self.assertEqual(body["context_tokens"], 1234)
        self.assertEqual(body["mem0_hits"][0]["id"], "abc12345")
        self.assertEqual(run.await_args.args[2], USER)  # always the configured eval user, never request-supplied

    def test_snippets_mask_long_digit_runs(self):
        self.assertNotIn("09012345678", eval_api._mask("call 09012345678 now", 100))
        self.assertIn("<digits>", eval_api._mask("call 09012345678 now", 100))
