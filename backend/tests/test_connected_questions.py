"""Questions a connected tool can answer must reach that tool, in chat AND voice (production bug 2026-12-09: "What's my latest email?" was sent to Deep
research by the word "latest", which has no Gmail, and came back "That isn't recorded in your memory." with no tool called).

Offline, so these pin every step the code controls: the chat/Deep router keeps the turn in chat, the tool selector (shared by chat and voice) offers the
right tool, and voice registers that same tool. Whether the model then CALLS it is measured live (see the commit message and eval/run_tool_tasks.py)."""
import unittest
from unittest.mock import patch

from backend.research import router
from backend.tools import registry
from backend.tools.google_tools import GOOGLE_TOOLS, connected_account
from backend.voice.tool_adapter import VOICE_EXCLUDED

A = "11111111-1111-1111-1111-111111111111"

# (label, question, the tool that must be offered first-class for it)
CASES = [
    ("latest email", "What's my latest email?", "gmail_search"),
    ("latest email, search wording", "Search my Gmail for the most recent email.", "gmail_search"),
    ("email from a person", "Any email from Sahar about the interview?", "gmail_search"),
    ("calendar tomorrow", "What's on my calendar tomorrow?", "calendar_list"),
    ("newest CV in Drive", "Find the newest CV in my Drive", "drive_search"),
    ("current employer", "Where do I work now?", "portfolio_read"),
    ("own email address", "What's my email address?", "connected_account"),
    ("own email address, short", "What's my email?", "connected_account"),
]
ALL = {"gmail_search", "gmail_read", "calendar_list", "drive_search", "drive_read", "portfolio_read", "connected_account", "web_search"}


class ConnectedQuestionTests(unittest.TestCase):
    def test_each_question_stays_in_chat_and_is_never_sent_to_deep_research(self):
        for label, question, _tool in CASES:
            with self.subTest(label):
                self.assertEqual(router.classify(question)[0], "chat", question)

    def test_the_selector_offers_the_right_tool_for_each_question(self):
        for label, question, tool in CASES:
            with self.subTest(label):
                self.assertIn(tool, registry.triggered(question, ALL), question)

    def test_voice_registers_every_one_of_those_tools(self):
        for label, _question, tool in CASES:
            with self.subTest(label):
                self.assertNotIn(tool, VOICE_EXCLUDED)          # voice gets the same tool objects as chat except the three write tools

    def test_outside_world_research_still_goes_to_deep(self):
        for question in ("What's the latest news on electric cars?", "Research the newest rules for the UK skilled worker visa", "latest iPhone price"):
            with self.subTest(question):
                self.assertEqual(router.classify(question)[0], "deep", question)

    def test_the_connected_account_tool_is_a_google_tool(self):
        self.assertIn("connected_account", [t.name for t in GOOGLE_TOOLS])


class ConnectedAccountTests(unittest.IsolatedAsyncioTestCase):
    async def run_tool(self, rows):
        with patch("backend.connections.store.list_for_user", return_value=rows):
            return await connected_account.ainvoke({"user_id": A})

    async def test_it_returns_the_address_of_the_connected_account(self):
        out = await self.run_tool([
            {"provider": "google_gmail", "status": "connected", "account_email": "me@example.test"},
            {"provider": "google_drive", "status": "connected", "account_email": "me@example.test"},
        ])
        self.assertIn("me@example.test", out)
        self.assertEqual(out.count("me@example.test"), 1)
        self.assertIn("(Drive, Gmail)", out)

    async def test_with_nothing_connected_it_says_so_instead_of_inventing_an_address(self):
        out = await self.run_tool([{"provider": "google_gmail", "status": "pending", "account_email": None}])
        self.assertIn("No Google account is connected", out)
        self.assertNotIn("@", out)

    async def test_a_database_error_is_reported_plainly(self):
        with patch("backend.connections.store.list_for_user", side_effect=RuntimeError("down")):
            out = await connected_account.ainvoke({"user_id": A})
        self.assertIn("could not read", out)


if __name__ == "__main__":
    unittest.main()
