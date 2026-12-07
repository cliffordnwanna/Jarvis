"""A timer that fires at the wrong time is a wrong action (live finding: "set a timer for ten minutes" produced __TIMER__:1200 in one run, 20 minutes).
The model now passes the number and unit the user said; code converts, and the confirmation is built from the value that was actually set."""
import re
import unittest

from backend.tools.world_tools import create_timer, timer_seconds, timer_words
from backend.voice.speech_text import strip_for_speech

SENTINEL = re.compile(r"__TIMER__:(\d+):([^_\n]+)$")        # the frontend's parse: seconds, then a label with no underscore, on the last line


def run(label, amount, unit):
    return create_timer.invoke({"label": label, "amount": amount, "unit": unit})


class ConversionTests(unittest.TestCase):
    def test_the_four_spoken_forms(self):
        self.assertEqual(timer_seconds(10, "minutes"), 600)         # "ten minutes"
        self.assertEqual(timer_seconds(90, "seconds"), 90)          # "90 seconds"
        self.assertEqual(timer_seconds(1.5, "hours"), 5400)         # "an hour and a half" / "1.5 hours"
        self.assertEqual(timer_seconds(0.5, "hours"), 1800)         # "half an hour"

    def test_other_amounts(self):
        self.assertEqual(timer_seconds(12, "minutes"), 720)
        self.assertEqual(timer_seconds(1, "hours"), 3600)
        self.assertEqual(timer_seconds(2.5, "minutes"), 150)
        self.assertEqual(timer_seconds(45, " Seconds "), 45)

    def test_bad_input_is_refused_never_guessed(self):
        for amount, unit in ((0, "minutes"), (-5, "minutes"), (0.2, "seconds"), (25, "hours"), (3, "days"), (3, "")):
            with self.assertRaises(ValueError, msg=(amount, unit)):
                timer_seconds(amount, unit)


class ConfirmationTests(unittest.TestCase):
    def check(self, amount, unit, expect_seconds, expect_words):
        out = run("tea", amount, unit)
        first, last = out.split("\n")
        m = SENTINEL.match(last)
        self.assertEqual(int(m.group(1)), expect_seconds)
        self.assertEqual(first, f"Timer set for {expect_words}.")           # the words come from the seconds actually set
        return out

    def test_ten_minutes(self):
        self.check(10, "minutes", 600, "10 minutes")

    def test_ninety_seconds(self):
        self.check(90, "seconds", 90, "1 minute 30 seconds")

    def test_one_and_a_half_hours(self):
        self.check(1.5, "hours", 5400, "1 hour 30 minutes")

    def test_half_an_hour(self):
        self.check(0.5, "hours", 1800, "30 minutes")

    def test_a_wrong_number_is_audible_in_the_confirmation(self):
        # If the model passed 20 for "ten minutes", the tool says "20 minutes": the mismatch is spoken, not hidden in a number the user never hears.
        self.assertTrue(run("tea", 20, "minutes").startswith("Timer set for 20 minutes."))

    def test_words(self):
        self.assertEqual(timer_words(1), "1 second")
        self.assertEqual(timer_words(3600), "1 hour")
        self.assertEqual(timer_words(3661), "1 hour 1 minute")           # at most two parts: it is spoken aloud

    def test_the_sentinel_stays_in_the_format_the_frontend_parses(self):
        out = run("my_pasta\nwater", 3, "minutes")
        last = out.split("\n")[-1]
        self.assertRegex(last, r"^__TIMER__:180:[^_\n]+$")
        self.assertEqual(out.count("__TIMER__"), 1)

    def test_a_refused_timer_has_no_sentinel(self):
        out = run("x", 30, "hours")
        self.assertNotIn("__TIMER__", out)
        self.assertIn("No timer was set", out)

    def test_speech_says_the_confirmation_and_not_the_sentinel(self):
        self.assertEqual(strip_for_speech(run("tea", 10, "minutes")).strip(), "Timer set for 10 minutes.")


class SchemaTests(unittest.TestCase):
    def test_the_model_cannot_pass_seconds_directly(self):
        props = create_timer.args_schema.model_json_schema()["properties"]
        self.assertEqual(set(props), {"label", "amount", "unit"})
        self.assertEqual(set(props["unit"]["enum"]), {"seconds", "minutes", "hours"})

    def test_voice_gets_the_same_schema(self):
        from backend.voice.tool_adapter import _build_voice_tool
        import backend.voice.tool_adapter as ta
        captured = {}
        real = ta.function_tool
        ta.function_tool = lambda h, raw_schema=None: captured.setdefault("schema", raw_schema) or real(h, raw_schema=raw_schema)
        try:
            _build_voice_tool(create_timer, "u")
        finally:
            ta.function_tool = real
        self.assertEqual(set(captured["schema"]["parameters"]["properties"]), {"label", "amount", "unit"})


if __name__ == "__main__":
    unittest.main()
