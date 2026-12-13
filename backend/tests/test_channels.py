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

    def test_receive_reads_private_text_messages_only(self):
        ch = telegram.TelegramChannel(token=TOKEN)
        self.assertEqual(ch.receive(update(4242, "hello", update_id=9)), base.Inbound(update_id=9, address="4242", text="hello"))
        self.assertIsNone(ch.receive(update(4242, "hello", chat_type="group")))
        self.assertIsNone(ch.receive({"update_id": 3, "edited_message": {}}))
        self.assertIsNone(ch.receive({"nonsense": True}))
        self.assertIsNone(ch.receive({"update_id": 4, "message": {"chat": {"id": 1, "type": "private"}}}))   # no text (voice notes: Stage 2)


class LinkingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database()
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
        for text in ("hello", "/start", "/start WRONGCOD", "what's on my calendar?"):
            result = await self.inbound(9999, text)
            self.assertEqual(result.outcome, "ignored", text)
        self.assertEqual(self.channel.sent, [])
        self.assertTrue(all(row["chat_id"] is None for row in self.db.rows["telegram_links"]))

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
