import unittest
from unittest.mock import patch

import httpx

from backend.auth import get_current_user
from backend.middleware import rate_limit
from backend.tests.support import A, B, CONVERSATION, Database, install_database, main, make_graph
from backend.voice import usage
from backend.voice.conversation import persist_voice_turn


def _turn(user, session, s, role="assistant"):
    return {"id": f"{user}{session}{s}", "conversation_id": CONVERSATION, "user_id": user, "role": role, "content": "x",
            "meta": {"source": "voice", "voice": {"session": session, "s": s}}, "created_at": "2999-01-01T00:00:00+00:00"}


class VoiceCapTests(unittest.IsolatedAsyncioTestCase):
    def test_minutes_are_the_longest_stamp_per_session_summed_per_user(self):
        db = Database()
        db.rows["messages"] = [_turn(A, "s1", 30), _turn(A, "s1", 300), _turn(A, "s2", 120), _turn(B, "s9", 3000)]
        self.assertEqual(usage.seconds_used_today(A, db), 420)
        self.assertEqual(usage.seconds_used_today(B, db), 3000)

    def test_cap_blocks_at_the_limit_fails_open_and_zero_turns_voice_off(self):
        db = Database()
        db.rows["messages"] = [_turn(A, "s1", 31 * 60)]
        with patch.dict("os.environ", {"VOICE_DAILY_MINUTES": "30"}):
            self.assertIn("today's limit", usage.check(A, db))
            self.assertIsNone(usage.check(B, db))
        with patch.dict("os.environ", {"VOICE_DAILY_MINUTES": "0"}):
            self.assertIn("limit", usage.check(B, db))
        db.failure = True
        self.assertIsNone(usage.check(A, db))

    async def test_a_saved_voice_turn_carries_its_session_and_elapsed_seconds(self):
        db = Database(); install_database(self, db)
        await persist_voice_turn(CONVERSATION, A, "user", "hello", session="s1", elapsed_s=12.34)
        meta = db.rows["messages"][-1]["meta"]
        self.assertEqual(meta["source"], "voice")
        self.assertEqual(meta["voice"], {"session": "s1", "s": 12.3})

    async def test_the_token_endpoint_refuses_with_429_and_the_message_at_the_cap(self):
        db = Database(); install_database(self, db)
        db.rows["messages"] = [_turn(A, "s1", 99 * 60)]
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(client.aclose)
        with patch.dict("os.environ", {"LIVEKIT_API_KEY": "k", "LIVEKIT_API_SECRET": "s" * 40, "VOICE_DAILY_MINUTES": "30"}):
            r = await client.get("/voice/token")
        self.assertEqual(r.status_code, 429)
        self.assertIn("today's limit", r.json()["detail"])


class WebFlagTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db = Database(); install_database(self, db)
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        main.app.state.graph = make_graph()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)

    async def _ask(self, text):
        return await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": text}]})

    async def test_outside_fact_questions_are_flagged_and_ordinary_turns_are_not(self):
        self.assertIn('"web": true', (await self._ask("Compare Deepgram and AssemblyAI pricing")).text)
        self.assertIn('"web": true', (await self._ask("Who founded Tesla, Inc. and in what year?")).text)
        self.assertNotIn('"web"', (await self._ask("Remind me to call mum at 6pm")).text)
        self.assertNotIn('"web"', (await self._ask("hello there")).text)


if __name__ == "__main__":
    unittest.main()
