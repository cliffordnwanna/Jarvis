import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from backend.memory import mem0_client
from backend.memory.write_policy import SHORT_REPLY_CHARS, USER_ONLY_RULES, extraction_messages


class WritePolicyTests(unittest.IsolatedAsyncioTestCase):
    def test_long_message_stands_alone(self):
        text = "x" * (SHORT_REPLY_CHARS + 1)
        self.assertEqual(extraction_messages(text, "earlier assistant text"), [{"role": "user", "content": text}])

    def test_short_reply_gets_the_previous_assistant_message_as_context(self):
        got = extraction_messages("yes", "Do you mean the older one?")
        self.assertEqual([m["role"] for m in got], ["assistant", "user"])

    def test_no_previous_message_means_user_only(self):
        self.assertEqual(extraction_messages("yes", None), [{"role": "user", "content": "yes"}])

    def test_previous_message_is_capped(self):
        got = extraction_messages("ok", "a" * 5000)
        self.assertEqual(len(got[0]["content"]), 1200)

    def test_rules_name_the_failures_seen_in_real_chats(self):
        for needle in ("assistant", "one-off task requests", "A question is not a fact", "NEW", "empty memory list"):
            self.assertIn(needle, USER_ONLY_RULES)

    async def test_remember_passes_the_rules_to_mem0_as_custom_instructions(self):
        add = Mock(return_value={"results": [{"event": "NONE"}]})
        with patch.object(mem0_client, "get_memory", return_value=SimpleNamespace(add=add)):
            await mem0_client.remember([{"role": "user", "content": "synthetic"}], user_id="u", instructions=USER_ONLY_RULES)
        self.assertEqual(add.call_args.kwargs["prompt"], USER_ONLY_RULES)
        self.assertEqual(add.call_args.kwargs["user_id"], "u")


if __name__ == "__main__":
    unittest.main()
