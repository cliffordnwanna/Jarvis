"""The delivery job (docs/PROACTIVE_PLAN.md, Stage 1): sends pending notification_deliveries through the enabled channel.

Claims with a conditional update (pending -> sending WHERE status = 'pending' AND attempts = n) so two runs never send one row; applies the
same quiet hours, daily cap and bypass kinds as notify(); retries with backoff and gives up after 3 attempts, storing the error code only;
every message goes out in full (no privacy filtering, the owner's choice). Offline: in-memory tables, the fake channel, fixed clocks.
"""
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from backend import delivery
from backend.channels import fake
from backend.tests.support import A, Database

ON = {"NOTIFY_DB_KEYS": "1", "TELEGRAM_ENABLED": "1"}
NOON = datetime(2026, 12, 14, 11, 0, tzinfo=timezone.utc)          # 12:00 Lagos


def world(*deliveries, nudges=None, linked=True):
    db = Database()
    db.rows["users"] = [{"id": A, "timezone": "Africa/Lagos"}]
    db.rows["telegram_links"] = [{"user_id": A, "chat_id": "4242" if linked else None, "linked_at": "x" if linked else None, "code_hash": None}]
    db.rows["nudge_history"] = nudges if nudges is not None else [{"id": "n1", "user_id": A, "message": "Pick up the thesis this week.", "nudge_type": "goal", "person_id": None}]
    db.rows["notification_deliveries"] = [dict(d) for d in deliveries]
    return db


def row(**over):
    base = {"id": "d1", "user_id": A, "nudge_id": "n1", "channel": "telegram", "kind": "goal", "bypass": False, "status": "pending",
            "attempts": 0, "last_error_code": None, "send_after": (NOON - timedelta(minutes=1)).isoformat(), "local_date": "2026-12-14", "sent_at": None, "claimed_at": None}
    return {**base, **over}


async def run(db, channel, now=NOON, env=ON):
    with patch.dict(os.environ, env):
        return await delivery.deliver_due(db=db, channel=channel, now=now)


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_off_by_default_sends_nothing(self):
        db, ch = world(row()), fake.FakeChannel()
        out = await run(db, ch, env={"NOTIFY_DB_KEYS": "0", "TELEGRAM_ENABLED": "0"})
        self.assertEqual(out["skipped"], "off")
        self.assertEqual((ch.sent, db.rows["notification_deliveries"][0]["status"]), ([], "pending"))

    async def test_a_due_row_is_sent_once_and_marked_sent(self):
        db, ch = world(row()), fake.FakeChannel()
        out = await run(db, ch)
        self.assertEqual(ch.sent, [("4242", "Pick up the thesis this week.")])
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((d["status"], d["attempts"], d["sent_at"]), ("sent", 1, NOON.isoformat()))
        self.assertEqual(out["sent"], 1)
        await run(db, ch)                                                     # a second run finds nothing to do
        self.assertEqual(len(ch.sent), 1)

    async def test_not_yet_due_rows_wait(self):
        db, ch = world(row(send_after=(NOON + timedelta(minutes=5)).isoformat())), fake.FakeChannel()
        await run(db, ch)
        self.assertEqual((ch.sent, db.rows["notification_deliveries"][0]["status"]), ([], "pending"))

    async def test_a_row_claimed_by_another_run_is_not_sent_twice(self):
        db, ch = world(row()), fake.FakeChannel()
        real_table = db.table

        def table(name):
            q = real_table(name)
            if name == "notification_deliveries":
                original = q.update
                def update(payload):
                    if payload.get("status") == "sending":                    # another run claims it between our read and our claim
                        db.rows["notification_deliveries"][0].update({"status": "sending", "attempts": 1})
                    return original(payload)
                q.update = update
            return q
        db.table = table
        out = await run(db, ch)
        self.assertEqual((ch.sent, out["claimed_elsewhere"]), ([], 1))

    async def test_failures_retry_with_backoff_then_give_up_after_3(self):
        db, ch = world(row()), fake.FakeChannel(fail_with="429")
        await run(db, ch)
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((d["status"], d["attempts"], d["last_error_code"]), ("pending", 1, "429"))
        self.assertEqual(d["send_after"], (NOON + delivery.BACKOFF[0]).isoformat())
        await run(db, ch, now=NOON + delivery.BACKOFF[0])
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((d["status"], d["attempts"]), ("pending", 2))
        self.assertEqual(d["send_after"], (NOON + delivery.BACKOFF[0] + delivery.BACKOFF[1]).isoformat())
        await run(db, ch, now=NOON + delivery.BACKOFF[0] + delivery.BACKOFF[1])
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((d["status"], d["attempts"], d["last_error_code"]), ("failed", 3, "429"))
        await run(db, ch, now=NOON + timedelta(days=1))
        self.assertEqual(db.rows["notification_deliveries"][0]["attempts"], 3)          # never a 4th

    async def test_quiet_hours_at_send_time_hold_until_0630(self):
        night = datetime(2026, 12, 14, 22, 0, tzinfo=timezone.utc)                       # 23:00 Lagos
        db, ch = world(row(send_after=(night - timedelta(minutes=1)).isoformat())), fake.FakeChannel()
        await run(db, ch, now=night)
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((ch.sent, d["status"], d["attempts"]), ([], "pending", 0))
        self.assertEqual(d["send_after"], datetime(2026, 12, 15, 5, 30, tzinfo=timezone.utc).isoformat())

    async def test_bypass_kinds_go_out_at_night(self):
        night = datetime(2026, 12, 14, 22, 0, tzinfo=timezone.utc)
        nudges = [{"id": "n1", "user_id": A, "message": "Take the medicine.", "nudge_type": "relationship_reminder", "person_id": None}]
        db, ch = world(row(kind="owner_reminder", bypass=True, send_after=night.isoformat()), nudges=nudges), fake.FakeChannel()
        await run(db, ch, now=night)
        self.assertEqual(ch.sent, [("4242", "Take the medicine.")])

    async def test_the_daily_cap_is_checked_again_at_send_time(self):
        sent_today = [row(id=f"s{i}", status="sent", nudge_id=f"x{i}") for i in range(delivery.notify.DAILY_CAP)]
        db, ch = world(row(), *sent_today), fake.FakeChannel()
        await run(db, ch)
        d = next(r for r in db.rows["notification_deliveries"] if r["id"] == "d1")
        self.assertEqual((ch.sent, d["status"], d["last_error_code"]), ([], "suppressed", "daily_cap"))

    async def test_an_unlinked_owner_fails_without_retry(self):
        db, ch = world(row(), linked=False), fake.FakeChannel()
        await run(db, ch)
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((ch.sent, d["status"], d["last_error_code"]), ([], "failed", "not_linked"))

    async def test_every_kind_goes_out_in_full_including_people_money_and_the_briefing(self):
        """The owner chose no privacy filtering on Telegram (2026-12-14): the nudge's text is sent as written."""
        briefing = "Good morning. 31°C, rain likely after 3pm.\nMeetings: 09:00 Design review with Ada.\nEmail: Bank (statement ready)."
        cases = [
            ({"nudge_type": "relationship_birthday", "person_id": "p1", "message": "Ada's birthday is today."}, "relationship_birthday"),
            ({"nudge_type": "relationship_reminder", "person_id": None, "message": "Pay the ₦250,000 rent to the landlord."}, "owner_reminder"),
            ({"nudge_type": "relationship_reminder", "person_id": None, "message": "Check the bank transfer from work."}, "owner_reminder"),
            ({"nudge_type": "morning_briefing", "person_id": None, "message": briefing}, "morning_briefing"),
        ]
        for nudge, kind in cases:
            db = world(row(kind=kind), nudges=[{"id": "n1", "user_id": A, **nudge}])
            ch = fake.FakeChannel()
            await run(db, ch)
            self.assertEqual(ch.sent, [("4242", nudge["message"])], kind)

    async def test_an_empty_nudge_falls_back_to_the_app_link(self):
        nudges = [{"id": "n1", "user_id": A, "message": "  ", "nudge_type": "goal", "person_id": None}]
        db, ch = world(row(), nudges=nudges), fake.FakeChannel()
        with patch.dict(os.environ, {"JARVIS_APP_URL": "https://app.example.invalid"}):
            await run(db, ch)
        self.assertEqual(ch.sent, [("4242", "Something from JARVIS is waiting in the app: https://app.example.invalid")])

    async def test_the_claim_stamps_claimed_at_and_keeps_send_after(self):
        due = (NOON - timedelta(minutes=1)).isoformat()
        db, ch = world(row(send_after=due)), fake.FakeChannel(fail_with="429")
        seen = []
        real_table = db.table

        def table(name):
            q = real_table(name)
            if name == "notification_deliveries":
                original = q.update
                q.update = lambda payload: seen.append(dict(payload)) or original(payload)
            return q
        db.table = table
        await run(db, ch)
        claim = next(p for p in seen if p.get("status") == "sending")
        self.assertEqual(claim["claimed_at"], NOON.isoformat())
        self.assertNotIn("send_after", claim)                                  # the due time is never overwritten by a claim
        d = db.rows["notification_deliveries"][0]
        self.assertIsNone(d["claimed_at"])                                     # back to pending for a retry: no claim held

    async def test_a_held_row_claimed_late_is_not_stuck(self):
        # held by quiet hours until 06:30 Lagos (05:30 UTC), the job only gets to it at 05:45 UTC: due 15 minutes ago, claimed just now
        late = datetime(2026, 12, 14, 5, 45, tzinfo=timezone.utc)
        db, ch = world(row(send_after=datetime(2026, 12, 14, 5, 30, tzinfo=timezone.utc).isoformat())), fake.FakeChannel()
        out = await run(db, ch, now=late)
        self.assertEqual((len(ch.sent), out["stuck"]), (1, 0))
        # and a row another run claimed 2 minutes ago, due long before, is in flight, not stuck: untouched
        busy = row(status="sending", attempts=1, send_after=(NOON - timedelta(hours=5)).isoformat(), claimed_at=(NOON - timedelta(minutes=2)).isoformat())
        db, ch = world(busy), fake.FakeChannel()
        out = await run(db, ch)
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((ch.sent, d["status"], out["stuck"]), ([], "sending", 0))

    async def test_a_stuck_row_is_reclaimed_exactly_once_and_never_resent(self):
        stuck = row(status="sending", attempts=1, claimed_at=(NOON - timedelta(minutes=30)).isoformat())
        db, ch = world(stuck), fake.FakeChannel()
        first = await run(db, ch)
        second = await run(db, ch, now=NOON + timedelta(minutes=1))
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((ch.sent, d["status"], d["last_error_code"]), ([], "failed", "unknown_outcome"))
        self.assertEqual((first["stuck"], second["stuck"]), (1, 0))

    async def test_a_stuck_owner_reminder_or_alert_is_resent_once_marked_as_a_possible_repeat(self):
        for kind, nudge_type in (("owner_reminder", "relationship_reminder"), ("system_failure", "system_failure")):
            nudges = [{"id": "n1", "user_id": A, "message": "Take the medicine.", "nudge_type": nudge_type, "person_id": None}]
            stuck = row(kind=kind, bypass=True, status="sending", attempts=1, claimed_at=(NOON - timedelta(minutes=30)).isoformat())
            db, ch = world(stuck, nudges=nudges), fake.FakeChannel()
            first = await run(db, ch)
            d = db.rows["notification_deliveries"][0]
            self.assertEqual(ch.sent, [("4242", "(may be a repeat) Take the medicine.")], kind)
            self.assertEqual((d["status"], d["last_error_code"], d["attempts"], first["resent"]), ("sent", "resent", 2, 1), kind)

    async def test_a_resend_is_never_repeated(self):
        nudges = [{"id": "n1", "user_id": A, "message": "Take the medicine.", "nudge_type": "relationship_reminder", "person_id": None}]
        # the re-send itself got stuck: it is settled as unknown, not sent a third time
        stuck = row(kind="owner_reminder", bypass=True, status="sending", attempts=2, last_error_code="resent",
                    claimed_at=(NOON - timedelta(minutes=30)).isoformat())
        db, ch = world(stuck, nudges=nudges), fake.FakeChannel()
        out = await run(db, ch)
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((ch.sent, d["status"], d["last_error_code"], out["resent"]), ([], "failed", "unknown_outcome", 0))
        # a re-send that fails is final too
        stuck = row(kind="owner_reminder", bypass=True, status="sending", attempts=1, claimed_at=(NOON - timedelta(minutes=30)).isoformat())
        db, ch = world(stuck, nudges=nudges), fake.FakeChannel(fail_with="502")
        await run(db, ch)
        await run(db, ch, now=NOON + timedelta(hours=1))
        d = db.rows["notification_deliveries"][0]
        self.assertEqual((len(ch.sent) if hasattr(ch, "sent") else 0, d["status"], d["last_error_code"]), (0, "failed", "resent_failed"))

    async def test_ordinary_stuck_kinds_are_not_resent(self):
        for kind in ("goal", "morning_briefing", "relationship_birthday"):
            stuck = row(kind=kind, status="sending", attempts=1, claimed_at=(NOON - timedelta(minutes=30)).isoformat())
            db, ch = world(stuck), fake.FakeChannel()
            await run(db, ch)
            self.assertEqual((ch.sent, db.rows["notification_deliveries"][0]["last_error_code"]), ([], "unknown_outcome"), kind)

    async def test_two_runs_cannot_both_reclaim_a_stuck_row(self):
        old = (NOON - timedelta(minutes=30)).isoformat()
        db, ch = world(row(status="sending", attempts=1, claimed_at=old)), fake.FakeChannel()
        real_table = db.table
        seen = []

        def table(name):
            q = real_table(name)
            if name == "notification_deliveries":
                original = q.update
                def update(payload):
                    if payload.get("last_error_code") == "unknown_outcome":        # the other run reclaims between our read and our update
                        db.rows["notification_deliveries"][0].update({"status": "failed", "last_error_code": "unknown_outcome",
                                                                      "claimed_at": NOON.isoformat()})
                    seen.append(q)
                    return original(payload)
                q.update = update
            return q
        db.table = table
        out = await run(db, ch)
        self.assertEqual(out["stuck"], 0)                                      # our conditional update on the old claimed_at found nothing
        self.assertEqual(db.rows["notification_deliveries"][0]["claimed_at"], NOON.isoformat())

    async def test_channel_off_suppresses_due_rows_so_the_sweep_goes_quiet(self):
        later = row(id="d2", send_after=(NOON + timedelta(hours=1)).isoformat())
        for env, channel in (({"NOTIFY_DB_KEYS": "1", "TELEGRAM_ENABLED": "0"}, fake.FakeChannel()),
                             (ON, None)):                                      # flag off, or on without a token (get_channel() is None)
            db = world(row(), later)
            with patch.dict(os.environ, env), patch("backend.channels.get_channel", return_value=None):
                out = await delivery.deliver_due(db=db, channel=channel, now=NOON)
            d1, d2 = db.rows["notification_deliveries"]
            self.assertEqual((d1["status"], d1["last_error_code"]), ("suppressed", "channel_off"), env)
            self.assertEqual(d2["status"], "pending", env)                    # not due yet: left alone
            self.assertEqual(out["suppressed"], 1)
            if channel is not None:
                self.assertEqual(channel.sent, [])

    async def test_a_storage_error_on_one_row_does_not_stop_the_others(self):
        db, ch = world(row(id="d1", nudge_id="missing"), row(id="d2")), fake.FakeChannel()
        out = await run(db, ch)
        self.assertEqual(ch.sent, [("4242", "Pick up the thesis this week.")])
        self.assertEqual(out["sent"], 1)


class InternalJobTests(unittest.TestCase):
    def test_deliver_is_an_allowlisted_internal_job(self):
        from backend.routers import internal
        self.assertIs(internal.JOBS["deliver"], delivery.run)


if __name__ == "__main__":
    unittest.main()
