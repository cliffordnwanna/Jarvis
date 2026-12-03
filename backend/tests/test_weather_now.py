"""'Raining now' must come from the CURRENT condition, never from a forecast probability or precipitation alone (the UI said it was raining under a dry sky)."""
import unittest
from datetime import datetime, timedelta, timezone

from backend import world_state
from backend.context.turn_prompt import format_turn_texts


class RainNowTests(unittest.TestCase):
    def test_precipitation_alone_is_not_rain_now(self):
        self.assertFalse(world_state.rain_now(0, 0.6))          # clear sky code, model says 0.6 mm in the preceding period
        self.assertFalse(world_state.rain_now(3, 2.0))          # overcast

    def test_a_rain_code_without_precipitation_is_not_rain_now(self):
        self.assertFalse(world_state.rain_now(61, 0))

    def test_rain_code_and_precipitation_together_are(self):
        for code in (51, 63, 65, 80, 82, 95, 99):
            self.assertTrue(world_state.rain_now(code, 0.5), code)

    def test_junk_is_false(self):
        self.assertFalse(world_state.rain_now(None, None))
        self.assertFalse(world_state.rain_now("x", "y"))

    def test_observed_time_is_converted_to_utc(self):
        self.assertEqual(world_state.observed_at_utc("2026-12-03T10:15", 3600), "2026-12-03T09:15:00+00:00")
        self.assertIsNone(world_state.observed_at_utc("nonsense", 0))


def state(**weather):
    base = {"condition": "clear", "temp_c": 30, "feels_like_c": 33, "description": "clear sky", "forecast_1h_rain_prob": 0.7, "precipitation_mm": 0.6,
            "tomorrow_rain_prob": 0.1, "tomorrow_condition": "clear"}
    return {"temporal": {"timestamp": "2026-12-03T10:00:00+01:00", "timezone": "Africa/Lagos", "day_of_week": "Thursday", "time_of_day": "morning", "hour_decimal": 10.0},
            "location": {"city": "Lagos", "country": "Nigeria", "lat": 6.5, "lng": 3.3}, "environment": {"weather": {**base, **weather}}}


class PromptWordingTests(unittest.TestCase):
    def text(self, ws):
        return " ".join(format_turn_texts("u", ws, {"display_name": "Clifford"}, None))

    def test_forecast_probability_is_worded_as_a_forecast_not_as_rain_now(self):
        text = self.text(state(raining_now=False))
        self.assertNotIn("Raining now", text)
        self.assertIn("chance in the next hour", text)

    def test_raining_now_flag_is_trusted(self):
        self.assertIn("Raining now", self.text(state(raining_now=True)))

    def test_an_old_cached_state_needs_a_rain_condition_too(self):
        self.assertNotIn("Raining now", self.text(state()))                       # clear condition + 0.6 mm: not raining
        self.assertIn("Raining now", self.text(state(condition="light_rain")))

    def test_stale_weather_is_labelled_not_current(self):
        old = (datetime.now(timezone.utc) - timedelta(minutes=90)).isoformat()
        self.assertIn("weather fetched 9", self.text(state(raining_now=False, fetched_at=old)))
        fresh = datetime.now(timezone.utc).isoformat()
        self.assertNotIn("weather fetched", self.text(state(raining_now=False, fetched_at=fresh)))


if __name__ == "__main__":
    unittest.main()
