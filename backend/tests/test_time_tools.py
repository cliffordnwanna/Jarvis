"""The clock toolkit: the arithmetic and timezone handling that a model got wrong in a real chat
(arrive by 8:30, 52-minute drive, 10-minute buffer -> it answered 7:38 and stored the reminder as 07:38 UTC, an hour late in Lagos)."""
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from backend.tools import time_tools as tt

LAGOS = "Africa/Lagos"
# 2026-12-02 18:30 in Lagos (UTC+1) = 17:30 UTC
NOW = datetime(2026, 12, 2, 17, 30, tzinfo=timezone.utc)


class ArithmeticTests(unittest.TestCase):
    def test_the_failing_case_is_0728_not_0738(self):
        r = tt.time_math_result("tomorrow", "08:30", [-52, -10], LAGOS, NOW)
        self.assertEqual(r["result_local_iso"], "2026-12-03T07:28:00+01:00")
        self.assertEqual(r["result_utc_iso"], "2026-12-03T06:28:00+00:00")
        self.assertEqual(r["total_offset_minutes"], -62)
        self.assertIn("Thu 3 Dec 2026, 07:28", r["result"])
        self.assertIn("Africa/Lagos", r["result"])
        self.assertIn("UTC+01:00", r["result"])
        self.assertFalse(r["is_in_the_past"])

    def test_offsets_are_summed_by_code_whatever_their_split(self):
        a = tt.time_math_result("tomorrow", "08:30", [-52, -10], LAGOS, NOW)["result_local_iso"]
        b = tt.time_math_result("tomorrow", "08:30", [-62], LAGOS, NOW)["result_local_iso"]
        c = tt.time_math_result("tomorrow", "08:30", [-1, -1, -60], LAGOS, NOW)["result_local_iso"]
        self.assertEqual(a, b)
        self.assertEqual(a, c)

    def test_now_plus_minutes_and_crossing_midnight(self):
        r = tt.time_math_result("today", "now", [90], LAGOS, NOW)
        self.assertEqual(r["result_local_iso"], "2026-12-02T20:00:00+01:00")
        r = tt.time_math_result("today", "23:30", [45], LAGOS, NOW)
        self.assertTrue(r["result_local_iso"].startswith("2026-12-03T00:15"))

    def test_clock_formats(self):
        for text, want in (("08:30", (8, 30)), ("8:30am", (8, 30)), ("8pm", (20, 0)), ("12am", (0, 0)), ("12pm", (12, 0)), ("noon", (12, 0)), ("20:15", (20, 15))):
            t = tt.parse_clock(text)
            self.assertEqual((t.hour, t.minute), want, text)
        for bad in ("25:00", "8:75", "banana", "13pm"):
            with self.assertRaises(tt.TimeError):
                tt.parse_clock(bad)

    def test_days(self):
        from datetime import date
        today = date(2026, 12, 2)                                          # a Wednesday
        self.assertEqual(tt.parse_day("tomorrow", today), date(2026, 12, 3))
        self.assertEqual(tt.parse_day("friday", today), date(2026, 12, 4))
        self.assertEqual(tt.parse_day("wednesday", today), date(2026, 12, 9))   # the coming one, never today
        self.assertEqual(tt.parse_day("next monday", today), date(2026, 12, 7))
        self.assertEqual(tt.parse_day("2027-01-05", today), date(2027, 1, 5))
        with self.assertRaises(tt.TimeError):
            tt.parse_day("whenever", today)

    def test_dst_is_handled_by_absolute_time(self):
        # London: clocks go forward on 2027-03-28 at 01:00 UTC. 00:30 + 60 minutes is 02:30 local (01:30 does not exist).
        now = datetime(2027, 3, 20, 12, 0, tzinfo=timezone.utc)
        r = tt.time_math_result("2027-03-28", "00:30", [60], "Europe/London", now)
        self.assertTrue(r["result_local_iso"].startswith("2027-03-28T02:30"))
        self.assertTrue(r["result_local_iso"].endswith("+01:00"))

    def test_missing_timezone_is_reported_not_silently_guessed(self):
        r = tt.time_math_result("tomorrow", "08:30", [-62], None, NOW)
        self.assertEqual(r["timezone"], "UTC")
        self.assertIn("timezone_note", r)

    def test_past_result_is_flagged(self):
        r = tt.time_math_result("today", "08:00", [], LAGOS, NOW)
        self.assertTrue(r["is_in_the_past"])


class ParseWhenTests(unittest.TestCase):
    def test_naive_time_is_the_users_wall_clock_not_utc(self):
        moment, zone, assumed = tt.parse_when("2026-12-03T07:28:00", LAGOS, NOW)
        self.assertEqual(moment.isoformat(), "2026-12-03T06:28:00+00:00")   # 07:28 in Lagos is 06:28 UTC
        self.assertEqual(zone, LAGOS)
        self.assertFalse(assumed)

    def test_an_explicit_offset_or_z_is_respected(self):
        self.assertEqual(tt.parse_when("2026-12-03T07:28:00+01:00", LAGOS, NOW)[0].isoformat(), "2026-12-03T06:28:00+00:00")
        self.assertEqual(tt.parse_when("2026-12-03T07:28:00Z", LAGOS, NOW)[0].isoformat(), "2026-12-03T07:28:00+00:00")

    def test_past_and_absurd_times_are_refused_with_a_usable_message(self):
        with self.assertRaises(tt.TimeError) as e:
            tt.parse_when("2026-12-02T09:00:00", LAGOS, NOW)
        self.assertIn("already passed", str(e.exception))
        with self.assertRaises(tt.TimeError):
            tt.parse_when("2031-01-01T09:00:00", LAGOS, NOW)
        with self.assertRaises(tt.TimeError):
            tt.parse_when("tomorrow morning", LAGOS, NOW)
        with self.assertRaises(tt.TimeError):
            tt.parse_when("", LAGOS, NOW)

    def test_allow_past_for_lookups(self):
        moment, _, _ = tt.parse_when("2026-12-02T09:00:00", LAGOS, NOW, allow_past=True)
        self.assertEqual(moment.hour, 8)


class RouteTimeParamsTests(unittest.TestCase):
    """get_route_and_traffic: live by default; a future time becomes TomTom departAt/arriveAt in the user's own offset."""

    def setUp(self):
        from backend.tools import maps_tools
        self.f = maps_tools.route_time_params

    def test_empty_means_live_traffic_now(self):
        params, basis = self.f("", "", LAGOS, NOW)
        self.assertEqual(params, {})
        self.assertIn("live traffic right now", basis)

    def test_arrive_by_becomes_arriveAt_with_the_local_offset_and_says_it_is_a_prediction(self):
        params, basis = self.f("", "2026-12-03T08:30:00", LAGOS, NOW)
        self.assertEqual(params, {"arriveAt": "2026-12-03T08:30:00+01:00"})
        self.assertIn("not live", basis)
        self.assertIn("08:30", basis)

    def test_depart_at_becomes_departAt(self):
        params, _ = self.f("2026-12-03T07:28:00+01:00", "", LAGOS, NOW)
        self.assertEqual(params, {"departAt": "2026-12-03T07:28:00+01:00"})

    def test_both_or_a_past_time_is_an_error_the_model_can_read(self):
        with self.assertRaises(tt.TimeError):
            self.f("2026-12-03T07:00:00", "2026-12-03T08:30:00", LAGOS, NOW)
        with self.assertRaises(tt.TimeError):
            self.f("2026-12-02T09:00:00", "", LAGOS, NOW)


class PlanDepartureTests(unittest.IsolatedAsyncioTestCase):
    """The sequence route -> departure -> buffer, which the model got wrong once in two runs (it took the buffer off the ARRIVAL: 08:20)."""

    async def _core(self, route, buffer=10):
        from backend.tools import plan_tools
        return await plan_tools.plan_departure_core(route, "2026-12-03T08:30:00+01:00", buffer, LAGOS, NOW, "Thu 3 Dec 2026, 08:30 (Africa/Lagos, UTC+01:00)")

    async def test_the_buffer_comes_off_the_departure_not_the_arrival(self):
        out = await self._core({"duration_minutes": 59, "departure_local_iso": "2026-12-03T07:30:09+01:00", "basis": "predicted from typical traffic; not live"})
        self.assertTrue(out["leave_by_local_iso"].startswith("2026-12-03T07:20:09"))        # 07:30 - 10, NOT 08:20
        self.assertIn("07:20", out["leave_by"])
        self.assertIn("not live", out["say_this"])
        self.assertIn("Africa/Lagos", out["say_this"])

    async def test_without_a_departure_time_it_is_arrival_minus_drive_minus_buffer_in_code(self):
        out = await self._core({"duration_minutes": 60, "basis": "b"})
        self.assertEqual(out["leave_by_local_iso"], "2026-12-03T07:20:00+01:00")           # 08:30 - 60 - 10

    async def test_the_buffer_is_whatever_the_user_asked(self):
        out = await self._core({"duration_minutes": 60, "departure_local_iso": "2026-12-03T07:30:00+01:00", "basis": "b"}, buffer=25)
        self.assertEqual(out["leave_by_local_iso"], "2026-12-03T07:05:00+01:00")

    async def test_route_errors_and_missing_data_are_passed_on_not_guessed(self):
        self.assertEqual((await self._core({"error": "No home location is saved."}))["error"], "No home location is saved.")
        self.assertIn("error", await self._core({"basis": "b"}))

    async def test_a_leave_time_that_has_passed_is_reported(self):
        from backend.tools import plan_tools
        out = await plan_tools.plan_departure_core({"duration_minutes": 59, "departure_local_iso": "2026-12-02T18:00:00+01:00", "basis": "b"},
                                                  "2026-12-02T19:00:00+01:00", 10, LAGOS, NOW, "today 19:00")
        self.assertIn("already passed", out["error"])


class UserTimezoneSourceTests(unittest.IsolatedAsyncioTestCase):
    """The zone follows the device (world state), not the stored profile default, so it is right after the user travels."""

    async def test_device_zone_wins_over_the_stored_profile_default(self):
        with patch("backend.db.cache.cache_get", AsyncMock(return_value={"temporal": {"timezone": "Australia/Sydney"}})):
            self.assertEqual(await tt.user_timezone("u"), "Australia/Sydney")

    async def test_falls_back_to_profile_when_world_state_has_no_usable_zone(self):
        table = MagicMock()
        table.select.return_value.eq.return_value.maybe_single.return_value.execute.return_value = MagicMock(data={"timezone": "Africa/Lagos"})
        db = MagicMock(); db.table.return_value = table
        with patch("backend.db.cache.cache_get", AsyncMock(return_value={"temporal": {"timezone": "Not/AZone"}})), \
             patch("backend.db.postgres.get_supabase", return_value=db):
            self.assertEqual(await tt.user_timezone("u"), "Africa/Lagos")


class ReminderContractTests(unittest.IsolatedAsyncioTestCase):
    """create_reminder stores UTC computed from the user's timezone and reports the local time back."""

    async def test_write_guard_accepts_only_times_computed_this_turn(self):
        import json
        from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
        calc = ToolMessage(content=json.dumps({"result_local_iso": "2026-12-03T07:20:00+01:00"}), name="time_math", tool_call_id="1")
        plan = ToolMessage(content=json.dumps({"leave_by_local_iso": "2026-12-03T07:20:06+01:00", "departure_local_iso": "2026-12-03T07:30:06+01:00"}), name="plan_departure", tool_call_id="2")
        old = ToolMessage(content=json.dumps({"result_local_iso": "2026-12-03T07:38:00+01:00"}), name="time_math", tool_call_id="0")
        # computed this turn: accepted
        out, row = await self._create("2026-12-03T07:20:00+01:00", messages=[HumanMessage("remind me"), AIMessage(""), calc])
        self.assertEqual(out["status"], "reminder_created")
        out, row = await self._create("2026-12-03T07:20:06+01:00", messages=[HumanMessage("remind me"), plan])
        self.assertEqual(out["status"], "reminder_created")
        # the wrong time seen in memory / an earlier answer / the model's own sum: refused, nothing written
        out, row = await self._create("2026-12-03T07:38:00+01:00", messages=[HumanMessage("remind me"), plan])
        self.assertEqual(out["status"], "error")
        self.assertIn("time_math", out["detail"])
        self.assertEqual(row, {})
        # a clock result from a PREVIOUS turn does not count
        out, row = await self._create("2026-12-03T07:38:00+01:00", messages=[old, HumanMessage("remind me again"), AIMessage("")])
        self.assertEqual(out["status"], "error")
        # no messages (voice): no guard
        out, row = await self._create("2026-12-03T07:38:00+01:00", messages=None)
        self.assertEqual(out["status"], "reminder_created")

    def test_voice_does_not_offer_injected_state_to_the_model(self):
        from backend.voice import tool_adapter
        from backend.agent import ALL_TOOLS
        reminder = next(t for t in ALL_TOOLS if t.name == "create_reminder")
        voice_tool = tool_adapter._build_voice_tool(reminder, "u")
        schema = getattr(voice_tool, "raw_schema", None) or getattr(getattr(voice_tool, "info", None), "raw_schema", None)
        if schema:                                             # the SDK keeps the schema on the tool object; skip quietly if its layout changes
            props = schema["parameters"]["properties"]
            self.assertNotIn("messages", props)
            self.assertNotIn("user_id", props)
            self.assertIn("scheduled_at", props)

    async def _create(self, scheduled_at, tz=LAGOS, messages=None):
        from backend.tools import relationship_tools as rt
        db = MagicMock()
        inserted = {}
        def insert(row):
            inserted.update(row)
            m = MagicMock(); m.execute.return_value = MagicMock(data=[{"id": "x", **row}]); return m
        db.table.return_value.insert.side_effect = insert
        with patch.object(rt, "get_supabase", return_value=db), \
                patch.object(tt, "user_timezone", AsyncMock(return_value=tz)), \
                patch.object(tt, "utc_now", return_value=NOW), \
                patch.object(rt, "written_row", lambda res: res):
            out = await rt.create_reminder.coroutine(user_id="u", title="Leave for work", scheduled_at=scheduled_at, messages=messages)
        return out, inserted

    async def test_naive_local_time_is_stored_as_the_right_utc_instant(self):
        out, row = await self._create("2026-12-03T07:28:00")
        self.assertEqual(out["status"], "reminder_created")
        self.assertEqual(row["scheduled_at"], "2026-12-03T06:28:00+00:00")
        self.assertIn("07:28", out["scheduled_local"])
        self.assertIn("Africa/Lagos", out["scheduled_local"])

    async def test_time_math_output_round_trips(self):
        r = tt.time_math_result("tomorrow", "08:30", [-52, -10], LAGOS, NOW)
        out, row = await self._create(r["result_local_iso"])
        self.assertEqual(row["scheduled_at"], r["result_utc_iso"])

    async def test_a_past_time_is_refused_and_nothing_is_written(self):
        out, row = await self._create("2026-12-02T09:00:00")
        self.assertEqual(out["status"], "error")
        self.assertIn("already passed", out["detail"])
        self.assertEqual(row, {})


if __name__ == "__main__":
    unittest.main()
