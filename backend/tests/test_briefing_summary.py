"""The morning briefing on Telegram: a one-line summary of counts and times, then the app link (docs/PROACTIVE_PLAN.md, Stage 1).
Bot messages are not end-to-end encrypted, so no names, email subjects, event titles, message text or amounts ever go out; the only
free text is the owner's own top goal title (and not even that if it mentions money). Offline: in-memory tables, Google faked."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from backend import briefing_summary, delivery
from backend.channels import fake
from backend.connections import google
from backend.tests.support import A, Database

NOW = datetime(2026, 12, 15, 5, 30, tzinfo=timezone.utc)          # 06:30 Lagos
BRIEFING_TEXT = "Good morning. Ada's birthday is tomorrow, the ₦250,000 rent is due, and Tunde emailed about the loan."
LEAKS = ("Ada", "Tunde", "250,000", "500,000", "₦", "rent", "loan", "Lunch", "Invoice", "Kemi", "Good morning")


def world(goals=None, weather=True, reminders=1):
    db = Database()
    db.rows["users"] = [{"id": A, "timezone": "Africa/Lagos"}]
    db.rows["world_state"] = [{"user_id": A, "state": {"environment": {"weather": {
        "temp_c": 31.4, "condition": "partly_cloudy", "raining_now": False, "forecast_3h_rain_prob": 0.7,
        "fetched_at": (NOW - timedelta(minutes=20)).isoformat()}}}}] if weather else []
    db.rows["goals"] = goals if goals is not None else [
        {"id": "g2", "user_id": A, "title": "Read more", "status": "active", "urgency": "low", "last_touched_at": None},
        {"id": "g1", "user_id": A, "title": "Ship Telegram linking", "status": "active", "urgency": "high", "last_touched_at": None}]
    db.rows["relationship_events"] = [
        {"id": f"e{i}", "user_id": A, "event_type": "reminder", "title": "Pay Kemi ₦500,000", "nudge_sent": False, "completed_at": None,
         "scheduled_at": (NOW + timedelta(hours=3 + i)).isoformat()} for i in range(reminders)] + [
        {"id": "late", "user_id": A, "event_type": "reminder", "title": "tomorrow", "nudge_sent": False, "completed_at": None,
         "scheduled_at": (NOW + timedelta(days=1)).isoformat()}]
    return db


def fake_google(connected=True):
    async def call(user_id, provider, method, url, **kwargs):
        if not connected:
            raise google.NotConnected("not connected")
        if provider == "google_calendar":
            return SimpleNamespace(status_code=200, json=lambda: {"items": [
                {"summary": "All day: Kemi's wedding", "start": {"date": "2026-12-15"}},
                {"summary": "Lunch with Ada about the ₦500,000 loan", "start": {"dateTime": "2026-12-15T09:00:00+01:00"}},
                {"summary": "Invoice review", "start": {"dateTime": "2026-12-15T14:30:00+01:00"}},
                {"summary": "Cancelled", "status": "cancelled", "start": {"dateTime": "2026-12-15T08:00:00+01:00"}}]})
        if provider == "google_gmail":
            return SimpleNamespace(status_code=200, json=lambda: {"messages": [{"id": "m1"}, {"id": "m2"}], "resultSizeEstimate": 2})
        raise AssertionError(provider)
    return patch.object(google, "call", side_effect=call)


class SummaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {"JARVIS_APP_URL": "https://app.example.invalid"}))

    async def test_counts_and_times_only(self):
        with fake_google():
            text = await briefing_summary.summary_text(world(), A, NOW)
        line, link = text.split("\n")
        self.assertEqual(line, "⛅ 31°C, rain likely (70%) · 2 meetings, first at 9:00 · 2 important emails · 1 reminder due · Focus: Ship Telegram linking")
        self.assertEqual(link, "https://app.example.invalid")
        for word in LEAKS:
            self.assertNotIn(word, text, word)

    async def test_google_not_connected_drops_those_parts_only(self):
        with fake_google(connected=False):
            text = await briefing_summary.summary_text(world(reminders=2), A, NOW)
        self.assertEqual(text.split("\n")[0], "⛅ 31°C, rain likely (70%) · 2 reminders due · Focus: Ship Telegram linking")

    async def test_a_goal_mentioning_money_is_not_named(self):
        goals = [{"id": "g1", "user_id": A, "title": "Save ₦2,000,000 for the car", "status": "active", "urgency": "high", "last_touched_at": None}]
        with fake_google(connected=False):
            text = await briefing_summary.summary_text(world(goals=goals, weather=False, reminders=0), A, NOW)
        self.assertNotIn("2,000,000", text)
        self.assertEqual(text, "Your morning briefing is ready: https://app.example.invalid")

    async def test_a_slow_source_is_skipped_not_waited_for(self):
        import asyncio

        async def slow(*a, **k):
            await asyncio.sleep(5)
        with patch.object(google, "call", side_effect=slow), patch.object(briefing_summary, "SOURCE_TIMEOUT", 0.05):
            text = await briefing_summary.summary_text(world(), A, NOW)
        self.assertIn("1 reminder due", text)
        self.assertNotIn("meeting", text)


class BriefingDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_delivery_job_sends_the_summary_never_the_briefing_text(self):
        db = world()
        db.rows["telegram_links"] = [{"user_id": A, "chat_id": "4242", "linked_at": "x", "code_hash": None}]
        db.rows["nudge_history"] = [{"id": "n1", "user_id": A, "message": BRIEFING_TEXT, "nudge_type": "morning_briefing", "person_id": None}]
        db.rows["notification_deliveries"] = [{"id": "d1", "user_id": A, "nudge_id": "n1", "channel": "telegram", "kind": "morning_briefing",
                                               "bypass": False, "status": "pending", "attempts": 0, "last_error_code": None,
                                               "send_after": NOW.isoformat(), "local_date": "2026-12-15", "sent_at": None, "claimed_at": None}]
        ch = fake.FakeChannel()
        with fake_google(), patch.dict(os.environ, {"NOTIFY_DB_KEYS": "1", "TELEGRAM_ENABLED": "1", "JARVIS_APP_URL": "https://app.example.invalid"}):
            await delivery.deliver_due(db=db, channel=ch, now=NOW)
        [(address, text)] = ch.sent
        self.assertTrue(text.startswith("⛅ 31°C"), text)
        for word in LEAKS:
            self.assertNotIn(word, text, word)


if __name__ == "__main__":
    unittest.main()
