"""2026-12-14: "Check the internet and find the location of eritville" -> "I can't check the internet from this session".
Three causes, each pinned here: the dispute detector forced get_world_state; the capabilities section listed only the per-turn subset;
search phrasings had no trigger. Offline."""
import unittest
from unittest.mock import patch

from backend.tests import support  # noqa: F401
from backend import faithfulness, main
from backend.tools import registry

PHRASES = ["Check the internet and find the location of eritville", "look up who won the Lagos marathon this year",
           "find the opening hours of the national museum online", "can you google the price of the new iPhone",
           "ok then check the internet for it", "search the web for Lagos traffic news", "do a web search on pgvector"]


class SearchIntent(unittest.TestCase):
    def test_every_search_phrasing_triggers_web_search(self):
        for q in PHRASES:
            self.assertIn("web_search", registry.triggered(q, {"web_search"}), q)

    def test_ordinary_messages_do_not(self):
        for q in ("what's the weather", "check my calendar for tomorrow", "remind me to look at the report", "where am I",
                  "find the doc in my google drive", "what's on my google calendar"):
            self.assertEqual(registry.triggered(q, {"web_search"}), [], q)


class Dispute(unittest.TestCase):
    def test_a_search_request_is_never_a_location_dispute(self):
        with patch.object(faithfulness, "enabled", return_value=True):
            self.assertEqual(faithfulness.dispute_tool("Check the internet and find the location of eritville"), "")
            self.assertEqual(faithfulness.dispute_tool("check the location of the new office"), "")
            self.assertEqual(faithfulness.dispute_tool("That's wrong, check my location again"), "get_world_state", "real disputes still force")


class Capabilities(unittest.TestCase):
    def test_chat_is_told_every_registered_tool_not_the_turn_subset(self):
        text = main._session_capabilities("BASE", ["search_my_memory"])
        self.assertIn("search the web", text)
        self.assertNotIn("from voice", text)
        self.assertIn("call request_more_tools first", text)

    def test_voice_wording_is_unchanged(self):
        from backend.voice import honesty
        self.assertIn("cannot do it from voice right now", honesty.session_section(["web_search"]))


class DenialLog(unittest.TestCase):
    def test_denials_are_recognised(self):
        for r in ("I can't check the internet from this session.", "I’m unable to search the web right now.", "I don't have access to the internet."):
            self.assertEqual(faithfulness.capability_denial(r), "web_search", r)
        for r in ("I checked the web: it opens at 9.", "I can't find that in your notes."):
            self.assertEqual(faithfulness.capability_denial(r), "", r)


if __name__ == "__main__":
    unittest.main()
