import json
import os
import tempfile
import unittest
from unittest.mock import patch

from backend.voice import pronunciation as pr

# Made-up names: the real dictionary lives in configuration, never in the repository.
MAPPINGS = {
    "joined": {"Marisol": "Mahreesol", "Vance": "Vahnss"},
    "syllables": {"Marisol": "Mah-ree-sol", "Vance": "Vahnss"},
}


async def _stream(chunks):
    for c in chunks:
        yield c


class RespellTests(unittest.IsolatedAsyncioTestCase):
    def test_whole_words_only_and_possessive_kept(self):
        m = MAPPINGS["joined"]
        self.assertEqual(pr.respell("Call Vance's office", m), "Call Vahnss's office")
        self.assertEqual(pr.respell("Advancement", m), "Advancement")          # substring is never touched
        self.assertEqual(pr.respell("Marisol, Vance.", m), "Mahreesol, Vahnss.")

    async def test_name_split_across_streamed_chunks_is_still_replaced(self):
        t = pr.make_transform(MAPPINGS["joined"])
        out = [c async for c in t(_stream(["Hello Maris", "ol and Va", "nce, ", "bye"]))]
        self.assertEqual("".join(out), "Hello Mahreesol and Vahnss, bye")
        self.assertNotIn("Marisol", "".join(out))

    async def test_text_without_names_passes_through_unchanged(self):
        t = pr.make_transform(MAPPINGS["syllables"])
        out = [c async for c in t(_stream(["Sure. ", "Two restaurants ", "nearby."]))]
        self.assertEqual("".join(out), "Sure. Two restaurants nearby.")


class ConfigTests(unittest.TestCase):
    def _env(self, **values):
        base = {k: "" for k in ("VOICE_PRONUNCIATION", "VOICE_PRONUNCIATIONS_JSON", "VOICE_PRONUNCIATIONS_FILE")}
        return patch.dict(os.environ, {**base, **values})

    def test_default_is_off_so_nothing_changes_until_enabled(self):
        with self._env():
            self.assertEqual(pr.tts_text_transforms(), ["filter_markdown", "filter_emoji"])

    def test_enabled_but_unconfigured_changes_nothing(self):
        with self._env(VOICE_PRONUNCIATION="joined"):
            self.assertEqual(len(pr.tts_text_transforms()), 2)

    def test_enabling_with_json_config_appends_exactly_one_transform(self):
        with self._env(VOICE_PRONUNCIATION="syllables", VOICE_PRONUNCIATIONS_JSON=json.dumps(MAPPINGS)):
            self.assertEqual(len(pr.tts_text_transforms()), 3)

    def test_unknown_variant_means_off(self):
        with self._env(VOICE_PRONUNCIATION="garbage", VOICE_PRONUNCIATIONS_JSON=json.dumps(MAPPINGS)):
            self.assertEqual(len(pr.tts_text_transforms()), 2)

    def test_file_config_with_a_bom_is_read(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8-sig") as handle:
            json.dump(MAPPINGS, handle)
        try:
            with self._env(VOICE_PRONUNCIATIONS_FILE=handle.name):
                self.assertEqual(pr.load_mappings()["joined"]["Marisol"], "Mahreesol")
        finally:
            os.unlink(handle.name)

    def test_malformed_or_missing_config_never_raises(self):
        with self._env(VOICE_PRONUNCIATIONS_JSON="{not json"):
            self.assertEqual(pr.load_mappings(), {})
        with self._env(VOICE_PRONUNCIATIONS_FILE=os.path.join(tempfile.gettempdir(), "does-not-exist.json")):
            self.assertEqual(pr.load_mappings(), {})
        with self._env(VOICE_PRONUNCIATIONS_JSON="[1, 2]"):
            self.assertEqual(pr.load_mappings(), {})


if __name__ == "__main__":
    unittest.main()
