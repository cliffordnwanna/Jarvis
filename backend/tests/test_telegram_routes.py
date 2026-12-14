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
