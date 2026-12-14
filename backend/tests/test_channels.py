"""Outbound/inbound messaging channel (docs/PROACTIVE_PLAN.md, Stage 1): an interface with Telegram as the first implementation, a fake
for tests, and the linking flow (one-time code, 10 minutes, single use, rate-limited, constant-time compare; unknown chats ignored).
Offline: Telegram's API is an httpx.MockTransport, storage is the in-memory table store.
"""
import json
import logging
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx

from backend.channels import base, fake, linking, telegram, get_channel
from backend.tests.support import A, B, Database

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
TOKEN = "123456:SYNTHETIC-token-for-tests-only"


def update(chat_id, text, update_id=1, chat_type="private"):
    return {"update_id": update_id, "message": {"message_id": 7, "chat": {"id": chat_id, "type": chat_type}, "text": text}}


class InterfaceTests(unittest.TestCase):
    def test_flag_off_by_default_means_no_channel(self):
        with patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": TOKEN}, clear=False):
            os.environ.pop("TELEGRAM_ENABLED", None)
            self.assertIsNone(get_channel())
        with patch.dict(os.environ, {"TELEGRAM_ENABLED": "1", "TELEGRAM_BOT_TOKEN": ""}):
            self.assertIsNone(get_channel())                   # on without a token is still off
        with patch.dict(os.environ, {"TELEGRAM_ENABLED": "1", "TELEGRAM_BOT_TOKEN": TOKEN}):
            self.assertIsInstance(get_channel(), telegram.TelegramChannel)

    def test_telegram_and_the_fake_implement_the_same_interface(self):
        for cls in (telegram.TelegramChannel, fake.FakeChannel):
            self.assertTrue(issubclass(cls, base.Channel))
            for method in ("send", "receive", "link_user"):
                self.assertTrue(callable(getattr(cls, method)), (cls, method))

    def test_the_interface_does_not_mention_telegram(self):
        import inspect
        for module in (base, linking):
            self.assertNotIn("telegram", inspect.getsource(module).lower().replace("telegram_links", ""), module.__name__)


class TelegramClientTests(unittest.IsolatedAsyncioTestCase):
    def channel(self, handler):
        return telegram.TelegramChannel(token=TOKEN, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async def test_send_posts_the_text_to_the_chat(self):
        seen = []

        def handler(request):
            seen.append((request.url.path, json.loads(request.content)))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        result = await self.channel(handler).send("4242", "Ada's birthday is today.")
        self.assertEqual(result, base.SendResult(ok=True, error_code=None))
        path, body = seen[0]
        self.assertTrue(path.endswith("/sendMessage"))
        self.assertEqual((body["chat_id"], body["text"], body["disable_web_page_preview"]), (4242, "Ada's birthday is today.", True))

    async def test_a_refusal_records_the_error_code_only(self):
        handler = lambda request: httpx.Response(403, json={"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"})
        result = await self.channel(handler).send("4242", "x")
        self.assertEqual(result, base.SendResult(ok=False, error_code="403"))

    async def test_a_network_error_is_a_result_not_an_exception(self):
        def handler(request):
            raise httpx.ConnectError("synthetic")
        result = await self.channel(handler).send("4242", "x")
        self.assertEqual((result.ok, result.error_code), (False, "ConnectError"))

    async def test_long_text_is_cut_to_telegrams_limit(self):
        seen = []
        handler = lambda request: seen.append(json.loads(request.content)) or httpx.Response(200, json={"ok": True})
        await self.channel(handler).send("1", "x" * 5000)
        self.assertEqual(len(seen[0]["text"]), 4096)

    async def test_the_bot_token_never_reaches_the_logs(self):
        handler = lambda request: httpx.Response(200, json={"ok": True})
        with self.assertLogs(level="DEBUG") as logs:
            logging.getLogger("httpx").info("HTTP Request: POST https://api.telegram.org/bot%s/sendMessage \"HTTP/1.1 200 OK\"", TOKEN)
            logging.getLogger("backend.channels").debug("probe")
            await self.channel(handler).send("1", "x")
        self.assertNotIn(TOKEN, "\n".join(logs.output))

    def test_receive_reads_private_text_voice_and_photo_messages_only(self):
        ch = telegram.TelegramChannel(token=TOKEN)
        self.assertEqual(ch.receive(update(4242, "hello", update_id=9)), base.Inbound(update_id=9, address="4242", text="hello"))
        self.assertIsNone(ch.receive(update(4242, "hello", chat_type="group")))
        self.assertIsNone(ch.receive({"update_id": 3, "edited_message": {}}))
        self.assertIsNone(ch.receive({"nonsense": True}))
        self.assertIsNone(ch.receive({"update_id": 4, "message": {"chat": {"id": 1, "type": "private"}}}))   # nothing we handle
        private = lambda **m: {"update_id": 5, "message": {"chat": {"id": 1, "type": "private"}, **m}}
        for msg in ({"voice": {"file_id": "f"}}, {"audio": {"file_id": "f"}}, {"video_note": {"file_id": "f"}}):
            self.assertEqual(ch.receive(private(**msg)), base.Inbound(5, "1", "", "voice"), msg)
        for msg in ({"photo": [{"file_id": "f"}], "caption": "look"}, {"document": {"file_id": "f", "mime_type": "image/png"}}):
            self.assertEqual(ch.receive(private(**msg)), base.Inbound(5, "1", "", "photo"), msg)
        for msg in ({"document": {"file_id": "f", "mime_type": "application/pdf"}}, {"sticker": {"file_id": "f"}}):
            self.assertIsNone(ch.receive(private(**msg)), msg)
        group_voice = {"update_id": 6, "message": {"chat": {"id": 1, "type": "group"}, "voice": {"file_id": "f"}}}
        self.assertIsNone(ch.receive(group_voice))


class CheckedDatabase(Database):
    """The in-memory store plus migration 010's CHECK constraints on telegram_links, enforced per statement like Postgres does, and a
    record of every write (operation, values, filters) so tests can show the exact statement the code sends."""

    def __init__(self):
        super().__init__()
        self.statements = []
        self.before_update = None          # one-shot hook: another instance writing between our read and our update

    def table(self, name):
        return CheckedQuery(self, name)


def violates_010(row):
    attempts = row.get("code_attempts", 0)
    if not 0 <= attempts <= 5:
        return "code_attempts between 0 and 5"
    if (row.get("code_hash") is None) != (row.get("code_expires_at") is None):
        return "telegram_links_code_pair"
    if row.get("code_hash") is not None and attempts >= 5:
        return "telegram_links_code_spent"
    if (row.get("chat_id") is None) != (row.get("linked_at") is None):
        return "telegram_links_linked_pair"
    return None


class CheckedQuery(__import__("backend.tests.support", fromlist=["Query"]).Query):
    def __init__(self, db, table):
        super().__init__(db, table)
        self.where = []

    def eq(self, key, value):
        self.where.append(f"{key} = {value!r}")
        return super().eq(key, value)

    @property
    def not_(self):
        query = self

        class Not:
            def is_(self, key, value):
                query.where.append(f"{key} is not null")
                query.filters.append(lambda row: row.get(key) is not None)
                return query
        return Not()

    def execute(self):
        if self.table == "telegram_links" and self.operation in ("insert", "update"):
            if self.operation == "update" and self.db.before_update:
                hook, self.db.before_update = self.db.before_update, None
                hook()
            rows = self.db.rows.setdefault(self.table, [])
            targets = [{**r, **self.payload} for r in rows if all(f(r) for f in self.filters)] if self.operation == "update" else [self.payload]
            for target in targets:
                broken = violates_010(target)
                if broken:
                    from postgrest.exceptions import APIError
                    raise APIError({"code": "23514", "message": f"violates check constraint {broken}"})
            self.db.statements.append((self.operation, dict(self.payload), list(self.where)))
        return super().execute()


class LinkingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = CheckedDatabase()
        self.db.rows["telegram_links"] = []
        self.limits = linking.Limits()
        self.channel = fake.FakeChannel()

    def issue(self, user=A, ip="198.51.100.7", now=NOW):
        return linking.issue_code(user, ip, db=self.db, table=self.channel.link_table, now=now, limits=self.limits)

    async def inbound(self, chat, text, now=NOW):
        return await linking.handle_inbound(self.channel, update(chat, text), db=self.db, now=now, limits=self.limits)

    async def test_code_links_the_chat_and_only_a_hash_is_stored(self):
        code = self.issue()
        self.assertRegex(code, r"^[A-HJ-NP-Z2-9]{8}$")
        self.assertNotIn(code, json.dumps(self.db.rows["telegram_links"]))
        result = await self.inbound(4242, f"/start {code}")
        self.assertEqual(result.outcome, "linked")
        self.assertEqual(result.user_id, A)
        [row] = self.db.rows["telegram_links"]
        self.assertEqual((row["chat_id"], row["code_hash"]), ("4242", None))
        self.assertEqual(self.channel.sent, [("4242", linking.LINKED_TEXT)])
        self.assertEqual(linking.linked_user("4242", db=self.db, table=self.channel.link_table), A)

    async def test_code_is_accepted_without_start_and_in_lower_case(self):
        code = self.issue()
        self.assertEqual((await self.inbound(4242, f"  {code.lower()} ")).outcome, "linked")

    async def test_a_code_works_once(self):
        code = self.issue()
        await self.inbound(4242, code)
        self.assertEqual((await self.inbound(5555, code)).outcome, "ignored")
        self.assertEqual(linking.linked_user("5555", db=self.db, table=self.channel.link_table), None)

    async def test_a_code_expires_after_10_minutes(self):
        code = self.issue()
        self.assertEqual((await self.inbound(4242, code, now=NOW + timedelta(minutes=10, seconds=1))).outcome, "ignored")
        code = self.issue(now=NOW)
        self.assertEqual((await self.inbound(4242, code, now=NOW + timedelta(minutes=9, seconds=59))).outcome, "linked")

    async def test_a_new_code_replaces_the_old_one(self):
        old = self.issue()
        new = self.issue()
        self.assertEqual((await self.inbound(4242, old)).outcome, "ignored")
        self.assertEqual((await self.inbound(4242, new)).outcome, "linked")

    async def test_unknown_chat_is_ignored_and_gets_no_reply(self):
        self.issue()
        for text in ("hello", "/start WRONGCOD", "what's on my calendar?", "/help", "/startABCDEFGH"):
            result = await self.inbound(9999, text)
            self.assertEqual(result.outcome, "ignored", text)
        self.assertEqual(self.channel.sent, [])
        self.assertTrue(all(row["chat_id"] is None for row in self.db.rows["telegram_links"]))

    async def test_non_code_text_counts_no_attempt(self):
        self.issue()
        for text in ("hello", "what's on my calendar?", "/help"):
            await self.inbound(9999, text)
        self.assertEqual(self.db.rows["telegram_links"][0]["code_attempts"], 0)

    async def test_a_wrong_code_counts_an_attempt(self):
        self.issue()
        for text in ("/start WRONGCOD", "WRONGCOD"):
            self.assertEqual((await self.inbound(9999, text)).outcome, "ignored")
        self.assertEqual(self.db.rows["telegram_links"][0]["code_attempts"], 2)

    async def test_bare_start_gets_one_hint_per_chat_per_hour_and_stores_nothing(self):
        self.issue()
        before = json.dumps(self.db.rows["telegram_links"], sort_keys=True, default=str)
        result = await self.inbound(9999, "/start")
        self.assertEqual(result.outcome, "start_hint")
        self.assertEqual(self.channel.sent, [("9999", self.channel.start_hint_text)])
        for text in ("/start", " /START ", "/start@jarvis_test_bot"):               # the same chat within the hour: silent
            self.assertEqual((await self.inbound(9999, text, now=NOW + timedelta(minutes=59))).outcome, "ignored", text)
        self.assertEqual(len(self.channel.sent), 1)
        self.assertEqual((await self.inbound(8888, "/start")).outcome, "start_hint")  # another chat gets its own
        self.assertEqual((await self.inbound(9999, "/start", now=NOW + timedelta(hours=1, seconds=1))).outcome, "start_hint")
        self.assertEqual(len(self.channel.sent), 3)
        self.assertEqual(json.dumps(self.db.rows["telegram_links"], sort_keys=True, default=str), before)   # nothing stored
        self.assertEqual(self.db.rows["telegram_links"][0]["code_attempts"], 0)

    def test_a_token_stored_with_a_byte_order_mark_is_used_without_it(self):
        from backend.channels import get_channel
        with patch.dict(os.environ, {"TELEGRAM_ENABLED": "﻿1", "TELEGRAM_BOT_TOKEN": "﻿123:abc"}):
            self.assertEqual(get_channel()._token, "123:abc")
        self.assertEqual(telegram.TelegramChannel(token="﻿123:abc ")._token, "123:abc")

    def test_the_telegram_hint_is_the_agreed_wording(self):
        self.assertEqual(telegram.TelegramChannel(token="1:x").start_hint_text,
                         "Send the code shown in JARVIS Settings → Notifications → Telegram.")

    async def test_a_channel_without_a_hint_stays_silent_on_bare_start(self):
        self.channel.start_hint_text = None
        self.assertEqual((await self.inbound(9999, "/start")).outcome, "ignored")
        self.assertEqual(self.channel.sent, [])

    async def test_bare_start_hints_are_capped_overall(self):
        for chat in range(linking.START_HINT_OVERALL + 3):
            await self.inbound(10_000 + chat, "/start")
        self.assertEqual(len(self.channel.sent), linking.START_HINT_OVERALL)

    async def test_bare_start_from_a_linked_chat_is_a_message_not_a_hint(self):
        await self.inbound(4242, self.issue())
        self.assertEqual((await self.inbound(4242, "/start")).outcome, "message")
        self.assertEqual(self.channel.sent, [("4242", linking.LINKED_TEXT)])

    async def test_a_linked_chat_is_recognised_for_stage_2(self):
        await self.inbound(4242, self.issue())
        result = await self.inbound(4242, "what's on today?")
        self.assertEqual((result.outcome, result.user_id, result.inbound.text), ("message", A, "what's on today?"))

    async def test_a_chat_linked_to_one_owner_cannot_be_taken_by_another(self):
        await self.inbound(4242, self.issue(user=A))
        code_b = self.issue(user=B, ip="203.0.113.9")
        self.assertEqual((await self.inbound(4242, code_b)).outcome, "message")      # A's chat stays A's
        self.assertEqual(linking.linked_user("4242", db=self.db, table=self.channel.link_table), A)

    def test_issuing_is_rate_limited_per_user_and_per_ip(self):
        for _ in range(linking.ISSUE_PER_USER):
            self.issue(ip="198.51.100.7")
        with self.assertRaises(linking.RateLimited):
            self.issue(ip="198.51.100.99")                                       # same user, other IP
        for n in range(linking.ISSUE_PER_IP - linking.ISSUE_PER_USER):
            linking.issue_code(f"11111111-0000-4000-8000-{n:012d}", "198.51.100.7", db=self.db, table="telegram_links", now=NOW, limits=self.limits)
        with self.assertRaises(linking.RateLimited):
            self.issue(user=B, ip="198.51.100.7")                                # other user, same IP
        self.issue(user=B, ip="203.0.113.9", now=NOW + linking.WINDOW + timedelta(seconds=1))   # the window passes

    async def test_wrong_codes_are_rate_limited_per_chat(self):
        self.issue()
        for _ in range(linking.REDEEM_PER_CHAT):
            await self.inbound(9999, "AAAAAAAA")
        code = self.issue()                                                     # the old code is spent (see below); a fresh one
        self.assertEqual((await self.inbound(9999, code)).outcome, "ignored")    # this chat is over its limit, even with the right code
        self.assertEqual((await self.inbound(4242, code)).outcome, "linked")     # another chat is unaffected

    async def test_five_wrong_attempts_void_the_code_in_the_database(self):
        code = self.issue()
        for n in range(1, 5):
            await self.inbound(9000 + n, "AAAAAAAA")                             # different chats: the in-process limit never trips
            self.assertEqual(self.db.rows["telegram_links"][0]["code_attempts"], n)
        await self.inbound(9005, "AAAAAAAA")
        [row] = self.db.rows["telegram_links"]
        self.assertEqual((row["code_attempts"], row["code_hash"], row["code_expires_at"]), (5, None, None))
        self.assertEqual((await self.inbound(4242, code)).outcome, "ignored")    # the right code no longer works
        self.issue()
        self.assertEqual(self.db.rows["telegram_links"][0]["code_attempts"], 0)  # a new code starts again at 0

    async def test_a_wrong_attempt_is_one_conditional_update_and_the_fifth_voids_the_code_in_it(self):
        self.issue()
        for _ in range(5):
            self.db.statements.clear()
            await self.inbound(9999, "AAAAAAAA", now=NOW)
            self.limits = linking.Limits()                               # keep the in-process limiter out of the way
        [(operation, values, where)] = self.db.statements                # exactly one write for the 5th wrong attempt
        self.assertEqual(operation, "update")
        self.assertEqual({k: values[k] for k in ("code_attempts", "code_hash", "code_expires_at")}, {"code_attempts": 5, "code_hash": None, "code_expires_at": None})
        self.assertEqual(where, [f"user_id = {A!r}", "code_attempts = 4", "code_hash is not null"])

    async def test_attempts_below_five_leave_the_code_pending(self):
        self.issue()
        await self.inbound(9999, "AAAAAAAA")
        [(operation, values, where)] = [s for s in self.db.statements if s[0] == "update"]
        self.assertEqual(values["code_attempts"], 1)
        self.assertNotIn("code_hash", values)                            # the hash is not touched until the 5th
        self.assertEqual(where, [f"user_id = {A!r}", "code_attempts = 0", "code_hash is not null"])

    def test_issuing_writes_attempts_zero_with_the_new_hash(self):
        self.issue()
        insert = self.db.statements[-1]
        self.assertEqual((insert[0], insert[1]["code_attempts"]), ("insert", 0))
        self.db.rows["telegram_links"][0]["code_attempts"] = 4
        self.issue()
        update = self.db.statements[-1]
        self.assertEqual((update[0], update[1]["code_attempts"], update[2]), ("update", 0, [f"user_id = {A!r}"]))
        self.assertRegex(update[1]["code_hash"], r"^[0-9a-f]{64}$")

    async def test_a_concurrent_wrong_attempt_is_not_lost(self):
        # Another instance counts a wrong attempt between our read (attempts=3) and our write: our "where attempts = 3" matches nothing,
        # we re-read 4 and write 5 in one statement, voiding the code. Never a lost increment, never a CHECK violation.
        self.issue()
        self.db.rows["telegram_links"][0]["code_attempts"] = 3

        def other_instance():
            self.db.rows["telegram_links"][0]["code_attempts"] = 4
        self.db.before_update = other_instance
        await self.inbound(9999, "AAAAAAAA")
        [row] = self.db.rows["telegram_links"]
        self.assertEqual((row["code_attempts"], row["code_hash"]), (5, None))

    def test_the_fake_enforces_the_010_checks(self):
        from postgrest.exceptions import APIError
        self.issue()
        with self.assertRaises(APIError):
            self.db.table("telegram_links").update({"code_attempts": 5}).eq("user_id", A).execute()   # hash still set at 5

    async def test_codes_are_compared_in_constant_time(self):
        code = self.issue()
        with patch.object(linking.hmac, "compare_digest", wraps=linking.hmac.compare_digest) as compare:
            await self.inbound(4242, code)
        self.assertTrue(compare.called)

    async def test_unlink_forgets_the_chat(self):
        await self.inbound(4242, self.issue())
        linking.unlink(A, db=self.db, table=self.channel.link_table)
        self.assertIsNone(linking.linked_user("4242", db=self.db, table=self.channel.link_table))


if __name__ == "__main__":
    unittest.main()
