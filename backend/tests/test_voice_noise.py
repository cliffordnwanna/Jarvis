"""VOICE_NOISE_MODE (backend/voice/noise.py). Offline: a fake plugin and fake audio frames, no LiveKit Cloud, nothing deployed."""
import base64
import json
import unittest
from unittest.mock import patch

import httpx
from livekit import rtc
from livekit.agents.voice import room_io

from backend.auth import get_current_user
from backend.middleware import rate_limit
from backend.tests.support import A, Database, install_database, main
from backend.voice import noise


class CountingFilter(rtc.FrameProcessor[rtc.AudioFrame]):
    """Stands in for Krisp: halves every sample, so a test can see that audio went through it."""

    def __init__(self, kind):
        self.kind, self.frames = kind, 0

    @property
    def enabled(self) -> bool:
        return True

    @enabled.setter
    def enabled(self, value: bool) -> None:
        pass

    def _process(self, frame: rtc.AudioFrame) -> rtc.AudioFrame:
        self.frames += 1
        data = frame.data
        return rtc.AudioFrame(b"".join(int(s // 2).to_bytes(2, "little", signed=True) for s in data), frame.sample_rate, frame.num_channels, frame.samples_per_channel)

    def _close(self) -> None:
        pass


class FakePlugin:
    def NC(self):
        return CountingFilter("nc")

    def BVC(self):
        return CountingFilter("isolation")


class BrokenPlugin:
    def NC(self):
        raise RuntimeError("native library missing")

    BVC = NC


def tone(samples=480, value=1000):
    return rtc.AudioFrame(b"".join(value.to_bytes(2, "little", signed=True) for _ in range(samples)), 48000, 1, samples)


class ModeTests(unittest.TestCase):
    def test_off_by_default_and_the_app_cannot_turn_it_on(self):
        with patch.dict("os.environ", {"VOICE_NOISE_MODE": ""}):
            for hint in (None, "solo", "shared", "anything"):
                self.assertEqual(noise.resolve(hint), "off")
                self.assertEqual(noise.room_options(hint, FakePlugin()), (None, "off"))

    def test_unknown_mode_is_off(self):
        with patch.dict("os.environ", {"VOICE_NOISE_MODE": "max"}), self.assertLogs("backend.voice.noise", level="WARNING"):
            self.assertEqual(noise.resolve("solo"), "off")

    def test_solo_means_isolation_shared_means_nc_and_no_choice_uses_the_default(self):
        for configured in ("nc", "isolation"):
            with patch.dict("os.environ", {"VOICE_NOISE_MODE": configured}):
                self.assertEqual(noise.resolve("solo"), "isolation")
                self.assertEqual(noise.resolve("shared"), "nc")
                self.assertEqual(noise.resolve(None), configured)
                self.assertEqual(noise.resolve("garbage"), configured)

    def test_the_filter_reaches_the_room_input_and_fake_audio_goes_through_it(self):
        with patch.dict("os.environ", {"VOICE_NOISE_MODE": "nc"}):
            opts, mode = noise.room_options("solo", FakePlugin())
        self.assertEqual(mode, "isolation")
        self.assertIsInstance(opts, room_io.RoomOptions)
        flt = opts.audio_input.noise_cancellation
        self.assertEqual(flt.kind, "isolation")
        out = flt._process(tone(value=1000))
        self.assertEqual(flt.frames, 1)
        self.assertEqual(out.data[0], 500)
        self.assertEqual(out.samples_per_channel, 480)

    def test_a_broken_plugin_means_no_filter_and_the_session_still_starts(self):
        with patch.dict("os.environ", {"VOICE_NOISE_MODE": "isolation"}), self.assertLogs("backend.voice.noise", level="ERROR"):
            self.assertEqual(noise.room_options("solo", BrokenPlugin()), (None, "off"))


class TokenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        install_database(self, Database())
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)

    async def metadata(self, query=""):
        with patch.dict("os.environ", {"LIVEKIT_API_KEY": "k", "LIVEKIT_API_SECRET": "s" * 40, "VOICE_DAILY_MINUTES": "999"}):
            r = await self.client.get("/voice/token" + query)
        self.assertEqual(r.status_code, 200, r.text)
        token = r.json()["token"]
        payload = token.split(".")[1]
        return r.status_code, json.loads(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["metadata"])

    async def test_the_choice_is_carried_in_the_signed_metadata_only_when_given(self):
        _, meta = await self.metadata("?noise=solo")
        self.assertEqual(meta["noise"], "solo")
        _, meta = await self.metadata()
        self.assertNotIn("noise", meta)

    async def test_any_other_value_is_refused(self):
        with patch.dict("os.environ", {"LIVEKIT_API_KEY": "k", "LIVEKIT_API_SECRET": "s" * 40}):
            r = await self.client.get("/voice/token?noise=loud")
        self.assertEqual(r.status_code, 422)


if __name__ == "__main__":
    unittest.main()
