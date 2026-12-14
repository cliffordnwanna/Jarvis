"""/telegram routes (docs/PROACTIVE_PLAN.md, Stage 1): Settings creates a link code, shows the link, unlinks; the public webhook accepts
only Telegram's secret-token header (constant-time compare), hands every text message to linking (a code with or without "/start",
one hint for a bare "/start"), and always answers 200.
Offline: in-memory tables, the ASGI app, a fake channel; no network."""
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import httpx

from backend.auth import get_current_user
from backend.channels import fake, linking
from backend.middleware import rate_limit
from backend.routers import telegram as telegram_routes
from backend.tests.support import A, Database, install_database, main

SECRET = "w" * 32
ON = {"TELEGRAM_ENABLED": "1", "TELEGRAM_BOT_TOKEN": "123:synthetic", "TELEGRAM_BOT_USERNAME": "jarvis_test_bot",
      "TELEGRAM_WEBHOOK_SECRET": SECRET, "NOTIFY_DB_KEYS": "1"}


def update(chat_id, text, update_id=1):
    return {"update_id": update_id, "message": {"message_id": 1, "chat": {"id": chat_id, "type": "private"}, "text": text}}


class TelegramRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()
        self.db.rows["telegram_links"] = []
        install_database(self, self.db)
        self.channel = fake.FakeChannel()
        self.enterContext(patch.object(telegram_routes, "get_channel", lambda: self.channel if os.getenv("TELEGRAM_ENABLED") == "1" else None))
        self.enterContext(patch.object(linking, "LIMITS", linking.Limits()))
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)

    async def hook(self, body, secret=SECRET):
        headers = {"X-Telegram-Bot-Api-Secret-Token": secret} if secret is not None else {}
        return await self.client.post("/telegram/webhook", json=body, headers=headers)

    async def test_settings_endpoints_are_404_while_telegram_is_off(self):
        with patch.dict(os.environ, {"TELEGRAM_ENABLED": "0"}):
            for method in ("GET", "POST", "DELETE"):
                self.assertEqual((await self.client.request(method, "/telegram/link")).status_code, 404, method)

    async def test_create_a_code_then_link_through_the_webhook(self):
        with patch.dict(os.environ, ON):
            status = (await self.client.get("/telegram/link")).json()
            self.assertEqual(status, {"linked": False, "linked_at": None, "bot_username": "jarvis_test_bot"})
            r = await self.client.post("/telegram/link")
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertRegex(body["code"], r"^[A-HJ-NP-Z2-9]{8}$")
            self.assertEqual(body["deep_link"], f"https://t.me/jarvis_test_bot?start={body['code']}")
            self.assertEqual(body["bot_username"], "jarvis_test_bot")
            self.assertGreater(datetime.fromisoformat(body["expires_at"]), datetime.now(timezone.utc))
            self.assertEqual((await self.hook(update(4242, f"/start {body['code']}"))).status_code, 200)
            self.assertEqual(self.channel.sent, [("4242", linking.LINKED_TEXT)])
            status = (await self.client.get("/telegram/link")).json()
            self.assertTrue(status["linked"])
            self.assertIsNotNone(status["linked_at"])
            self.assertNotIn("4242", str(status))                  # the chat id never goes back to the browser

    async def test_unlink(self):
        with patch.dict(os.environ, ON):
            code = (await self.client.post("/telegram/link")).json()["code"]
            await self.hook(update(4242, f"/start {code}"))
            self.assertEqual((await self.client.delete("/telegram/link")).json(), {"status": "unlinked"})
            self.assertFalse((await self.client.get("/telegram/link")).json()["linked"])

    async def test_code_creation_is_rate_limited(self):
        with patch.dict(os.environ, ON):
            for _ in range(linking.ISSUE_PER_USER):
                self.assertEqual((await self.client.post("/telegram/link")).status_code, 200)
            self.assertEqual((await self.client.post("/telegram/link")).status_code, 429)

    async def test_webhook_without_the_right_secret_does_nothing_and_says_200(self):
        with patch.dict(os.environ, ON):
            code = (await self.client.post("/telegram/link")).json()["code"]
            for secret in (None, "", "wrong", SECRET[:-1] + "x"):
                r = await self.hook(update(4242, f"/start {code}"), secret=secret)
                self.assertEqual(r.status_code, 200, secret)
            self.assertEqual(self.channel.sent, [])
            self.assertTrue(all(row["chat_id"] is None for row in self.db.rows["telegram_links"]))

    async def test_webhook_secret_is_compared_in_constant_time(self):
        with patch.dict(os.environ, ON), patch.object(telegram_routes.hmac, "compare_digest", wraps=telegram_routes.hmac.compare_digest) as compare:
            await self.hook(update(4242, "/start AAAAAAAA"))
        self.assertTrue(compare.called)

    async def test_a_short_or_missing_server_secret_disables_the_webhook(self):
        with patch.dict(os.environ, {**ON, "TELEGRAM_WEBHOOK_SECRET": "short"}):
            code = (await self.client.post("/telegram/link")).json()["code"]
            await self.hook(update(4242, f"/start {code}"), secret="short")
        self.assertEqual(self.channel.sent, [])

    async def test_values_stored_with_a_byte_order_mark_still_work(self):
        # What production had: every TELEGRAM_* value set by setup-telegram.ps1 began with U+FEFF.
        bom = {"TELEGRAM_WEBHOOK_SECRET": "﻿" + SECRET, "TELEGRAM_BOT_USERNAME": "﻿jarvis_test_bot"}
        with patch.dict(os.environ, {**ON, **bom}):
            body = (await self.client.post("/telegram/link")).json()
            self.assertEqual(body["deep_link"], f"https://t.me/jarvis_test_bot?start={body['code']}")
            await self.hook(update(4242, body["code"]), secret=SECRET)     # Telegram sends the secret without the mark
            self.assertTrue((await self.client.get("/telegram/link")).json()["linked"])

    def test_env_value_strips_the_mark_and_whitespace_only(self):
        from backend.channels import env_value
        for stored in ("﻿abc", " ﻿abc\r\n", "abc"):
            with patch.dict(os.environ, {"X_TEST_VALUE": stored}):
                self.assertEqual(env_value("X_TEST_VALUE"), "abc", repr(stored))
        with patch.dict(os.environ, {"X_TEST_VALUE": "a﻿b"}):
            self.assertEqual(env_value("X_TEST_VALUE"), "a﻿b")              # only a leading mark is removed

    async def test_a_bare_code_links_through_the_webhook(self):
        with patch.dict(os.environ, ON):
            code = (await self.client.post("/telegram/link")).json()["code"]
            self.assertEqual((await self.hook(update(4242, code))).status_code, 200)       # what the Settings text tells people to send
            self.assertEqual(self.channel.sent, [("4242", linking.LINKED_TEXT)])
            self.assertTrue((await self.client.get("/telegram/link")).json()["linked"])

    async def test_bare_start_gets_one_hint_and_other_text_is_ignored(self):
        with patch.dict(os.environ, ON):
            code = (await self.client.post("/telegram/link")).json()["code"]
            for text in ("hello", "/help", "what's on today?"):
                self.assertEqual((await self.hook(update(9999, text))).status_code, 200)
            self.assertEqual(self.channel.sent, [])                  # unlinked chats get no reply
            self.assertEqual(self.db.rows["telegram_links"][0]["code_attempts"], 0)
            for _ in range(3):
                self.assertEqual((await self.hook(update(9999, "/start"))).status_code, 200)
            self.assertEqual(self.channel.sent, [("9999", self.channel.start_hint_text)])     # once, not three times
            self.assertEqual((await self.hook(update(9999, "WRONGCOD"))).status_code, 200)
            self.assertEqual(self.db.rows["telegram_links"][0]["code_attempts"], 1)    # a wrong code still counts
            await self.hook(update(4242, f"/start {code}"))
            self.assertEqual(self.channel.sent[-1], ("4242", linking.LINKED_TEXT))
            sent = len(self.channel.sent)
            await self.hook(update(4242, "what's on today?"))       # a linked chat's messages wait for Stage 2
            self.assertEqual(len(self.channel.sent), sent)

    async def test_the_webhook_logs_no_message_text(self):
        with patch.dict(os.environ, ON), self.assertLogs("backend", level="DEBUG") as logs:
            code = (await self.client.post("/telegram/link")).json()["code"]
            await self.hook(update(9999, "secret words here"))
            await self.hook(update(9999, "/start"))
            await self.hook(update(4242, code))
            telegram_routes.logger.debug("end")                     # assertLogs needs one record
        joined = "\n".join(logs.output)
        for leak in ("secret words", code, "9999", "4242"):
            self.assertNotIn(leak, joined)

    async def _linked(self):
        code = (await self.client.post("/telegram/link")).json()["code"]
        await self.hook(update(4242, code))
        self.channel.sent.clear()

    async def test_inbound_on_stores_a_linked_chats_message_and_does_nothing_else(self):
        self.db.unique = {"telegram_inbox": "update_id"}
        with patch.dict(os.environ, {**ON, "TELEGRAM_INBOUND": "1"}):
            await self._linked()
            r = await self.hook(update(4242, "what's on my calendar today?", update_id=77))
            self.assertEqual((r.status_code, r.json()), (200, {"ok": True}))
        [row] = self.db.rows["telegram_inbox"]
        self.assertEqual({k: row[k] for k in ("update_id", "user_id", "text", "status")},
                         {"update_id": 77, "user_id": A, "text": "what's on my calendar today?", "status": "pending"})
        self.assertNotIn("4242", str(row))                                    # no chat id in the inbox
        self.assertEqual(self.channel.sent, [])                               # the reply comes from the job, never this request

    async def test_telegram_retries_of_one_update_store_one_row(self):
        self.db.unique = {"telegram_inbox": "update_id"}
        with patch.dict(os.environ, {**ON, "TELEGRAM_INBOUND": "1"}):
            await self._linked()
            for _ in range(3):
                self.assertEqual((await self.hook(update(4242, "hello", update_id=78))).status_code, 200)
        self.assertEqual(len(self.db.rows["telegram_inbox"]), 1)

    async def test_nothing_is_stored_while_inbound_is_off_or_for_an_unlinked_chat(self):
        self.db.unique = {"telegram_inbox": "update_id"}
        with patch.dict(os.environ, ON):                                     # TELEGRAM_INBOUND unset = off
            await self._linked()
            await self.hook(update(4242, "hello", update_id=79))
        with patch.dict(os.environ, {**ON, "TELEGRAM_INBOUND": "1"}):
            await self.hook(update(9999, "hello from a stranger", update_id=80))
        self.assertEqual(self.db.rows.get("telegram_inbox", []), [])

    async def test_a_storage_failure_asks_telegram_to_retry(self):
        with patch.dict(os.environ, {**ON, "TELEGRAM_INBOUND": "1"}):
            await self._linked()
            original = self.db.table

            def failing(name):
                if name == "telegram_inbox":
                    raise RuntimeError("synthetic storage failure")
                return original(name)
            with patch.object(self.db, "table", failing):
                r = await self.hook(update(4242, "hello", update_id=81))
        self.assertEqual(r.status_code, 503)                                  # Telegram retries; the update_id key makes a retry safe

    async def test_every_drop_logs_a_reason_code_and_no_text(self):
        self.db.unique = {"telegram_inbox": "update_id"}
        with patch.dict(os.environ, {**ON, "TELEGRAM_INBOUND": "1"}), self.assertLogs("backend.routers.telegram", level="INFO") as logs:
            await self._linked()
            await self.hook(update(4242, "private words", update_id=90), secret="wrong")
            await self.client.post("/telegram/webhook", content=b"nope", headers={"X-Telegram-Bot-Api-Secret-Token": SECRET, "content-type": "application/json"})
            await self.hook({"update_id": 91, "edited_message": {"chat": {"id": 4242, "type": "private"}, "text": "private words"}})
            await self.hook(update(9999, "private words", update_id=92))
            await self.hook(update(4242, "private words", update_id=93))
            await self.hook(update(4242, "private words", update_id=93))
        joined = "\n".join(logs.output)
        for reason in ("bad_secret", "bad_json", "not_text", "unlinked", "duplicate"):
            self.assertIn(f"reason={reason}", joined)
        self.assertIn("[telegram] inbox stored", joined)
        for leak in ("private words", "4242", "9999"):
            self.assertNotIn(leak, joined)

    async def test_a_voice_note_or_photo_from_the_linked_chat_gets_one_not_yet_reply(self):
        from backend.telegram_inbox import MEDIA_TEXT
        self.db.unique = {"telegram_inbox": "update_id"}
        voice = {"update_id": 95, "message": {"chat": {"id": 4242, "type": "private"}, "voice": {"file_id": "synthetic", "duration": 3}}}
        photo = {"update_id": 96, "message": {"chat": {"id": 4242, "type": "private"}, "photo": [{"file_id": "synthetic"}], "caption": "x"}}
        with patch.dict(os.environ, {**ON, "TELEGRAM_INBOUND": "1"}), self.assertLogs("backend.routers.telegram", level="INFO") as logs:
            await self._linked()
            for body in (voice, photo):
                r = await self.hook(body)
                self.assertEqual((r.status_code, r.json()), (200, {"ok": True}))
        self.assertEqual(self.channel.sent, [("4242", MEDIA_TEXT), ("4242", MEDIA_TEXT)])
        self.assertEqual(self.db.rows.get("telegram_inbox", []), [])          # nothing stored, the file is never fetched
        joined = "\n".join(logs.output)
        self.assertIn("media reply kind=voice sent=1", joined)
        self.assertIn("media reply kind=photo sent=1", joined)
        self.assertNotIn("4242", joined)
        self.assertEqual(MEDIA_TEXT, "I can't read voice notes or photos on Telegram yet; that's coming soon. Type it, or use the app.")

    async def test_media_from_an_unknown_chat_or_with_inbound_off_gets_no_reply(self):
        voice = lambda chat, uid: {"update_id": uid, "message": {"chat": {"id": chat, "type": "private"}, "voice": {"file_id": "synthetic"}}}
        with patch.dict(os.environ, {**ON, "TELEGRAM_INBOUND": "1"}), self.assertLogs("backend.routers.telegram", level="INFO") as logs:
            await self._linked()
            await self.hook(voice(9999, 97))
        self.assertEqual(self.channel.sent, [])
        self.assertIn("reason=unlinked", "\n".join(logs.output))
        with patch.dict(os.environ, ON), self.assertLogs("backend.routers.telegram", level="INFO") as logs:
            await self.hook(voice(4242, 98))
        self.assertEqual(self.channel.sent, [])
        self.assertIn("reason=inbound_off", "\n".join(logs.output))

    async def test_inbound_off_drop_is_logged(self):
        with patch.dict(os.environ, ON), self.assertLogs("backend.routers.telegram", level="INFO") as logs:
            await self._linked()
            await self.hook(update(4242, "hello", update_id=94))
        self.assertIn("reason=inbound_off", "\n".join(logs.output))

    async def test_garbage_and_errors_still_answer_200(self):
        with patch.dict(os.environ, ON):
            r = await self.client.post("/telegram/webhook", content=b"not json", headers={"X-Telegram-Bot-Api-Secret-Token": SECRET, "content-type": "application/json"})
            self.assertEqual(r.status_code, 200)
            self.db.failure = True
            self.assertEqual((await self.hook(update(4242, "/start AAAAAAAA"))).status_code, 200)

    async def test_webhook_is_inert_while_telegram_is_off(self):
        with patch.dict(os.environ, {**ON, "TELEGRAM_ENABLED": "0"}):
            self.assertEqual((await self.hook(update(4242, "/start AAAAAAAA"))).status_code, 200)
        self.assertEqual(self.db.calls, [])


if __name__ == "__main__":
    unittest.main()
