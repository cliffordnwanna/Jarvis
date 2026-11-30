import os
import unittest
from unittest.mock import patch

os.environ.setdefault("OPENAI_API_KEY", "offline-test-key")

from livekit.plugins import deepgram, openai  # noqa: E402

from backend.voice.tts import DEFAULT_DEEPGRAM_MODEL, build_tts  # noqa: E402

BASE = {"DEEPGRAM_API_KEY": "offline-deepgram-key", "OPENAI_API_KEY": "offline-openai-key"}


class TtsProviderTests(unittest.TestCase):
    def _env(self, **extra):
        env = dict(BASE)
        env.update(extra)
        for key in ("VOICE_TTS_PROVIDER", "VOICE_TTS_DEEPGRAM_MODEL", "VOICE_TTS_OPENAI_MODEL", "VOICE_TTS_OPENAI_VOICE"):
            if key not in extra:
                os.environ.pop(key, None)
        return patch.dict(os.environ, env, clear=False)

    def test_default_is_streaming_deepgram_with_default_voice(self):
        with self._env():
            tts = build_tts()
        self.assertIsInstance(tts, deepgram.TTS)
        self.assertTrue(tts.capabilities.streaming)
        self.assertEqual(tts.model, DEFAULT_DEEPGRAM_MODEL)

    def test_voice_is_chosen_by_one_variable(self):
        with self._env(VOICE_TTS_DEEPGRAM_MODEL="aura-2-apollo-en"):
            self.assertEqual(build_tts().model, "aura-2-apollo-en")

    def test_one_variable_rolls_back_to_openai_even_with_a_deepgram_voice_set(self):
        with self._env(VOICE_TTS_PROVIDER="openai", VOICE_TTS_DEEPGRAM_MODEL="aura-2-apollo-en"):
            tts = build_tts()
        self.assertIsInstance(tts, openai.TTS)
        self.assertEqual(tts.model, "gpt-4o-mini-tts")

    def test_unknown_provider_fails_loudly(self):
        with self._env(VOICE_TTS_PROVIDER="elevenlabs"):
            with self.assertRaises(ValueError):
                build_tts()


if __name__ == "__main__":
    unittest.main()
