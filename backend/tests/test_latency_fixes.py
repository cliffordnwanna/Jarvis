import asyncio
import datetime as dt
import os
import time
import unittest
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from backend import main, ownership
from backend.db import cache
from backend.tests import turn_prompt_fixtures as fx

U = "22222222-2222-2222-2222-222222222222"
P1 = "33333333-3333-3333-3333-333333333333"
P2 = "44444444-4444-4444-4444-444444444444"
N1 = "55555555-5555-5555-5555-555555555555"
N2 = "66666666-6666-6666-6666-666666666666"


class AgeBugTests(unittest.TestCase):
    def test_a_day_old_cache_is_old_not_fresh(self):
        now = dt.datetime(2026, 12, 2, 12, 0, 0, tzinfo=dt.timezone.utc)
        one_day_and_100s = (now - dt.timedelta(days=1, seconds=100)).isoformat()
        # the old code used timedelta.seconds, which wraps at 24 h and reported 100 here
        self.assertGreater(cache.age_seconds(one_day_and_100s, now), 86400)
        self.assertEqual(cache.age_seconds((now - dt.timedelta(seconds=40)).isoformat(), now), 40)

    def test_clock_skew_into_the_future_counts_as_fresh_not_expired(self):
        now = dt.datetime(2026, 12, 2, 12, 0, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(cache.age_seconds((now + dt.timedelta(minutes=4)).isoformat(), now), 0)

    def test_z_suffix_parses(self):
        now = dt.datetime(2026, 12, 2, 12, 0, 10, tzinfo=dt.timezone.utc)
        self.assertEqual(cache.age_seconds("2026-12-02T12:00:00Z", now), 10)


class BoundedWaitTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_value_returns_immediately(self):
        started = time.perf_counter()
        got = await cache.cache_get_or_recent("u", get=AsyncMock(return_value={"x": 1}))
        self.assertEqual(got, {"x": 1})
        self.assertLess(time.perf_counter() - started, 0.1)

    async def test_never_sleeps_two_seconds_and_uses_a_recent_value(self):
        with patch.dict(os.environ, {"WORLD_STATE_WAIT_MS": "250"}), \
                patch.object(cache, "cache_get_with_age", AsyncMock(return_value=({"x": "recent"}, 900.0))):
            started = time.perf_counter()
            got = await cache.cache_get_or_recent("u", get=AsyncMock(return_value=None))
        self.assertEqual(got, {"x": "recent"})
        self.assertLess(time.perf_counter() - started, 1.0)            # the old code always waited 2.0 s here

    async def test_too_old_means_none(self):
        with patch.dict(os.environ, {"WORLD_STATE_WAIT_MS": "100", "WORLD_STATE_STALE_OK_SECONDS": "3600"}), \
                patch.object(cache, "cache_get_with_age", AsyncMock(return_value=({"x": "ancient"}, 90000.0))):
            self.assertIsNone(await cache.cache_get_or_recent("u", get=AsyncMock(return_value=None)))

    async def test_value_arriving_during_the_wait_is_used(self):
        calls = {"n": 0}

        async def get(user_id):
            calls["n"] += 1
            return {"fresh": True} if calls["n"] >= 3 else None
        with patch.dict(os.environ, {"WORLD_STATE_WAIT_MS": "1000"}):
            self.assertEqual(await cache.cache_get_or_recent("u", get=get), {"fresh": True})

    async def test_nothing_cached_at_all_is_none(self):
        with patch.dict(os.environ, {"WORLD_STATE_WAIT_MS": "100"}), \
                patch.object(cache, "cache_get_with_age", AsyncMock(return_value=(None, None))):
            self.assertIsNone(await cache.cache_get_or_recent("u", get=AsyncMock(return_value=None)))


class _Q:
    """Fake supabase query chain recording how many queries run."""
    def __init__(self, log, table, notes, people):
        self.log, self.table, self.notes, self.people = log, table, notes, people
    def select(self, *_a): return self
    def in_(self, *_a): return self
    def eq(self, *_a): return self
    def execute(self):
        self.log.append(self.table)
        class R: pass
        r = R()
        r.data = self.notes if self.table == "relationship_notes" else self.people
        return r


class _Db:
    def __init__(self, notes, people):
        self.log, self.notes, self.people = [], notes, people
    def table(self, name): return _Q(self.log, name, self.notes, self.people)


class OwnedNotesTests(unittest.TestCase):
    ROWS = [{"id": N1, "person_id": P1}, {"id": N2, "person_id": P1}]

    def test_valid_set_costs_two_queries_total(self):
        db = _Db([{"id": N1, "person_id": P1}, {"id": N2, "person_id": P1}], [{"id": P1}])
        self.assertEqual(ownership.require_owned_notes(self.ROWS, U, db=db), self.ROWS)
        self.assertEqual(db.log, ["relationship_notes", "people"])      # the per-note form needed 2 per note

    def test_a_note_not_owned_by_the_user_is_404(self):
        db = _Db([{"id": N1, "person_id": P1}], [{"id": P1}])            # N2 missing from the user's own notes
        with self.assertRaises(HTTPException) as ctx:
            ownership.require_owned_notes(self.ROWS, U, db=db)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_person_mismatch_between_row_and_stored_note_is_404(self):
        db = _Db([{"id": N1, "person_id": P2}, {"id": N2, "person_id": P1}], [{"id": P1}, {"id": P2}])
        with self.assertRaises(HTTPException) as ctx:
            ownership.require_owned_notes(self.ROWS, U, db=db)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_person_not_owned_by_the_user_is_404(self):
        db = _Db([{"id": N1, "person_id": P1}, {"id": N2, "person_id": P1}], [])
        with self.assertRaises(HTTPException) as ctx:
            ownership.require_owned_notes(self.ROWS, U, db=db)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_empty_is_free_and_bad_ids_are_422_and_storage_errors_503(self):
        db = _Db([], [])
        self.assertEqual(ownership.require_owned_notes([], U, db=db), [])
        self.assertEqual(db.log, [])
        with self.assertRaises(HTTPException) as ctx:
            ownership.require_owned_notes([{"id": "not-a-uuid", "person_id": None}], U, db=db)
        self.assertEqual(ctx.exception.status_code, 422)

        class Boom:
            def table(self, _n): raise RuntimeError("down")
        with self.assertRaises(HTTPException) as ctx:
            ownership.require_owned_notes(self.ROWS, U, db=Boom())
        self.assertEqual(ctx.exception.status_code, 503)


class ParallelPromptTests(unittest.IsolatedAsyncioTestCase):
    async def test_independent_lookups_run_together_and_the_prompt_is_unchanged(self):
        delay = 0.15

        async def slow_cache(user_id):
            await asyncio.sleep(delay)
            return fx.WORLD_STATE

        async def slow_profile(user_id):
            await asyncio.sleep(delay)
            return fx.PROFILE

        def slow_summary(*_a):
            time.sleep(delay)
            return fx.SUMMARY

        def slow_turns(*_a, **_k):
            time.sleep(delay)
            return []
        with ExitStack() as stack:
            captured = fx.patched_inputs(stack, main)
            stack.enter_context(patch.object(main, "cache_get", slow_cache))
            stack.enter_context(patch.object(main, "get_user_profile", slow_profile))
            stack.enter_context(patch.object(main, "load_active_conversation_summary", slow_summary))
            stack.enter_context(patch("backend.ownership.recent_turns", slow_turns))
            started = time.perf_counter()
            await main.build_turn_system_prompt(fx.USER, fx.THREAD, "hello")
            elapsed = time.perf_counter() - started
        self.assertLess(elapsed, delay * 2.5)               # four 150 ms lookups in series would be 600 ms
        import json
        expected = json.load(open(os.path.join(os.path.dirname(__file__), "turn_prompt_expected.json"), encoding="utf-8"))
        self.assertEqual(captured["profile_text"], expected["profile_text"])
        self.assertEqual(captured["world_state_text"], expected["world_state_text"])


if __name__ == "__main__":
    unittest.main()
