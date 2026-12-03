import json
import os
import unittest
from contextlib import ExitStack

from backend import main
from backend.context.turn_prompt import format_turn_texts
from backend.tests import turn_prompt_fixtures as fx

EXPECTED = json.load(open(os.path.join(os.path.dirname(__file__), "turn_prompt_expected.json"), encoding="utf-8"))


class TextPromptSnapshot(unittest.IsolatedAsyncioTestCase):
    async def test_text_prompt_inputs_are_byte_identical_to_pre_refactor_output(self):
        """Pins the exact profile and world-state text the text agent receives, from fixed fictional fixtures and a frozen clock.
        (The first version of this snapshot was captured before the assembly moved to turn_prompt.py and matched byte for byte.)"""
        with ExitStack() as stack:
            captured = fx.patched_inputs(stack, main)
            await main.build_turn_system_prompt(fx.USER, fx.THREAD, "hello")
        self.assertEqual(captured["profile_text"], EXPECTED["profile_text"])
        self.assertEqual(captured["world_state_text"], EXPECTED["world_state_text"])


class SharedFormatter(unittest.TestCase):
    def test_voice_gets_name_location_time_and_weather_from_the_same_function(self):
        from unittest.mock import patch
        with patch("datetime.datetime", fx._FrozenDT):
            profile_text, world_text = format_turn_texts(fx.USER, fx.WORLD_STATE, fx.PROFILE, None)
        self.assertIn("USER'S NAME: Test User", profile_text)
        self.assertIn("Work: 12 Example Road", profile_text)
        self.assertIn("LOCATION (", world_text)
        self.assertIn("): Harbour, Exampleton, Exampleshire, Examplia", world_text)
        self.assertIn("TIME: 15:05 (Europe/Paris)", world_text)
        self.assertIn("WEATHER: 29", world_text)

    def test_missing_world_state_and_profile_still_produce_text(self):
        profile_text, world_text = format_turn_texts(fx.USER, None, {}, None)
        self.assertIn(fx.USER, profile_text)
        self.assertIn("Location/weather not available", world_text)

    def test_summary_and_extra_context_come_before_world_context(self):
        _, world_text = format_turn_texts(fx.USER, fx.WORLD_STATE, fx.PROFILE, "S", "EXTRA\n")
        self.assertLess(world_text.index("CONVERSATION SUMMARY"), world_text.index("EXTRA"))
        self.assertLess(world_text.index("EXTRA"), world_text.index("DATE:"))


if __name__ == "__main__":
    unittest.main()
