import os
import unittest
from unittest.mock import patch

from backend.voice import pronunciation as pr


async def _stream(chunks):
    for c in chunks:
        yield c


class RespellTests(unittest.IsolatedAsyncioTestCase):
    def test_whole_words_only_and_possessive_kept(self):
        m = pr.PRONUNCIATIONS["joined"]
        self.assertEqual(pr.respell("Call Nwanna's office", m), "Call Wahnah's office")
        self.assertEqual(pr.respell("Unwannaless", m), "Unwannaless")          # substring is never touched
        self.assertEqual(pr.respell("Obiageli, Ezekwe.", m), "Obeeahgelee, Ezekway.")

    async def test_name_split_across_streamed_chunks_is_still_replaced(self):
        t = pr.make_transform(pr.PRONUNCIATIONS["joined"])
        out = [c async for c in t(_stream(["Hello Obia", "geli and Nnam", "di Azikiwe, ", "bye"]))]
        self.assertEqual("".join(out), "Hello Obeeahgelee and Namdee Azeekiway, bye")
        self.assertNotIn("Obiageli", "".join(out))

    async def test_text_without_names_passes_through_unchanged(self):
        t = pr.make_transform(pr.PRONUNCIATIONS["syllables"])
        out = [c async for c in t(_stream(["Sure. ", "Two restaurants ", "nearby."]))]
        self.assertEqual("".join(out), "Sure. Two restaurants nearby.")

    def test_default_is_off_so_nothing_changes_until_enabled(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VOICE_PRONUNCIATION", None)
            self.assertEqual(pr.tts_text_transforms(), ["filter_markdown", "filter_emoji"])

    def test_enabling_appends_exactly_one_transform_and_unknown_values_mean_off(self):
        with patch.dict(os.environ, {"VOICE_PRONUNCIATION": "syllables"}):
            self.assertEqual(len(pr.tts_text_transforms()), 3)
        with patch.dict(os.environ, {"VOICE_PRONUNCIATION": "garbage"}):
            self.assertEqual(len(pr.tts_text_transforms()), 2)


if __name__ == "__main__":
    unittest.main()
