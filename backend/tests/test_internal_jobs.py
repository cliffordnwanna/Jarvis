import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.middleware import rate_limit
from backend.routers import internal
from backend.tests.support import main

SECRET = "x" * 32


class InternalJobTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        rate_limit._request_counts.clear()
        self.job = AsyncMock()
        self.enterContext(patch.dict(internal.JOBS, {"check_due_events": self.job}))
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)

    def _env(self, **values):
        return patch.dict(os.environ, values, clear=False)

    async def test_disabled_when_secret_unset_or_weak(self):
        for value in ("", "short"):
            with self._env(CRON_SECRET=value):
                r = await self.client.post("/internal/jobs/check_due_events", headers={"Authorization": f"Bearer {value}"})
                self.assertEqual(r.status_code, 401)
        self.job.assert_not_awaited()

    async def test_wrong_or_missing_secret_rejected(self):
        with self._env(CRON_SECRET=SECRET):
            self.assertEqual((await self.client.post("/internal/jobs/check_due_events")).status_code, 401)
            r = await self.client.post("/internal/jobs/check_due_events", headers={"Authorization": "Bearer nope"})
            self.assertEqual(r.status_code, 401)
        self.job.assert_not_awaited()

    async def test_user_jwt_style_token_is_not_accepted(self):
        with self._env(CRON_SECRET=SECRET):
            r = await self.client.post("/internal/jobs/check_due_events", headers={"Authorization": "Bearer eyJ.fake.jwt"})
        self.assertEqual(r.status_code, 401)

    async def test_valid_secret_runs_only_allowlisted_job(self):
        with self._env(CRON_SECRET=SECRET):
            ok = await self.client.post("/internal/jobs/check_due_events", headers={"Authorization": f"Bearer {SECRET}"})
            unknown = await self.client.post("/internal/jobs/drop_everything", headers={"Authorization": f"Bearer {SECRET}"})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json(), {"job": "check_due_events", "status": "ok"})
        self.job.assert_awaited_once()
        self.assertEqual(unknown.status_code, 404)

    async def test_job_failure_is_500_without_detail(self):
        self.job.side_effect = RuntimeError("secret internals")
        with self._env(CRON_SECRET=SECRET):
            r = await self.client.post("/internal/jobs/check_due_events", headers={"Authorization": f"Bearer {SECRET}"})
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("secret internals", r.text)

    async def test_allowlist_matches_scheduler_jobs(self):
        self.assertEqual(
            set(internal.JOBS),
            {"check_due_events", "check_birthdays", "recompute_strength_signals", "morning_weather_briefing", "portfolio_sync", "deliver",
             "telegram"})
