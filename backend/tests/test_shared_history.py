import asyncio
import os
import unittest
from unittest.mock import patch

from backend import ownership as ow
from backend.voice import conversation as vc

CONV = "11111111-1111-1111-1111-111111111111"
USER = "22222222-2222-2222-2222-222222222222"


class _Query:
    def __init__(self, rows):
        self.rows, self.inserted = rows, None

    def select(self, *_a, **_k): return self
    def eq(self, *_a, **_k): return self
    def order(self, *_a, **_k): return self
    def limit(self, *_a, **_k): return self
    def insert(self, row):
        self.inserted = row
        return self
    def execute(self):
        class R: pass
        r = R()
        r.data = [self.inserted] if self.inserted else self.rows
        return r


class _Db:
    def __init__(self, rows=()):
        self.q = _Query(list(rows))

    def table(self, _name): return self.q


class MissingVoiceTurnTests(unittest.TestCase):
    def t(self, role, source): return {"role": role, "content": f"{source}-{role}", "source": source}

    def test_only_voice_turns_after_the_last_text_turn(self):
        turns = [self.t("user", "voice"), self.t("assistant", "voice"),   # old voice, already followed by text
                 self.t("user", "text"), self.t("assistant", "text"),
                 self.t("user", "voice"), self.t("assistant", "voice")]
        got = ow.voice_turns_missing_from_text(turns)
        self.assertEqual([x["content"] for x in got], ["voice-user", "voice-assistant"])
        self.assertEqual(len(got), 2)

    def test_untagged_legacy_turns_count_as_text(self):
        self.assertEqual(ow.voice_turns_missing_from_text([{"role": "user", "content": "x", "source": None}]), [])

    def test_all_voice_conversation_returns_everything(self):
        turns = [self.t("user", "voice"), self.t("assistant", "voice")]
        self.assertEqual(len(ow.voice_turns_missing_from_text(turns)), 2)

    def test_empty(self):
        self.assertEqual(ow.voice_turns_missing_from_text([]), [])


class PersistAndReadTests(unittest.TestCase):
    def test_source_is_stored_in_meta_only_when_given(self):
        db = _Db()
        with patch.object(ow, "get_supabase", return_value=db), patch.object(ow, "require_owned_record"):
            ow.persist_turn(CONV, USER, "user", "hello", source="voice")
            self.assertEqual(db.q.inserted["meta"], {"source": "voice"})
            ow.persist_turn(CONV, USER, "user", "hello")
            self.assertNotIn("meta", db.q.inserted)

    def test_recent_turns_are_oldest_first_and_carry_source(self):
        rows = [  # the query returns newest first
            {"role": "assistant", "content": "b", "meta": {"source": "voice"}, "created_at": "2"},
            {"role": "user", "content": "a", "meta": None, "created_at": "1"},
        ]
        with patch.object(ow, "get_supabase", return_value=_Db(rows)):
            got = ow.recent_turns(CONV, USER, 5)
        self.assertEqual([g["content"] for g in got], ["a", "b"])
        self.assertEqual([g["source"] for g in got], [None, "voice"])

    def test_recent_turns_never_raises(self):
        with patch.object(ow, "get_supabase", side_effect=RuntimeError("down")):
            self.assertEqual(ow.recent_turns(CONV, USER), [])


class VoiceHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_off_when_zero(self):
        with patch.dict(os.environ, {"VOICE_HISTORY_TURNS": "0"}), patch.object(vc, "recent_turns") as rt:
            self.assertEqual(await vc.load_voice_history(CONV, USER), [])
            rt.assert_not_called()

    async def test_default_loads_twelve(self):
        os.environ.pop("VOICE_HISTORY_TURNS", None)
        with patch.object(vc, "recent_turns", return_value=[{"role": "user", "content": "hi"}]) as rt:
            self.assertEqual(len(await vc.load_voice_history(CONV, USER)), 1)
            self.assertEqual(rt.call_args.args[2], 12)

    async def test_voice_writes_are_tagged_voice(self):
        with patch.object(vc, "persist_turn") as pt:
            await vc.persist_voice_turn(CONV, USER, "user", "hello")
            self.assertEqual(pt.call_args.args[-1], "voice")


if __name__ == "__main__":
    unittest.main()
