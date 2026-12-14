"""The two "bells": the Today badge counts nudges not yet SEEN (seen_at set, or already delivered on Telegram), and the strip's reminder can be
overdue, marked done or deleted. Offline: the database is the in-memory fake from support.py."""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException
from postgrest.exceptions import APIError

from backend.tests.support import A, B, Database, install_database
from backend.routers import nudges, reminders

NOW = datetime.now(timezone.utc)
N1, N2, N3 = ("30000000-0000-4000-8000-00000000000" + str(i) for i in (1, 2, 3))
R_SOON, R_OVERDUE, R_STALE = ("40000000-0000-4000-8000-00000000000" + str(i) for i in (1, 2, 3))


def run(coro):
    return asyncio.run(coro)


def iso(delta):
    return (NOW + delta).isoformat()


class Bell(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.db.rows["nudge_history"] = [
            {"id": N1, "user_id": A, "message": "m1", "nudge_type": "goal", "delivered_at": iso(-timedelta(hours=1)), "dismissed_at": None, "seen_at": None},
            {"id": N2, "user_id": A, "message": "m2", "nudge_type": "goal", "delivered_at": iso(-timedelta(hours=2)), "dismissed_at": None, "seen_at": iso(-timedelta(minutes=30))},
            {"id": N3, "user_id": A, "message": "m3", "nudge_type": "morning_briefing", "delivered_at": iso(-timedelta(hours=3)), "dismissed_at": None, "seen_at": None},
        ]
        self.db.rows["notification_deliveries"] = [{"id": "d1", "user_id": A, "nudge_id": N3, "status": "sent"}]
        install_database(self, self.db)

    def test_seen_comes_from_seen_at_or_a_telegram_delivery(self):
        rows = {r["id"]: r["seen"] for r in run(nudges.list_nudges(user_id=A))}
        self.assertEqual(rows, {N1: False, N2: True, N3: True})

    def test_marking_seen_stores_seen_at_for_the_owner_only(self):
        out = run(nudges.mark_seen(nudges.SeenInput(ids=[N1]), user_id=A))
        self.assertEqual(out, {"stored": True, "count": 1})
        self.assertTrue(next(r for r in self.db.rows["nudge_history"] if r["id"] == N1)["seen_at"])
        self.assertEqual({r["id"]: r["seen"] for r in run(nudges.list_nudges(user_id=A))}[N1], True)
        run(nudges.mark_seen(nudges.SeenInput(ids=[N1]), user_id=B))     # another user's ids change nothing
        self.assertEqual(sum(1 for r in self.db.rows["nudge_history"] if r.get("user_id") == B), 0)

    def test_before_migration_013_seen_is_not_stored_but_nothing_breaks(self):
        def missing(*a, **k):
            raise APIError({"code": "42703", "message": "column nudge_history.seen_at does not exist"})
        with patch.object(nudges, "_store_seen", missing):
            out = run(nudges.mark_seen(nudges.SeenInput(ids=[N1]), user_id=A))
        self.assertEqual(out["stored"], False)
        self.assertIn("013", out["reason"])
        for r in self.db.rows["nudge_history"]:
            r.pop("seen_at")
        rows = {r["id"]: r["seen"] for r in run(nudges.list_nudges(user_id=A))}
        self.assertEqual(rows, {N1: False, N2: False, N3: True}, "without the column, Telegram deliveries still count as seen")

    def test_bad_ids_are_refused(self):
        with self.assertRaises(Exception):
            nudges.SeenInput(ids=["not-a-uuid"])
        with self.assertRaises(Exception):
            nudges.SeenInput(ids=[N1] * 101)


class Strip(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.db.rows["relationship_events"] = [
            {"id": R_SOON, "user_id": A, "title": "Gym", "event_type": "task", "scheduled_at": iso(timedelta(days=4)), "completed_at": None},
            {"id": R_OVERDUE, "user_id": A, "title": "Call", "event_type": "task", "scheduled_at": iso(-timedelta(days=2)), "completed_at": None},
            {"id": R_STALE, "user_id": A, "title": "Old", "event_type": "task", "scheduled_at": iso(-timedelta(days=30)), "completed_at": None},
        ]
        install_database(self, self.db)

    def test_default_is_upcoming_only_as_before(self):
        self.assertEqual([r["id"] for r in run(reminders.list_reminders(user_id=A))], [R_SOON])

    def test_overdue_days_adds_recent_overdue_and_drops_stale(self):
        ids = [r["id"] for r in run(reminders.list_reminders(overdue_days=7, user_id=A))]
        self.assertEqual(sorted(ids), sorted([R_SOON, R_OVERDUE]))
        self.assertNotIn(R_STALE, ids)

    def test_mark_done(self):
        self.assertEqual(run(reminders.mark_done(R_OVERDUE, user_id=A))["status"], "done")
        self.assertTrue(next(r for r in self.db.rows["relationship_events"] if r["id"] == R_OVERDUE)["completed_at"])
        self.assertEqual(sorted(r["id"] for r in run(reminders.list_reminders(overdue_days=7, user_id=A))), [R_SOON])
        with self.assertRaises(HTTPException):
            run(reminders.mark_done(R_SOON, user_id=B))


if __name__ == "__main__":
    unittest.main()
