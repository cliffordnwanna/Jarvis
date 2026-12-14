"""The Telegram inbox job (docs/PROACTIVE_PLAN.md, Stage 2): claims each stored message once, runs it through the same text turn as the
app, saves the exchange, replies under the privacy rule, and never processes a row twice. Offline: in-memory tables, a fake channel, a
fake agent runner (and one run through the real shared turn with the offline graph); no network."""
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from backend import telegram_inbox as inbox
from backend.channels import fake
from backend.tests.support import A, PERSON, Database, install_database, main, make_graph

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=timezone.utc)       # 10:30 in Lagos
ON = {"TELEGRAM_ENABLED": "1", "TELEGRAM_BOT_TOKEN": "123:synthetic", "TELEGRAM_INBOUND": "1", "JARVIS_APP_URL": "https://app.example.invalid"}


class Runner:
    """Stands in for the shared text turn: records calls, returns a fixed reply and tool list, or raises."""

    def __init__(self, reply="Your day is clear after 2pm.", tools=(), error=None):
        self.reply, self.tools, self.error, self.calls = reply, list(tools), error, []

    async def __call__(self, user_id, thread_id, text):
        self.calls.append((user_id, thread_id, text))
        if self.error:
            raise self.error
        return self.reply, self.tools


def never_sensitive():
    return AsyncMock(return_value=False)


class InboxCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
        self.db.unique = {"telegram_inbox": "update_id"}
        self.db.rows["users"] = [{"id": A, "timezone": "Africa/Lagos"}]
        self.db.rows["telegram_links"] = [{"user_id": A, "chat_id": "4242", "code_hash": None}]
        self.db.rows["telegram_inbox"] = []
        self.db.rows["conversations"] = []
        install_database(self, self.db)
        self.channel = fake.FakeChannel()
        self.enterContext(patch.dict(os.environ, ON))

    def add(self, update_id=1, text="what's on today?", **extra):
        row = {"update_id": update_id, "user_id": A, "text": text, "status": "pending", "attempts": 0, "claimed_at": None,
               "processed_at": None, "error_code": None, "conversation_id": None, "received_at": NOW.isoformat(), **extra}
        self.db.rows["telegram_inbox"].append(row)
        return row

    def row(self, update_id=1):
        return next(r for r in self.db.rows["telegram_inbox"] if r["update_id"] == update_id)

    async def run_job(self, runner=None, sensitive=None, now=NOW):
        return await inbox.process_inbox(db=self.db, channel=self.channel, now=now, runner=runner or Runner(),
                                         classify=sensitive or never_sensitive())


class InboxJobTests(InboxCase):
    async def test_a_message_is_answered_saved_and_its_text_cleared(self):
        self.add()
        runner = Runner()
        out = await self.run_job(runner)
        self.assertEqual(out["done"], 1)
        thread = inbox.conversation_for(A, NOW.astimezone(inbox.zone("Africa/Lagos")).date())
        self.assertEqual(runner.calls, [(A, thread, "what's on today?")])
        self.assertEqual(self.channel.sent, [("4242", "Your day is clear after 2pm.")])
        self.assertEqual(self.channel.typing, ["4242"])                              # "typing…" while the agent works
        row = self.row()
        self.assertEqual((row["status"], row["attempts"], row["error_code"], row["text"]), ("done", 1, None, None))
        self.assertEqual(row["conversation_id"], thread)
        self.assertIsNotNone(row["processed_at"])
        [conversation] = self.db.rows["conversations"]
        self.assertEqual((conversation["id"], conversation["user_id"], conversation["title"]), (thread, A, "Telegram · Mon 14 Dec"))

    def test_one_conversation_per_owner_per_local_day(self):
        day = datetime(2026, 12, 14).date()
        self.assertEqual(inbox.conversation_for(A, day), inbox.conversation_for(A, day))
        self.assertNotEqual(inbox.conversation_for(A, day), inbox.conversation_for(A, day + timedelta(days=1)))
        uuid.UUID(inbox.conversation_for(A, day))

    async def test_a_row_is_never_processed_twice(self):
        self.add()
        runner = Runner()
        await self.run_job(runner)
        await self.run_job(runner)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(len(self.channel.sent), 1)

    async def test_a_row_claimed_by_another_run_is_left_alone(self):
        self.add(status="processing", attempts=1, claimed_at=(NOW - timedelta(seconds=30)).isoformat())
        runner = Runner()
        out = await self.run_job(runner)
        self.assertEqual((runner.calls, self.channel.sent, out["done"]), ([], [], 0))
        self.assertEqual(self.row()["status"], "processing")

    async def test_a_stuck_row_fails_once_and_the_owner_is_asked_to_resend(self):
        self.add(status="processing", attempts=1, claimed_at=(NOW - timedelta(minutes=11)).isoformat())
        runner = Runner()
        out = await self.run_job(runner)
        self.assertEqual(out["stuck"], 1)
        self.assertEqual(runner.calls, [])                                           # never re-run: it may have replied already
        self.assertEqual(self.channel.sent, [("4242", inbox.LOST_TEXT)])
        row = self.row()
        self.assertEqual((row["status"], row["error_code"], row["text"]), ("failed", "unknown_outcome", None))
        await self.run_job(runner)
        self.assertEqual(len(self.channel.sent), 1)

    async def test_an_agent_failure_is_final_and_says_so(self):
        self.add()
        await self.run_job(Runner(error=RuntimeError("model down")))
        self.assertEqual(self.channel.sent, [("4242", inbox.FAILED_TEXT)])
        row = self.row()
        self.assertEqual((row["status"], row["error_code"], row["text"]), ("failed", "agent_failed", None))

    async def test_a_refused_send_is_recorded_by_code(self):
        self.add()
        self.channel.fail_with = "403"
        await self.run_job()
        row = self.row()
        self.assertEqual((row["status"], row["error_code"], row["text"]), ("failed", "send_403", None))

    async def test_an_unlinked_owner_gets_nothing(self):
        self.add()
        self.db.rows["telegram_links"][0]["chat_id"] = None
        runner = Runner()
        await self.run_job(runner)
        self.assertEqual((runner.calls, self.channel.sent), ([], []))
        self.assertEqual((self.row()["status"], self.row()["error_code"], self.row()["text"]), ("failed", "unlinked", None))

    async def test_with_inbound_off_open_rows_are_closed_so_the_sweep_goes_quiet(self):
        self.add()
        with patch.dict(os.environ, {"TELEGRAM_INBOUND": "0"}):
            out = await self.run_job()
        self.assertEqual(out["off"], 1)
        self.assertEqual((self.row()["status"], self.row()["error_code"], self.row()["text"]), ("failed", "inbound_off", None))
        self.assertEqual(self.channel.sent, [])

    async def test_app_only_markers_and_markdown_are_cleaned(self):
        self.add()
        await self.run_job(Runner(reply="**Done.** Timer set.\n__TIMER__:300:tea\n## Next"))
        self.assertEqual(self.channel.sent, [("4242", "Done. Timer set.\nNext\n\n(Timers run in the app.)")])

    async def test_an_empty_reply_is_a_failure_not_a_blank_message(self):
        self.add()
        await self.run_job(Runner(reply="  "))
        self.assertEqual(self.channel.sent, [("4242", inbox.FAILED_TEXT)])
        self.assertEqual(self.row()["error_code"], "empty_reply")


class PrivacyRuleTests(InboxCase):
    """TELEGRAM_PRIVACY=strict (the Stage 1 rule): replies about other people or money go out as a one-line pointer plus the app link."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"TELEGRAM_PRIVACY": "strict"}))

    async def reply_for(self, reply, tools=(), sensitive=None, people=None):
        if people is not None:
            self.db.rows["people"] = people
        self.add()
        await self.run_job(Runner(reply=reply, tools=tools), sensitive=sensitive)
        return self.channel.sent[-1][1]

    async def test_money_is_a_pointer(self):
        sent = await self.reply_for("Your rent of ₦450,000 is due Friday.")
        self.assertEqual(sent, inbox.pointer_text())
        self.assertNotIn("450", sent)

    async def test_a_name_from_the_people_store_is_a_pointer(self):
        people = [{"id": PERSON, "user_id": A, "name": "Adaeze Okafor"}]
        self.assertEqual(await self.reply_for("Adaeze's birthday is on Thursday.", people=people), inbox.pointer_text())

    async def test_people_and_email_tools_make_it_a_pointer(self):
        for tool in ("gmail_search", "gmail_read", "add_note_for_person", "update_person_tool", "add_person", "get_exchange_rate"):
            with self.subTest(tool=tool):
                self.channel.sent.clear()
                self.db.rows["telegram_inbox"].clear()
                self.assertEqual(await self.reply_for("Here is what I found.", tools=[tool]), inbox.pointer_text())

    async def test_the_checker_decides_the_rest_and_a_failed_check_is_a_pointer(self):
        self.assertEqual(await self.reply_for("You meet Tunde at 3.", sensitive=AsyncMock(return_value=True)), inbox.pointer_text())
        self.channel.sent.clear(); self.db.rows["telegram_inbox"].clear()
        self.assertEqual(await self.reply_for("Sunny, 31°C.", sensitive=AsyncMock(side_effect=RuntimeError("down"))), inbox.pointer_text())
        self.channel.sent.clear(); self.db.rows["telegram_inbox"].clear()
        self.assertEqual(await self.reply_for("Sunny, 31°C.", sensitive=AsyncMock(return_value=False)), "Sunny, 31°C.")

    async def test_the_pointer_is_one_line_with_the_app_link(self):
        text = inbox.pointer_text()
        self.assertEqual(text.count("\n"), 0)
        self.assertTrue(text.endswith("https://app.example.invalid"))

    def test_the_checker_prompt_fails_closed(self):
        self.assertTrue(inbox.parse_verdict("YES"))
        self.assertTrue(inbox.parse_verdict("maybe"))
        self.assertTrue(inbox.parse_verdict(""))
        self.assertFalse(inbox.parse_verdict("NO"))
        self.assertFalse(inbox.parse_verdict(" no. "))

    async def test_strict_sends_a_money_word_without_an_amount_as_a_pointer(self):
        self.assertEqual(await self.reply_for("Your rent is due on Friday."), inbox.pointer_text())

    async def test_the_checker_is_told_the_mode(self):
        check = AsyncMock(return_value=False)
        await self.reply_for("Sunny, 31°C.", sensitive=check)
        self.assertEqual(check.await_args.args, ("Sunny, 31°C.", "strict"))


class BalancedPrivacyTests(InboxCase):
    """TELEGRAM_PRIVACY=balanced (the default): the owner's own calendar, email senders and subjects, and reminders may be sent; money
    amounts and personal facts about other people still become a pointer."""

    def setUp(self):
        super().setUp()
        os.environ.pop("TELEGRAM_PRIVACY", None)                      # patch.dict restores it

    async def reply_for(self, reply, tools=(), sensitive=None, people=None):
        if people is not None:
            self.db.rows["people"] = people
        self.channel.sent.clear()
        self.db.rows["telegram_inbox"].clear()
        self.add()
        await self.run_job(Runner(reply=reply, tools=tools), sensitive=sensitive)
        return self.channel.sent[-1][1]

    def test_balanced_is_the_default_and_an_unknown_value_falls_back_to_it(self):
        self.assertEqual(inbox.privacy_mode(), "balanced")
        for value, want in (("strict", "strict"), (" STRICT ", "strict"), ("﻿balanced", "balanced"), ("loose", "balanced"), ("", "balanced")):
            with self.subTest(value=value), patch.dict(os.environ, {"TELEGRAM_PRIVACY": value}):
                self.assertEqual(inbox.privacy_mode(), want)

    async def test_own_calendar_with_attendee_names_is_sent_in_full(self):
        people = [{"id": PERSON, "user_id": A, "name": "Adaeze Okafor"}]
        reply = "Today: 10:00 Design review with Adaeze, 15:00 dentist."
        self.assertEqual(await self.reply_for(reply, tools=["get_calendar_events"], people=people), reply)

    async def test_email_senders_and_subjects_are_sent_but_an_email_body_is_a_pointer(self):
        reply = "3 new emails: Tunde (Q1 plan), GitHub (CI passed), Bank (statement ready)."
        self.assertEqual(await self.reply_for(reply, tools=["gmail_search"]), reply)
        self.assertEqual(await self.reply_for("Tunde says the plan moved.", tools=["gmail_read"]), inbox.pointer_text())

    async def test_reminders_are_sent_in_full(self):
        reply = "Reminder set for 6pm: call the plumber."
        self.assertEqual(await self.reply_for(reply, tools=["create_reminder"]), reply)

    async def test_a_money_amount_is_a_pointer_but_a_money_word_alone_is_not(self):
        for amount in ("Your rent of ₦450,000 is due Friday.", "That's about 300 dollars.", "Balance: NGN 12,000", "It costs $40."):
            with self.subTest(amount=amount):
                sent = await self.reply_for(amount)
                self.assertEqual(sent, inbox.pointer_text())
        self.assertEqual(await self.reply_for("Your rent is due on Friday."), "Your rent is due on Friday.")

    async def test_people_and_money_tools_are_still_a_pointer(self):
        for tool in ("gmail_read", "add_note_for_person", "update_person_tool", "add_person", "get_exchange_rate"):
            with self.subTest(tool=tool):
                self.assertEqual(await self.reply_for("Done.", tools=[tool]), inbox.pointer_text())

    async def test_the_checker_decides_personal_facts_and_fails_closed(self):
        self.assertEqual(await self.reply_for("Adaeze is in hospital.", sensitive=AsyncMock(return_value=True)), inbox.pointer_text())
        self.assertEqual(await self.reply_for("Sunny, 31°C.", sensitive=AsyncMock(side_effect=RuntimeError("down"))), inbox.pointer_text())
        check = AsyncMock(return_value=False)
        self.assertEqual(await self.reply_for("Sunny, 31°C.", sensitive=check), "Sunny, 31°C.")
        self.assertEqual(check.await_args.args, ("Sunny, 31°C.", "balanced"))

    def test_each_mode_has_its_own_checker_prompt(self):
        self.assertIn("calendar", inbox.CHECK_PROMPT_BALANCED)
        self.assertNotEqual(inbox.CHECK_PROMPT_STRICT, inbox.CHECK_PROMPT_BALANCED)


class ReplyCountTests(InboxCase):
    """Each sent reply is recorded as 'full' or 'pointer'; the job logs the day's counts (counts only, never text)."""

    async def test_reply_kind_is_recorded_and_the_daily_count_logged(self):
        self.add(1)
        self.add(2, text="and my balance?")
        replies = iter([("Sunny.", []), ("Your balance is ₦9,000.", [])])

        async def runner(user_id, thread_id, text):
            return next(replies)
        with self.assertLogs("backend.telegram_inbox", level="INFO") as logs:
            out = await self.run_job(runner)
        self.assertEqual((out["full"], out["pointer"]), (1, 1))
        self.assertEqual((self.row(1)["reply_kind"], self.row(2)["reply_kind"]), ("full", "pointer"))
        counts = [line for line in logs.output if "replies today" in line]
        self.assertTrue(counts[-1].endswith("replies today full=1 pointer=1 mode=balanced"), counts)
        for line in logs.output:
            self.assertNotIn("balance?", line)
            self.assertNotIn("9,000", line)
            self.assertNotIn("4242", line)

    async def test_failed_rows_have_no_reply_kind_and_yesterday_is_not_counted(self):
        self.add(1, status="done", attempts=1, text=None, processed_at=(NOW - timedelta(days=1)).isoformat(), reply_kind="full")
        self.add(2)
        self.channel.fail_with = "403"
        await self.run_job()
        self.assertIsNone(self.row(2).get("reply_kind"))
        self.assertEqual(inbox.daily_counts(self.db, NOW), {"full": 0, "pointer": 0})


class SharedTurnTests(unittest.IsolatedAsyncioTestCase):
    """The default runner is the app's own text turn (main.prepare_text_turn + main.text_turn_events): same graph, same persistence and
    memory policy. Run here with the offline graph that echoes the user's words."""

    async def asyncSetUp(self):
        self.db = Database()
        self.db.rows["conversations"] = []
        install_database(self, self.db)
        main.app.state.graph = make_graph()
        self.enterContext(patch.object(main, "cache_get", AsyncMock(return_value={"temporal": {"timezone": "UTC"}})))
        self.enterContext(patch.object(main, "get_user_profile", AsyncMock(return_value={})))
        self.enterContext(patch.object(main, "build_context", AsyncMock(return_value=SimpleNamespace(text="offline instructions"))))
        self.remember = self.enterContext(patch.object(main, "mem0_remember", AsyncMock(return_value={
            "status": "no_change", "stored_count": 0, "detail": "No new memory was confirmed."})))

    async def test_the_default_runner_uses_the_shared_turn_and_saves_the_exchange(self):
        thread = inbox.conversation_for(A, NOW.date())
        await inbox.ensure_telegram_conversation(thread, A, NOW.date())
        reply, tools = await inbox.run_shared_turn(A, thread, "synthetic telegram question")
        self.assertIn("synthetic telegram question", reply)                 # the offline graph echoes the user
        self.assertEqual(tools, [])
        saved = [(m["role"], m["content"], m["meta"]) for m in self.db.rows["messages"]]
        self.assertEqual([s[0] for s in saved], ["user", "assistant"])
        self.assertEqual(saved[0][2], {"source": "telegram"})
        self.assertEqual(self.remember.await_count, 1)                       # same memory write policy as the app
        self.assertEqual([m["role"] for m in self.remember.await_args.args[0]], ["user"])

    async def test_a_failed_turn_raises_instead_of_sending_half_an_answer(self):
        thread = inbox.conversation_for(A, NOW.date())
        await inbox.ensure_telegram_conversation(thread, A, NOW.date())

        async def broken(*args, **kwargs):
            raise RuntimeError("synthetic model failure")
            yield  # pragma: no cover
        with patch.object(main.app.state.graph, "astream", side_effect=broken):
            with self.assertRaises(inbox.TurnFailed):
                await inbox.run_shared_turn(A, thread, "hello")

    async def deep_turn(self, text, env):
        from backend.tests.test_research import web_script
        main.app.state.research_graph = None
        self.addCleanup(setattr, main.app.state, "research_graph", None)
        thread = inbox.conversation_for(A, NOW.date())
        await inbox.ensure_telegram_conversation(thread, A, NOW.date())
        with patch.dict(os.environ, env), patch("backend.research.deps.live", return_value=web_script().deps()):
            return await inbox.run_shared_turn(A, thread, text)

    async def test_a_research_question_goes_through_the_deep_router_like_the_app(self):
        reply, tools = await self.deep_turn("Research when Acme Robotics was founded and cite sources",
                                            {"JARVIS_RESEARCH": "1", "JARVIS_DEEP_AUTO": "1"})
        self.assertIn("founded in 1987 [1]", reply)
        self.assertEqual(tools, [inbox.DEEP_TOOL])
        saved = [(m["role"], (m.get("meta") or {}).get("source")) for m in self.db.rows["messages"]]
        self.assertEqual(saved, [("user", "telegram"), ("assistant", "telegram")])

    async def test_with_either_router_flag_off_it_stays_a_chat_turn(self):
        for env in ({"JARVIS_RESEARCH": "1", "JARVIS_DEEP_AUTO": ""}, {"JARVIS_RESEARCH": "", "JARVIS_DEEP_AUTO": "1"}):
            with self.subTest(env=env):
                self.db.rows["messages"] = []
                reply, tools = await self.deep_turn("Research when Acme Robotics was founded and cite sources", env)
                self.assertNotIn(inbox.DEEP_TOOL, tools)
                self.assertIn("Acme Robotics", reply)                          # the offline chat graph echoes the user

    async def test_a_reminder_stays_in_chat_with_the_router_on(self):
        _, tools = await self.deep_turn("Remind me to look up the latest news at 6pm", {"JARVIS_RESEARCH": "1", "JARVIS_DEEP_AUTO": "1"})
        self.assertNotIn(inbox.DEEP_TOOL, tools)

    async def test_the_daily_research_cap_message_is_the_reply(self):
        from backend.research import usage
        with patch.object(usage, "check", return_value="You've used today's research runs."):
            reply, tools = await self.deep_turn("Research when Acme Robotics was founded and cite sources",
                                                {"JARVIS_RESEARCH": "1", "JARVIS_DEEP_AUTO": "1"})
        self.assertEqual((reply, tools), ("You've used today's research runs.", []))


if __name__ == "__main__":
    unittest.main()
