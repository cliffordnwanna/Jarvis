"""notify(): the one send path for proactive messages (docs/PROACTIVE_PLAN.md, Stage 1).

Rules under test: quiet hours 22:00-06:30 in users.timezone, at most 8 proactive deliveries per local day, only owner_reminder and
system_failure bypass both; one nudge per (user, type, subject_key, local date) so the two birthday paths can no longer both write.
Offline: an in-memory table store, fixed clocks, no network.
"""
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from backend import notify
from backend.tests.support import A, Database, PERSON


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def lagos_db(tz="Africa/Lagos"):
    db = Database()
    db.rows["users"] = [{"id": A, "timezone": tz}]
    db.rows["nudge_history"] = []
    db.rows["notification_deliveries"] = []
    return db


class QuietHoursAndCapTests(unittest.TestCase):
    """plan_delivery is pure: kind, the owner's local time, and how many proactive messages that local day already holds."""

    def test_daytime_message_goes_now(self):
        d = notify.plan_delivery("relationship_birthday", utc(2026, 12, 14, 9, 0), "Africa/Lagos", lambda day: 0)
        self.assertEqual((d.status, d.reason), ("pending", None))
        self.assertEqual(d.send_after, utc(2026, 12, 14, 9, 0))
        self.assertEqual(d.local_date, date(2026, 12, 14))

    def test_quiet_hours_hold_until_0630_local(self):
        # 21:30 UTC = 22:30 Lagos: held until 06:30 Lagos the next day (05:30 UTC)
        d = notify.plan_delivery("relationship_birthday", utc(2026, 12, 14, 21, 30), "Africa/Lagos", lambda day: 0)
        self.assertEqual((d.status, d.reason), ("pending", "quiet_hours"))
        self.assertEqual(d.send_after, utc(2026, 12, 15, 5, 30))
        self.assertEqual(d.local_date, date(2026, 12, 15))
        # 05:00 UTC = 06:00 Lagos: still quiet, held until 06:30 the same day
        d = notify.plan_delivery("goal", utc(2026, 12, 14, 5, 0), "Africa/Lagos", lambda day: 0)
        self.assertEqual(d.send_after, utc(2026, 12, 14, 5, 30))

    def test_quiet_hours_boundaries(self):
        at = lambda h, m: notify.plan_delivery("goal", utc(2026, 12, 14, h, m), "Africa/Lagos", lambda day: 0).reason
        self.assertEqual(at(21, 0), "quiet_hours")    # 22:00 Lagos: quiet starts
        self.assertIsNone(at(20, 59))                 # 21:59 Lagos
        self.assertEqual(at(5, 29), "quiet_hours")    # 06:29 Lagos
        self.assertIsNone(at(5, 30))                  # 06:30 Lagos: quiet ends

    def test_quiet_hours_use_the_owners_time_zone_not_lagos(self):
        # 03:30 UTC = 22:30 in New York (previous day, EST): quiet there, although it is 04:30 in Lagos too; 15:00 UTC = 10:00 New York: not quiet
        d = notify.plan_delivery("goal", utc(2026, 12, 14, 3, 30), "America/New_York", lambda day: 0)
        self.assertEqual(d.reason, "quiet_hours")
        self.assertEqual(d.send_after, utc(2026, 12, 14, 11, 30))     # 06:30 EST
        self.assertIsNone(notify.plan_delivery("goal", utc(2026, 12, 14, 15, 0), "America/New_York", lambda day: 0).reason)

    def test_an_unknown_time_zone_falls_back_to_lagos(self):
        d = notify.plan_delivery("goal", utc(2026, 12, 14, 21, 30), "Not/AZone", lambda day: 0)
        self.assertEqual(d.reason, "quiet_hours")

    def test_ninth_proactive_message_of_the_local_day_is_dropped(self):
        d = notify.plan_delivery("goal", utc(2026, 12, 14, 12, 0), "Africa/Lagos", lambda day: 8)
        self.assertEqual((d.status, d.reason), ("suppressed", "daily_cap"))
        self.assertEqual(notify.plan_delivery("goal", utc(2026, 12, 14, 12, 0), "Africa/Lagos", lambda day: 7).status, "pending")

    def test_the_cap_is_counted_on_the_day_a_held_message_will_be_sent(self):
        seen = []
        notify.plan_delivery("goal", utc(2026, 12, 14, 22, 0), "Africa/Lagos", lambda day: seen.append(day) or 0)
        self.assertEqual(seen, [date(2026, 12, 15)])

    def test_only_owner_reminders_and_failure_alerts_bypass_quiet_hours_and_cap(self):
        night, full = utc(2026, 12, 14, 23, 0), (lambda day: 50)
        for kind in ("owner_reminder", "system_failure"):
            d = notify.plan_delivery(kind, night, "Africa/Lagos", full)
            self.assertEqual((d.status, d.reason, d.send_after, d.bypass), ("pending", None, night, True), kind)
        for kind in ("relationship_birthday", "morning_briefing", "goal", "weather", "email"):
            d = notify.plan_delivery(kind, night, "Africa/Lagos", full)
            self.assertFalse(d.bypass, kind)
            self.assertNotEqual(d.send_after, night, kind)


class NotifyWritesTests(unittest.TestCase):
    def test_keys_without_a_channel_write_keys_but_no_delivery_row(self):
        db = lagos_db()
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "1", "TELEGRAM_ENABLED": "0"}):
            out = notify.notify(A, "goal", "goal:g1", "x", db=db, now=utc(2026, 12, 14, 12, 0))
        [row] = db.rows["nudge_history"]
        self.assertEqual((row["subject_key"], row["local_date"]), ("goal:g1", "2026-12-14"))
        self.assertEqual(db.rows["notification_deliveries"], [])
        self.assertEqual(out.status, "created")

    def test_a_channel_without_keys_writes_neither_and_says_so(self):
        db = lagos_db()
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "0", "TELEGRAM_ENABLED": "1"}), self.assertLogs("backend.notify", level="WARNING"):
            notify.notify(A, "goal", "goal:g1", "x", db=db, now=utc(2026, 12, 14, 12, 0))
        self.assertNotIn("subject_key", db.rows["nudge_history"][0])
        self.assertEqual(db.rows["notification_deliveries"], [])

    def test_both_flags_default_off(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NOTIFY_DB_KEYS", None); os.environ.pop("TELEGRAM_ENABLED", None)
            self.assertEqual((notify.db_keys_enabled(), notify.delivery_enabled()), (False, False))

    def test_writes_the_nudge_and_no_delivery_row_while_no_channel_is_enabled(self):
        db = lagos_db()
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "0", "TELEGRAM_ENABLED": "0"}):
            out = notify.notify(A, "relationship_birthday", f"person:{PERSON}", "Ada's birthday is in 2 days.", "medium",
                                person_id=PERSON, db=db, now=utc(2026, 12, 14, 9, 0))
        self.assertEqual(out.status, "created")
        [row] = db.rows["nudge_history"]
        self.assertEqual((row["user_id"], row["nudge_type"], row["person_id"], row["priority"]), (A, "relationship_birthday", PERSON, "medium"))
        self.assertNotIn("subject_key", row)                      # columns arrive with migration 010
        self.assertEqual(db.rows["notification_deliveries"], [])
        self.assertEqual(out.delivery.status, "pending")          # the decision is still made (and returned)

    def test_with_a_channel_enabled_writes_nudge_keys_and_a_delivery_row(self):
        db = lagos_db()
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "1", "TELEGRAM_ENABLED": "1"}):
            out = notify.notify(A, "relationship_birthday", f"person:{PERSON}", "Ada's birthday is today.", "high",
                                person_id=PERSON, db=db, now=utc(2026, 12, 14, 21, 30))
        [nudge] = db.rows["nudge_history"]
        self.assertEqual((nudge["subject_key"], nudge["local_date"]), (f"person:{PERSON}", "2026-12-14"))
        [delivery] = db.rows["notification_deliveries"]
        self.assertEqual(delivery["nudge_id"], nudge["id"])
        self.assertEqual((delivery["user_id"], delivery["channel"], delivery["status"], delivery["attempts"]), (A, "telegram", "pending", 0))
        self.assertEqual((delivery["send_after"], delivery["local_date"], delivery["bypass"]), (utc(2026, 12, 15, 5, 30).isoformat(), "2026-12-15", False))
        self.assertEqual(out.status, "created")

    def test_the_cap_reads_existing_deliveries_for_that_local_day(self):
        db = lagos_db()
        db.rows["notification_deliveries"] = [
            {"user_id": A, "local_date": "2026-12-14", "bypass": False, "status": s} for s in ["sent"] * 6 + ["pending"] * 2
        ] + [{"user_id": A, "local_date": "2026-12-14", "bypass": True, "status": "sent"},          # bypass kinds do not count
             {"user_id": A, "local_date": "2026-12-14", "bypass": False, "status": "suppressed"},  # dropped ones do not count
             {"user_id": A, "local_date": "2026-12-13", "bypass": False, "status": "sent"}]        # another day
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "1", "TELEGRAM_ENABLED": "1"}):
            capped = notify.notify(A, "goal", "goal:g1", "Pick up the thesis.", "low", db=db, now=utc(2026, 12, 14, 12, 0))
            reminder = notify.notify(A, "owner_reminder", "reminder:r1@2026-12-14T12:00:00+00:00", "Call the bank.", "medium",
                                     nudge_type="relationship_reminder", db=db, now=utc(2026, 12, 14, 12, 0))
        self.assertEqual((capped.delivery.status, capped.delivery.reason), ("suppressed", "daily_cap"))
        self.assertEqual(reminder.delivery.status, "pending")
        self.assertEqual(len(db.rows["nudge_history"]), 2)       # the bell still shows both

    def test_same_subject_same_local_day_is_one_nudge(self):
        db = lagos_db()
        args = dict(person_id=PERSON, db=db)
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "0", "TELEGRAM_ENABLED": "0"}):
            first = notify.notify(A, "relationship_birthday", f"person:{PERSON}", "Ada's birthday is in 2 days.", "medium", now=utc(2026, 12, 14, 8, 0), **args)
            second = notify.notify(A, "relationship_birthday", f"person:{PERSON}", "Ada's birthday is in 1 day. Send them a message.", "high", now=utc(2026, 12, 14, 15, 0), **args)
            next_day = notify.notify(A, "relationship_birthday", f"person:{PERSON}", "Ada's birthday is tomorrow.", "high", now=utc(2026, 12, 15, 8, 0), **args)
        self.assertEqual([first.status, second.status, next_day.status], ["created", "duplicate", "created"])
        self.assertEqual(len(db.rows["nudge_history"]), 2)

    def test_local_day_not_utc_day_decides_a_duplicate(self):
        # 23:30 UTC on the 14th is 00:30 on the 15th in Lagos: a new local day, so a new nudge
        db = lagos_db()
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "0", "TELEGRAM_ENABLED": "0"}):
            a = notify.notify(A, "relationship_birthday", f"person:{PERSON}", "x", person_id=PERSON, db=db, now=utc(2026, 12, 14, 12, 0))
            b = notify.notify(A, "relationship_birthday", f"person:{PERSON}", "y", person_id=PERSON, db=db, now=utc(2026, 12, 14, 23, 30))
        self.assertEqual([a.status, b.status], ["created", "created"])

    def test_a_rescheduled_reminder_is_not_swallowed(self):
        db = lagos_db()
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "0", "TELEGRAM_ENABLED": "0"}):
            first = notify.notify(A, "owner_reminder", notify.reminder_key("r1", "2026-12-14T09:00:00+00:00"), "Call the bank.",
                                  nudge_type="relationship_reminder", db=db, now=utc(2026, 12, 14, 9, 0))
            moved = notify.notify(A, "owner_reminder", notify.reminder_key("r1", "2026-12-14T15:00:00+00:00"), "Call the bank.",
                                  nudge_type="relationship_reminder", db=db, now=utc(2026, 12, 14, 15, 0))
        self.assertEqual([first.status, moved.status], ["created", "created"])

    def test_a_unique_index_conflict_counts_as_a_duplicate(self):
        from postgrest.exceptions import APIError
        db = lagos_db()
        real_table = db.table

        def table(name):
            q = real_table(name)
            if name == "nudge_history":
                original = q.insert
                def insert(payload):
                    original(payload)
                    def boom():
                        raise APIError({"code": "23505", "message": "duplicate key value violates unique constraint"})
                    q.execute = boom
                    return q
                q.insert = insert
            return q
        db.table = table
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "1", "TELEGRAM_ENABLED": "1"}):
            out = notify.notify(A, "goal", "goal:g1", "x", db=db, now=utc(2026, 12, 14, 12, 0))
        self.assertEqual(out.status, "duplicate")
        self.assertEqual(db.rows["notification_deliveries"], [])

    def test_a_storage_failure_is_reported_not_raised(self):
        db = lagos_db()
        db.failure = True
        with self.assertLogs("backend.notify", level="ERROR"):
            out = notify.notify(A, "goal", "goal:g1", "x", db=db, now=utc(2026, 12, 14, 12, 0))
        self.assertEqual(out.status, "failed")

    def test_unknown_urgency_is_stored_as_medium(self):
        db = lagos_db()
        notify.notify(A, "goal", "goal:g1", "x", "urgent!!", db=db, now=utc(2026, 12, 14, 12, 0))
        self.assertEqual(db.rows["nudge_history"][0]["priority"], "medium")


class BirthdayPathsTests(unittest.IsolatedAsyncioTestCase):
    """The double birthday nudge: scheduler.check_birthdays and nudge_engine.evaluate_nudges wrote different wording, so the
    message-based dedupe never matched. Both now go through notify with subject_key person:<id>."""

    async def test_both_birthday_paths_on_one_day_write_one_nudge(self):
        from backend import nudge_engine, scheduler
        db = lagos_db()
        soon = datetime.now(timezone.utc) + timedelta(days=2)    # check_birthdays says "in 2 days", the engine "in 1 day"
        db.rows["people"] = [{"id": PERSON, "user_id": A, "name": "Ada", "birthday": f"1990-{soon.month:02d}-{soon.day:02d}"}]
        with patch.dict(os.environ, {"NOTIFY_DB_KEYS": "0", "TELEGRAM_ENABLED": "0"}), patch.object(scheduler, "get_supabase", return_value=db), \
                patch.object(nudge_engine, "get_supabase", return_value=db):
            await scheduler.check_birthdays()
            inserted = await nudge_engine.evaluate_nudges({}, A)
            await scheduler.check_birthdays()
        birthday_rows = [r for r in db.rows["nudge_history"] if r["nudge_type"] == "relationship_birthday"]
        self.assertEqual(len(birthday_rows), 1, birthday_rows)
        self.assertEqual(inserted, [])

    async def test_due_reminder_goes_through_notify_as_owner_reminder(self):
        from backend import scheduler
        db = lagos_db()
        at = (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()
        db.rows["relationship_events"] = [{"id": "e1", "user_id": A, "person_id": None, "title": "Call the bank", "event_type": "reminder",
                                           "scheduled_at": at, "nudge_sent": False, "completed_at": None}]
        seen = []
        real = notify.notify
        with patch.object(scheduler, "get_supabase", return_value=db), \
                patch.object(notify, "notify", side_effect=lambda *a, **k: seen.append((a, k)) or real(*a, **k)):
            await scheduler.check_due_events()
        (args, kwargs), = seen
        self.assertEqual(args[1:3], ("owner_reminder", notify.reminder_key("e1", at)))
        self.assertEqual(kwargs["nudge_type"], "relationship_reminder")
        self.assertTrue(db.rows["relationship_events"][0]["nudge_sent"])
        self.assertEqual(len(db.rows["nudge_history"]), 1)


class BriefingAndGoalPathsTests(unittest.IsolatedAsyncioTestCase):
    """The morning briefing and stale-goal nudges go through notify() too: subject 'briefing' / 'goal:<id>', kinds that count toward the
    daily cap. The briefing is written every morning (even with nothing to report) so a missing keyed 'briefing' row means a broken job."""

    def keyed(self):
        return patch.dict(os.environ, {"NOTIFY_DB_KEYS": "1", "TELEGRAM_ENABLED": "0"})

    def spy(self, seen):
        real = notify.notify
        return patch.object(notify, "notify", side_effect=lambda *a, **k: seen.append((a, k)) or real(*a, **k))

    async def briefing(self, db, fail_llm=True):
        from backend import scheduler
        llm = unittest.mock.MagicMock()
        llm.return_value.chat.completions.create = unittest.mock.AsyncMock(side_effect=RuntimeError("offline"))
        with patch("backend.db.postgres.get_supabase", return_value=db), patch("openai.AsyncOpenAI", llm):
            await scheduler.morning_weather_briefing()

    def briefing_db(self, people=()):
        db = lagos_db()
        db.rows["users"] = [{"id": A, "timezone": "Africa/Lagos", "home_lat": None, "home_lng": None}]
        db.rows["world_state"] = []
        db.rows["people"] = list(people)
        db.rows["goals"] = []
        return db

    async def test_briefing_goes_through_notify_keyed_briefing(self):
        soon = datetime.now(timezone.utc) + timedelta(days=1)
        db = self.briefing_db([{"id": PERSON, "user_id": A, "name": "Ada", "birthday": f"1990-{soon.month:02d}-{soon.day:02d}",
                                "strength_signal": "warm"}])
        seen = []
        with self.keyed(), self.spy(seen):
            await self.briefing(db)
        (args, kwargs), = seen
        self.assertEqual(args[1:3], ("morning_briefing", "briefing"))
        self.assertEqual(kwargs.get("nudge_type", "morning_briefing"), "morning_briefing")
        row, = db.rows["nudge_history"]
        self.assertEqual((row["nudge_type"], row["subject_key"], row["priority"]), ("morning_briefing", "briefing", "high"))
        self.assertIsNotNone(row["local_date"])
        self.assertIn("Ada", row["message"])

    async def test_briefing_is_written_once_per_local_day(self):
        db = self.briefing_db()
        with self.keyed():
            await self.briefing(db)
            await self.briefing(db)
        self.assertEqual(len(db.rows["nudge_history"]), 1)

    async def test_a_quiet_morning_still_writes_a_keyed_briefing(self):
        db = self.briefing_db()
        with self.keyed():
            await self.briefing(db)
        row, = db.rows["nudge_history"]
        self.assertEqual(row["subject_key"], "briefing")
        self.assertIn("Nothing needs your attention", row["message"])

    async def test_stale_goal_goes_through_notify_keyed_by_goal_id(self):
        from backend import nudge_engine
        db = lagos_db()
        db.rows["people"] = []
        old = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()
        state = {"goals": {"active_goals": [{"id": "g1", "title": "Finish the thesis", "last_touched_at": old},
                                            {"title": "No id, never keyed", "last_touched_at": old}]}}
        seen = []
        with self.keyed(), self.spy(seen), patch.object(nudge_engine, "get_supabase", return_value=db):
            first = await nudge_engine.evaluate_nudges(state, A)
            again = await nudge_engine.evaluate_nudges(state, A)
        # Since 2026-12-14 the second run the same day does not even reach notify (one goal nudge a day, each goal at most weekly).
        self.assertEqual([a[1:3] for a, _ in seen], [("goal", "goal:g1")])
        row, = db.rows["nudge_history"]
        self.assertEqual((row["nudge_type"], row["subject_key"], row["priority"]), ("goal", "goal:g1", "low"))
        self.assertEqual((len(first), again), (1, []))

    def test_briefing_and_goal_count_toward_the_cap(self):
        for kind in ("morning_briefing", "goal"):
            self.assertNotIn(kind, notify.BYPASS)
            self.assertEqual(notify.plan_delivery(kind, utc(2026, 12, 14, 12, 0), "Africa/Lagos", lambda day: notify.DAILY_CAP).status,
                             "suppressed", kind)


if __name__ == "__main__":
    unittest.main()
