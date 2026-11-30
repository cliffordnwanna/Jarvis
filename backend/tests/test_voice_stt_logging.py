import os
import unittest
from unittest.mock import patch

os.environ.setdefault("OPENAI_API_KEY", "offline-test-key")

from livekit.agents import stt as lk_stt  # noqa: E402

from backend import livekit_agent as la  # noqa: E402

SECRET_TEXT = "my private sentence about Cherry"


def _final(text, confidence, speaker="S0"):
    return lk_stt.SpeechEvent(
        type=lk_stt.SpeechEventType.FINAL_TRANSCRIPT,
        alternatives=[lk_stt.SpeechData(language="en", text=text, confidence=confidence, speaker_id=speaker)],
    )


class SttConfidenceLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def _run(self, events):
        async def fake_default(agent, audio, model_settings):
            for e in events:
                yield e

        agent = la.JarvisVoiceAgent(instructions="test")
        with patch.object(la.Agent.default, "stt_node", staticmethod(fake_default)):
            return [e async for e in agent.stt_node(None, None)]

    async def test_events_pass_through_unchanged_and_confidence_is_logged_without_text(self):
        events = [_final(SECRET_TEXT, 0.91), lk_stt.SpeechEvent(type=lk_stt.SpeechEventType.START_OF_SPEECH)]
        with self.assertLogs("backend.livekit_agent", level="INFO") as logs:
            out = await self._run(events)
        self.assertEqual(out, events)
        joined = " ".join(logs.output)
        self.assertIn("confidence=0.91", joined)
        self.assertIn(f"chars={len(SECRET_TEXT)}", joined)
        self.assertNotIn("Cherry", joined)
        self.assertNotIn(SECRET_TEXT, joined)

    async def test_logging_failure_never_breaks_the_audio_pipeline(self):
        broken = lk_stt.SpeechEvent(type=lk_stt.SpeechEventType.FINAL_TRANSCRIPT, alternatives=[object()])
        with self.assertLogs("backend.livekit_agent", level="ERROR"):
            out = await self._run([broken])
        self.assertEqual(out, [broken])


if __name__ == "__main__":
    unittest.main()
