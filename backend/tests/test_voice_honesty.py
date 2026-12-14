"""Voice must not claim what it cannot do (live voice test: "Yes, I can check your Google Drive", then "I have no Drive tool"; web searches in place of the
portfolio; a job title from old memory). Offline: pure functions plus the worker's per-turn hook with a stub turn context."""
import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from backend.agent import BASE_SYSTEM_PROMPT
from backend.voice import honesty

CHAT_ONLY = ["get_world_state", "web_search", "get_exchange_rate", "calculate", "create_reminder", "create_timer", "search_my_memory", "find_nearby_places"]
DRIVE = ["drive_search", "drive_read"]
ALL_CONNECTORS = ["portfolio_read", "gmail_search", "gmail_read", "calendar_list", "drive_search", "drive_read"]


class CapabilityTextTests(unittest.TestCase):
    def test_the_list_comes_from_the_registered_tools(self):
        with_drive = honesty.capabilities_text(CHAT_ONLY + DRIVE)
        without = honesty.capabilities_text(CHAT_ONLY)
        self.assertIn("Google Drive", with_drive.split("Not available")[0])
        self.assertNotIn("Google Drive", without.split("Not available")[0])
        self.assertIn("Not available in this session", without)
        self.assertIn("your Google Drive", without.split("Not available")[1])
        self.assertNotIn("your Google Drive", with_drive.split("Not available")[-1] if "Not available" in with_drive else "")

    def test_every_connector_is_named_when_registered_and_none_is_promised_when_not(self):
        full = honesty.capabilities_text(CHAT_ONLY + ALL_CONNECTORS)
        self.assertNotIn("Not available", full)
        for word in ("portfolio", "Gmail", "Calendar", "Drive"):
            self.assertIn(word, full)
        bare = honesty.capabilities_text(CHAT_ONLY)
        for word in ("portfolio", "Gmail", "Calendar", "Drive"):
            self.assertNotIn(word, bare.split("Not available")[0], word)

    def test_no_tools_at_all_says_so(self):
        self.assertIn("no tools", honesty.capabilities_text([]))

    def test_the_fixed_capability_paragraph_is_replaced_not_kept(self):
        self.assertIn("## Capabilities question", BASE_SYSTEM_PROMPT)         # drift guard: if the chat prompt changes, the removal pattern must follow
        out = honesty.with_session_capabilities(BASE_SYSTEM_PROMPT, CHAT_ONLY)
        self.assertNotIn("## Capabilities question", out)
        self.assertNotIn("Ask me anything", out)                              # the fixed list's last words
        self.assertIn("## What you can do (this session)", out)
        self.assertIn("## First-time user", out)                              # the sections around it are untouched


class ChatCapabilityTests(unittest.TestCase):
    def test_chat_prompt_lists_every_registered_tool_not_the_turn_subset(self):
        # Changed 2026-12-14: the per-turn subset made a tool that was not ranked in read as "not available" ("I can't check the internet").
        from backend import main

        tools = [SimpleNamespace(name=name) for name in ("get_world_state", "drive_search", "gmail_search")]
        with patch("backend.agent.ALL_TOOLS", tools):
            prompt = main._session_capabilities(BASE_SYSTEM_PROMPT, ["get_world_state", "drive_search"])
            fallback = main._session_capabilities(BASE_SYSTEM_PROMPT, [])

        available = prompt.split("Not available in this session")[0]
        self.assertIn("Google Drive", available)
        self.assertIn("Gmail", available, "registered but not offered this turn: still available (request_more_tools)")
        self.assertNotIn("I know your location, weather, and time", prompt)
        self.assertEqual(prompt, fallback)

    def test_web_search_is_never_a_substitute_for_the_owners_own_data(self):
        out = honesty.session_section(CHAT_ONLY)
        self.assertIn("Never use web_search in place of the owner's own data", out)
        self.assertIn("unless you called a tool in this turn", out)

    def test_the_portfolio_first_rule_only_exists_when_the_tool_does(self):
        self.assertIn("call portfolio_read first", honesty.session_section(CHAT_ONLY + ["portfolio_read"]))
        self.assertNotIn("call portfolio_read first", honesty.session_section(CHAT_ONLY))

    def test_a_title_from_memory_is_never_given_as_current_without_saying_so(self):
        connected = honesty.session_section(CHAT_ONLY + ["portfolio_read"])
        self.assertIn("portfolio is not connected yet", connected)            # the tool is registered but the owner has not connected it
        self.assertIn("may be out of date", connected)
        self.assertIn("may be out of date", honesty.session_section(CHAT_ONLY))   # no tool at all


class UnavailableSourceTests(unittest.TestCase):
    def test_asking_about_drive_without_a_drive_tool_gets_a_notice(self):
        for q in ("can you check Drive?", "can you check my Google Drive", "find my newest CV in my drive", "search my Google Drive for the invoice"):
            note = honesty.unavailable_notice(q, CHAT_ONLY)
            self.assertIn("Google Drive", note, q)
            self.assertIn("do not web-search", note)

    def test_nothing_to_warn_about_when_the_tool_is_registered(self):
        self.assertEqual(honesty.unavailable_notice("can you check Drive?", CHAT_ONLY + DRIVE), "")
        self.assertEqual(honesty.unavailable_notice("what is on my portfolio", CHAT_ONLY + ["portfolio_read"]), "")

    def test_each_source_has_its_own_notice(self):
        self.assertIn("LivePortfolio", honesty.unavailable_notice("what does my portfolio say about my job", CHAT_ONLY))
        self.assertIn("LivePortfolio", honesty.unavailable_notice("read my CV", CHAT_ONLY))
        self.assertIn("Gmail", honesty.unavailable_notice("what was my latest email", CHAT_ONLY))
        self.assertIn("Google Calendar", honesty.unavailable_notice("what is on my calendar tomorrow", CHAT_ONLY))

    def test_ordinary_speech_is_not_mistaken_for_a_source(self):
        for q in ("how long to drive to the airport", "I'll drive to work", "what is the weather", "remind me to call mum at 5", "what's my name"):
            self.assertEqual(honesty.unavailable_notice(q, CHAT_ONLY), "", q)


class DisputeAndClaimTests(unittest.TestCase):
    def test_a_disputed_location_makes_the_model_check_first(self):
        self.assertIn("get_world_state", honesty.dispute_instruction("that's wrong, where am I?"))
        self.assertIn("get_world_state", honesty.dispute_instruction("That's wrong, check again", "You're in Ikeja, 28 degrees."))

    def test_other_topics_force_nothing(self):
        self.assertEqual(honesty.dispute_instruction("that's wrong, who won the match"), "")
        self.assertEqual(honesty.dispute_instruction("That's wrong, check again", "Your sister is called Ada."), "")
        self.assertEqual(honesty.dispute_instruction("hello"), "")

    def test_a_claimed_check_with_no_tool_gets_one_correction(self):
        fix = honesty.claim_correction("I checked your Google Drive and found nothing.", tools_called=False)
        self.assertIn("no tool ran", fix)
        self.assertIn("otherwise say you cannot", fix)

    def test_no_correction_when_a_tool_ran_or_nothing_was_claimed(self):
        self.assertEqual(honesty.claim_correction("I checked your Google Drive and found nothing.", tools_called=True), "")
        self.assertEqual(honesty.claim_correction("You have two meetings tomorrow.", tools_called=False), "")
        self.assertEqual(honesty.claim_correction("As I checked earlier, it was sunny.", tools_called=False), "")

    def test_the_faithfulness_switch_turns_the_correction_off(self):
        with patch.dict(os.environ, {"JARVIS_FAITHFULNESS": "0"}):
            self.assertEqual(honesty.claim_correction("I searched the web.", tools_called=False), "")


class FakeTurn:
    def __init__(self):
        self.messages = []

    def add_message(self, role, content):
        self.messages.append((role, content))


class FakeMessage:
    def __init__(self, text):
        self.text_content = text


class WorkerTurnHookTests(unittest.TestCase):
    def run_turn(self, text, tool_names, last_reply=""):
        from backend import livekit_agent

        async def no_retrieval(*a, **k):
            return "", "off", 0

        agent = livekit_agent.JarvisVoiceAgent(instructions="x", user_id="u", tool_names=tool_names)
        agent.last_reply = last_reply
        agent.turn_tools = {"left_over_from_last_turn"}
        agent.corrected = True
        turn = FakeTurn()
        with patch("backend.voice.retrieval.retrieve_for_turn", no_retrieval):
            asyncio.run(agent.on_user_turn_completed(turn, FakeMessage(text)))
        return agent, turn

    def test_a_drive_question_without_a_drive_tool_gets_the_notice_and_state_resets(self):
        agent, turn = self.run_turn("can you check Drive?", CHAT_ONLY)
        self.assertEqual(len(turn.messages), 1)
        self.assertEqual(turn.messages[0][0], "system")
        self.assertIn("no tool for your Google Drive", turn.messages[0][1])
        self.assertEqual(agent.turn_tools, set())
        self.assertFalse(agent.corrected)

    def test_a_drive_question_with_the_tools_adds_nothing(self):
        _agent, turn = self.run_turn("can you check Drive?", CHAT_ONLY + DRIVE)
        self.assertEqual(turn.messages, [])

    def test_a_bare_dispute_uses_the_previous_reply(self):
        _agent, turn = self.run_turn("That's wrong, check again", CHAT_ONLY, last_reply="You're in Lekki, it is 29 degrees.")
        self.assertTrue(any("get_world_state" in m[1] for m in turn.messages))


if __name__ == "__main__":
    unittest.main()
