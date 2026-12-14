"""Owner fixes, 2026-12-14 (eval-gated batch):
(a) stated clock times are read in users.timezone (Africa/Lagos) on every write path, never the device's or the server's zone;
(b) a stated routine is a fact, not a reminder: create_reminder writes only when the owner asked to be reminded;
(c) add_person maps relationship words, keeps the exact word, finds an existing person by name or by relationship, and refuses with a reason.
Offline."""
import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage

from backend.tests.support import A, Database, install_database
from backend.tools import relationship_tools as rt, time_tools

MON_NOON_UTC = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)      # a Monday


def run(coro):
    return asyncio.run(coro)


class TimeZone(unittest.TestCase):
    def test_6am_saturday_and_9pm_tomorrow_in_lagos(self):
        sat = time_tools.time_math_result("saturday", "6am", [], "Africa/Lagos", MON_NOON_UTC)
        self.assertEqual(sat["result_utc_iso"], "2026-12-19T05:00:00+00:00")
        self.assertIn("Sat 19 Dec 2026, 06:00 (Africa/Lagos, UTC+01:00)", sat["result"])
        tom = time_tools.time_math_result("tomorrow", "9pm", [], "Africa/Lagos", MON_NOON_UTC)
        self.assertEqual(tom["result_utc_iso"], "2026-12-15T20:00:00+00:00")

    def test_a_time_without_offset_is_read_in_the_owners_zone(self):
        moment, zone, assumed = time_tools.parse_when("2026-12-19T06:00:00", "Africa/Lagos", MON_NOON_UTC)
        self.assertEqual((moment.isoformat(), zone, assumed), ("2026-12-19T05:00:00+00:00", "Africa/Lagos", False))

    def test_the_profile_zone_wins_over_a_device_reporting_london(self):
        db = Database()
        db.rows["users"] = [{"id": A, "timezone": "Africa/Lagos"}]
        install_database(self, db)

        async def london(user_id):
            return {"temporal": {"timezone": "Europe/London"}}
        with patch("backend.db.cache.cache_get", london):
            self.assertEqual(run(time_tools.user_timezone(A)), "Africa/Lagos")
        db.rows["users"] = [{"id": A, "timezone": None}]
        with patch("backend.db.cache.cache_get", london):
            self.assertEqual(run(time_tools.user_timezone(A)), "Europe/London", "no profile zone: the device's is the fallback")

    def test_the_world_state_never_takes_the_servers_ip_zone(self):
        import httpx
        from backend import world_state
        asked = []
        original = httpx.AsyncClient.get

        async def spy(self_, url, *a, **k):
            asked.append(str(url))
            raise httpx.ConnectError("offline")
        with patch.object(httpx.AsyncClient, "get", spy):
            out = run(world_state.fetch_temporal(6.5, 3.4, hint_timezone=None))
        self.assertFalse(any("worldtimeapi" in u for u in asked))
        self.assertEqual(out.get("timezone"), "UTC")
        self.assertIs(httpx.AsyncClient.get, original)


class RoutineIsAFact(unittest.TestCase):
    def test_reminder_intent(self):
        ask = lambda *texts: [HumanMessage(content=t) if i % 2 == 0 else AIMessage(content=t) for i, t in enumerate(texts)]
        self.assertFalse(rt.reminder_requested(ask("Remember my gym time on Saturdays is 7am", "Which Saturday?", "Saturdays at 7am")))
        self.assertTrue(rt.reminder_requested(ask("Set a reminder for my gym", "When?", "Saturday at 7am")))
        self.assertTrue(rt.reminder_requested(ask("remind me in 90 minutes to stretch")))
        self.assertTrue(rt.reminder_requested(ask("don't let me forget the light bill on Friday")))
        self.assertTrue(rt.reminder_requested(None), "voice / direct calls are not checked here")

    def test_create_reminder_refuses_a_stated_routine_before_any_write(self):
        db = Database()
        install_database(self, db)
        msgs = [HumanMessage(content="Remember my gym time on Saturdays is 7am"), AIMessage(content="Which Saturday?"),
                HumanMessage(content="Saturdays at 7am")]
        out = run(rt.create_reminder.coroutine(user_id=A, title="Gym", scheduled_at="2026-12-19T07:00:00+01:00", messages=msgs))
        self.assertEqual((out["status"], out["reason"]), ("not_created", "no_reminder_asked"))
        self.assertNotIn("relationship_events", db.rows)


class AddPerson(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.db.rows["people"] = [{"id": "p-nnenna", "user_id": A, "name": "Nnenna", "relationship_type": "family", "circle": "inner"}]
        self.db.rows["relationship_notes"] = []
        install_database(self, self.db)

        async def no_embed(text):
            return None
        self.enterContext(patch.object(rt, "embed_text", no_embed))
        self.mem = []
        self.enterContext(patch("backend.memory.mem0_client.search_deduped", lambda q, u, k: {"results": self.mem}))

    def add(self, **kw):
        return run(rt.add_person.coroutine(user_id=A, **kw))

    def test_relationship_words_map_and_the_word_is_kept(self):
        self.assertEqual(rt.normalise_relationship("wife"), ("family", "wife"))
        self.assertEqual(rt.normalise_relationship("my boss"), ("colleague", "boss"))
        self.assertEqual(rt.normalise_relationship("Friend"), ("friend", None))
        self.assertEqual(rt.normalise_relationship("pet")[0], None)
        out = self.add(name="Tunde", relationship_type="boss")
        self.assertEqual((out["status"], out["relationship_type"], out["relationship_word"]), ("added", "colleague", "boss"))
        self.assertIn("Tunde is the user's boss.", self.db.rows["relationship_notes"][0]["content"])

    def test_an_existing_person_is_found_by_name_never_duplicated(self):
        for name in ("Nnenna", "nnenna", "Nnenna Okafor"):
            out = self.add(name=name, relationship_type="wife")
            self.assertEqual(out["status"], "already_exists", name)
            self.assertIn("wife", out["detail"])
        self.assertEqual(len(self.db.rows["people"]), 1)
        self.assertFalse(rt.same_person_name("Ann", "Anna"))

    def test_a_spouse_already_recorded_is_found_by_relationship(self):
        self.mem = [{"memory": "User's wife is Nnenna, a pharmacist"}]
        out = self.add(name="Ada", relationship_type="wife")
        self.assertEqual((out["status"], out["reason"]), ("possible_duplicate", "relationship_already_recorded"))
        self.assertEqual(out["existing"], ["Nnenna"])
        self.assertEqual(len(self.db.rows["people"]), 1)

    def test_refusals_carry_a_reason(self):
        self.assertEqual(self.add(name="wife", relationship_type="family")["reason"], "name_is_a_relationship")
        self.assertEqual(self.add(name="Rex", relationship_type="pet")["reason"], "unknown_relationship")
        self.assertEqual(self.add(name=" ", relationship_type="friend")["reason"], "no_name")


if __name__ == "__main__":
    unittest.main()
