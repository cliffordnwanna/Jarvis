"""When the server's key changes, stored connection tokens can no longer be read. That is "Reconnect needed in Settings", never "isn't connected"
(live finding: a wrong key made every Google tool say "not connected" although all three were stored). Also time_math's units: the model passes the
number and unit the user said, code converts."""
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.auth import get_current_user
from backend.connections import crypto, google, store
from backend.middleware import rate_limit
from backend.tests.support import A, Database, install_database, main

OLD = {"PORTFOLIO_TOKEN_KEY": "o" * 40, "GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "csecret"}
NEW = {"PORTFOLIO_TOKEN_KEY": "n" * 40, "GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "csecret"}


class GoogleTokenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()
        google._access.clear()

    def stored_under_old_key(self):
        with patch.dict("os.environ", OLD):
            store.save(A, "google_drive", self.db, refresh_token_enc=crypto.encrypt("google_drive", "RT"), status="connected")

    async def test_an_unreadable_token_says_reconnect_needed(self):
        self.stored_under_old_key()
        with patch.dict("os.environ", NEW):
            with self.assertRaises(google.NotConnected) as ctx:
                await google.access_token(A, "google_drive", db=self.db)
        self.assertIn("Reconnect needed in Settings", str(ctx.exception))
        self.assertNotIn("is not connected", str(ctx.exception))

    async def test_a_never_connected_service_still_says_not_connected(self):
        with patch.dict("os.environ", NEW):
            with self.assertRaises(google.NotConnected) as ctx:
                await google.access_token(A, "google_drive", db=self.db)
        self.assertIn("is not connected", str(ctx.exception))

    async def test_the_tool_reply_carries_the_message(self):
        from backend.tools import google_tools
        self.stored_under_old_key()
        with patch.dict("os.environ", NEW), patch.object(google_tools.google, "call", AsyncMock(side_effect=google.NotConnected("Drive: Reconnect needed in Settings (x)"))):
            out = await google_tools.drive_search.ainvoke({"user_id": A, "query": "cv"})
        self.assertIn("Reconnect needed in Settings", out)

    async def test_settings_status_shows_reconnect_for_unreadable_and_connected_for_readable(self):
        db = Database()
        install_database(self, db)
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        with patch.dict("os.environ", OLD):
            store.save(A, "google_drive", db, refresh_token_enc=crypto.encrypt("google_drive", "RT"), status="connected")
            store.save(A, "google_gmail", db, refresh_token_enc=crypto.encrypt("google_gmail", "RT"), status="connected")
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(client.aclose)
        with patch.dict("os.environ", OLD):
            states = {s["provider"]: s["status"] for s in (await client.get("/connections")).json()["services"]}
            self.assertEqual((states["google_drive"], states["google_gmail"], states["google_calendar"]), ("connected", "connected", "not_connected"))
        with patch.dict("os.environ", NEW):
            r = await client.get("/connections")
            states = {s["provider"]: s["status"] for s in r.json()["services"]}
            self.assertEqual((states["google_drive"], states["google_gmail"], states["google_calendar"]), ("needs_reconnect", "needs_reconnect", "not_connected"))
            self.assertNotIn("refresh", json.dumps(r.json()))


class PortfolioTokenTests(unittest.IsolatedAsyncioTestCase):
    async def test_an_unreadable_portfolio_token_says_reconnect_needed(self):
        from backend.portfolio import crypto as pcrypto, oauth
        with patch.dict("os.environ", {"PORTFOLIO_TOKEN_KEY": "o" * 40}):
            enc = pcrypto.encrypt("RT")
        oauth._access.clear()
        with patch.dict("os.environ", {"PORTFOLIO_TOKEN_KEY": "n" * 40}), patch.object(oauth.store, "get_oauth", return_value={"refresh_token_enc": enc}):
            with self.assertRaises(oauth.NotConnected) as ctx:
                await oauth.access_token(A)
        self.assertIn("Reconnect needed in Settings", str(ctx.exception))

    async def test_never_connected_is_unchanged(self):
        from backend.portfolio import oauth
        oauth._access.clear()
        with patch.dict("os.environ", {"PORTFOLIO_TOKEN_KEY": "n" * 40}), patch.object(oauth.store, "get_oauth", return_value={}):
            with self.assertRaises(oauth.NotConnected) as ctx:
                await oauth.access_token(A)
        self.assertEqual(str(ctx.exception), "LivePortfolio is not connected")

    async def test_the_status_route_reports_needs_reconnect(self):
        from backend.portfolio import crypto as pcrypto
        from backend.routers import portfolio as route
        with patch.dict("os.environ", {"PORTFOLIO_TOKEN_KEY": "o" * 40}):
            enc = pcrypto.encrypt("RT")
        with patch.dict("os.environ", {"JARVIS_PORTFOLIO": "1", "PORTFOLIO_TOKEN_KEY": "n" * 40}), \
                patch.object(route.store, "get_state", return_value={}), patch.object(route.store, "get_oauth", return_value={"refresh_token_enc": enc}), \
                patch.object(route.store, "load_chunks", return_value=[]), patch.object(route.store, "latest_snapshot", return_value=None):
            out = await route.status(user_id=A)
        self.assertEqual((out["connected"], out["needs_reconnect"]), (False, True))
        with patch.dict("os.environ", {"JARVIS_PORTFOLIO": "1", "PORTFOLIO_TOKEN_KEY": "o" * 40}), \
                patch.object(route.store, "get_state", return_value={}), patch.object(route.store, "get_oauth", return_value={"refresh_token_enc": enc}), \
                patch.object(route.store, "load_chunks", return_value=[]), patch.object(route.store, "latest_snapshot", return_value=None):
            out = await route.status(user_id=A)
        self.assertEqual((out["connected"], out["needs_reconnect"]), (True, False))


class TimeMathUnitsTests(unittest.IsolatedAsyncioTestCase):
    def test_units_are_converted_by_code(self):
        from backend.tools.time_tools import offsets_to_minutes
        self.assertEqual(offsets_to_minutes(offset_hours=[3])[0], [180.0])                     # "in 3 hours"
        self.assertEqual(offsets_to_minutes(offset_days=[2])[0], [2880.0])                     # "in 2 days"
        self.assertEqual(offsets_to_minutes(offset_minutes=[-52, -10])[0], [-52.0, -10.0])     # drive and buffer, summed later by time_math_result
        self.assertEqual(offsets_to_minutes(offset_hours=[1.5], offset_minutes=[10])[0], [10.0, 90.0])   # "an hour and a half, plus ten minutes"
        self.assertEqual(offsets_to_minutes()[0], [])

    def test_what_was_added_is_reported_in_the_users_units(self):
        from backend.tools.time_tools import offsets_to_minutes
        self.assertEqual(offsets_to_minutes(offset_hours=[3])[1], ["plus 3 hours"])
        self.assertEqual(offsets_to_minutes(offset_minutes=[-52, -1])[1], ["minus 52 minutes", "minus 1 minute"])
        self.assertEqual(offsets_to_minutes(offset_days=[1])[1], ["plus 1 day"])

    async def test_the_tool_end_to_end(self):
        from datetime import datetime, timezone
        from backend.tools import time_tools as tt
        now = datetime(2026, 12, 2, 17, 30, tzinfo=timezone.utc)             # 18:30 in Lagos
        with patch.object(tt, "user_timezone", AsyncMock(return_value="Africa/Lagos")), patch.object(tt, "utc_now", return_value=now):
            r3h = await tt.time_math.ainvoke({"user_id": A, "time_of_day": "now", "offset_hours": [3]})
            r90 = await tt.time_math.ainvoke({"user_id": A, "time_of_day": "now", "offset_minutes": [90]})
            r2d = await tt.time_math.ainvoke({"user_id": A, "time_of_day": "09:00", "offset_days": [2]})
            leave = await tt.time_math.ainvoke({"user_id": A, "day": "tomorrow", "time_of_day": "08:30", "offset_minutes": [-52, -10]})
            mixed = await tt.time_math.ainvoke({"user_id": A, "time_of_day": "now", "offset_hours": [1.5], "offset_minutes": [30]})
        self.assertEqual(r3h["result_local_iso"], "2026-12-02T21:30:00+01:00")
        self.assertEqual(r3h["adjustments"], ["plus 3 hours"])
        self.assertEqual(r90["result_local_iso"], "2026-12-02T20:00:00+01:00")
        self.assertEqual(r2d["result_local_iso"], "2026-12-04T09:00:00+01:00")
        self.assertEqual(leave["result_local_iso"], "2026-12-03T07:28:00+01:00")           # the original failing case is unchanged
        self.assertEqual(mixed["result_local_iso"], "2026-12-02T20:30:00+01:00")

    def test_the_model_can_no_longer_pass_minutes_for_other_units(self):
        from backend.tools.time_tools import time_math
        props = set(time_math.args_schema.model_json_schema()["properties"])
        self.assertTrue({"offset_minutes", "offset_hours", "offset_days"} <= props)
        self.assertNotIn("offsets_minutes", props)

    def test_voice_gets_the_same_flat_schema(self):
        import backend.voice.tool_adapter as ta
        from backend.tools.time_tools import time_math
        captured, real = {}, ta.function_tool
        ta.function_tool = lambda h, raw_schema=None: captured.setdefault("s", raw_schema) or real(h, raw_schema=raw_schema)
        try:
            ta._build_voice_tool(time_math, "u")
        finally:
            ta.function_tool = real
        props = captured["s"]["parameters"]["properties"]
        self.assertTrue({"offset_minutes", "offset_hours", "offset_days"} <= set(props))
        self.assertNotIn("$ref", json.dumps(captured["s"]))


if __name__ == "__main__":
    unittest.main()
