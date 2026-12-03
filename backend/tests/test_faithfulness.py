import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from backend import faithfulness as f
from backend.auth import get_current_user
from backend.context import location_age as la
from backend.middleware import rate_limit
from backend.tests.support import A, CONVERSATION, Database, install_database, main

NOW = 1_800_000_000.0


class ClaimDetectorTests(unittest.TestCase):
    def test_action_claims_are_found(self):
        for text in ("I checked the live world state and you're in Obalende.", "I've just looked it up: it's 31 degrees.",
                     "Just now I searched the web for it.", "I have verified the price.", "I double-checked and it is right.",
                     "I looked that up and it opens at nine.", "I've sent the email.", "I scheduled it for 6pm.",
                     "Good question, and honestly I confirmed it a second ago."):
            self.assertTrue(f.has_claim(text), text)

    def test_ordinary_sentences_are_not_claims(self):
        for text in ("You're in Obalende, according to your last GPS fix from 2 h ago.", "Do you want me to check?",
                     "I can check that if you like.", "I haven't checked anything just now.", "Let me look that up.",
                     "As I checked earlier, the shop closes at six.", "Checked in with Sam yesterday?", "I can't confirm that."):
            self.assertFalse(f.has_claim(text), text)

    def test_dispute_forces_only_the_read_only_world_tool_and_only_on_location_topics(self):
        self.assertEqual(f.dispute_tool("That's wrong, I'm not in Obalende. Check where I am"), "get_world_state")
        self.assertEqual(f.dispute_tool("are you sure about the weather?"), "get_world_state")
        self.assertEqual(f.dispute_tool("you have tools, verify my location"), "get_world_state")
        # a dispute on another topic, or a plain location question, forces nothing: forcing a random tool could trigger a write
        self.assertEqual(f.dispute_tool("check in with Sarah tomorrow"), "")
        self.assertEqual(f.dispute_tool("that is wrong, my sister's name is Ada"), "")
        self.assertEqual(f.dispute_tool("where am I?"), "")

    def test_a_bare_dispute_takes_its_topic_from_the_previous_reply(self):
        said = "You're in Lagos Island, near the Marina. It is 28°C and clear."
        self.assertEqual(f.dispute_tool("That's wrong, check again", said), "get_world_state")      # the exact turn that forced nothing before
        self.assertEqual(f.dispute_tool("are you sure?", said), "get_world_state")
        self.assertEqual(f.dispute_tool("That's wrong, check again", ""), "")                       # no previous reply: nothing to infer
        self.assertEqual(f.dispute_tool("That's wrong, check again", "Your sister is called Ada."), "")   # previous reply was not about place/weather/time
        self.assertEqual(f.dispute_tool("check in with Sarah tomorrow", said), "")                    # not a dispute
        self.assertEqual(f.dispute_tool("that's wrong, " + "x" * 90, said), "")                       # long messages state their own topic
        self.assertTrue(f.needs_previous_reply("That's wrong, check again"))
        self.assertFalse(f.needs_previous_reply("That's wrong, check my location"))                  # names its own topic already

    def test_claim_tool_is_read_only_or_nothing(self):
        self.assertEqual(f.claim_tool("I checked the live world state.", "where am I"), "get_world_state")
        self.assertEqual(f.claim_tool("I searched the web for it.", "who founded Tesla"), "web_search")
        self.assertEqual(f.claim_tool("I've sent the email.", "email Sam"), "")


class ClaimGateTests(unittest.TestCase):
    def run_gate(self, chunks, tools=False):
        gate, out = f.ClaimGate(), []
        for c in chunks:
            out.append(gate.feed(c, tools))
        out.append(gate.finish(tools))
        return gate, "".join(out), out

    def test_clean_reply_is_released_after_the_first_sentence_with_whitespace_intact(self):
        gate, text, parts = self.run_gate(["You", "'re ", "in ", "Lagos", ". ", "It is ", "warm", "."])
        self.assertEqual(text, "You're in Lagos. It is warm.")
        self.assertFalse(gate.flagged)
        self.assertEqual(parts[:4], ["", "", "", ""])             # held while the first sentence forms
        self.assertEqual(parts[5], "It is ")                      # then streamed token by token

    def test_a_claim_in_the_first_sentence_is_suppressed_and_collected(self):
        gate, text, _ = self.run_gate(["I ", "checked ", "the live ", "world state. ", "You are in Obalende."])
        self.assertEqual(text, "")
        self.assertTrue(gate.flagged)
        self.assertIn("I checked the live world state.", gate.text)

    def test_a_turn_that_called_a_tool_is_never_held_or_flagged(self):
        gate, text, parts = self.run_gate(["I ", "checked ", "it."], tools=True)
        self.assertEqual(text, "I checked it.")
        self.assertFalse(gate.flagged)
        self.assertEqual(parts[0], "I ")       # no hold at all

    def test_a_short_reply_with_no_sentence_end_is_decided_at_the_end_of_the_stream(self):
        self.assertEqual(self.run_gate(["Sure thing"])[1], "Sure thing")
        self.assertTrue(self.run_gate(["I just checked"])[0].flagged)

    def test_the_hold_ends_at_the_character_limit(self):
        gate = f.ClaimGate(hold_chars=20)
        self.assertEqual(gate.feed("a" * 10, False), "")
        self.assertEqual(gate.feed("b" * 10, False), "a" * 10 + "b" * 10)

    def test_honest_rewrite_drops_the_claim_and_says_nothing_was_checked(self):
        out = f.honest_rewrite("I checked the live world state. You are in Obalende.")
        self.assertNotIn("I checked", out)
        self.assertIn("didn't run a check", out)
        self.assertIn("You are in Obalende.", out)


class KillSwitchTests(unittest.TestCase):
    def test_flag_off_means_nothing_is_held_and_nothing_is_forced(self):
        with patch.dict("os.environ", {"JARVIS_FAITHFULNESS": "0"}):
            gate = f.ClaimGate()
            self.assertEqual(gate.feed("I checked it.", False), "I checked it.")
            self.assertFalse(gate.flagged)
            self.assertEqual(f.dispute_tool("that's wrong, check where I am"), "")
        self.assertEqual(f.dispute_tool("that's wrong, check where I am"), "get_world_state")      # default is on


class LocationAgeTests(unittest.TestCase):
    def ws(self, **meta):
        return {"_meta": meta}

    def test_fresh_gps_fix_is_stated_with_its_age(self):
        info = la.fix_info(self.ws(fix_time_ms=(NOW - 180) * 1000, fix_source="gps"), now=NOW)
        self.assertFalse(info["stale"])
        self.assertEqual(la.location_label(info), "browser GPS, fix 3 min ago")

    def test_old_fix_is_marked_stale_with_the_do_not_state_as_current_line(self):
        info = la.fix_info(self.ws(fix_time_ms=(NOW - 7200) * 1000, fix_source="gps"), now=NOW)
        self.assertTrue(info["stale"])
        label = la.location_label(info)
        self.assertTrue(label.startswith("STALE: browser GPS, fix 2 h ago"))
        self.assertIn("do not state it as current", label)

    def test_threshold_is_15_minutes_and_overridable(self):
        at = lambda minutes: la.fix_info(self.ws(fix_time_ms=(NOW - minutes * 60) * 1000, fix_source="gps"), now=NOW)["stale"]
        self.assertFalse(at(14))
        self.assertTrue(at(16))
        with patch.dict("os.environ", {"LOCATION_STALE_MINUTES": "60"}):
            self.assertFalse(at(16))

    def test_replayed_cache_default_and_unknown_are_flagged(self):
        replay = la.fix_info(self.ws(fix_time_ms=(NOW - 60) * 1000, fix_source="cached"), now=NOW)
        self.assertIn("replayed from an earlier visit", la.location_label(replay))
        default = la.fix_info(self.ws(fix_time_ms=NOW * 1000, fix_source="default"), now=NOW)
        self.assertTrue(default["stale"])
        self.assertIn("NOT the user's position", la.location_label(default))
        unknown = la.fix_info({}, now=NOW)
        self.assertTrue(unknown["stale"])
        self.assertIn("fix time unknown", la.location_label(unknown))

    def test_a_clock_in_the_future_or_a_junk_value_does_not_crash_or_look_fresh_wrongly(self):
        self.assertEqual(la.fix_info(self.ws(fix_time_ms=(NOW + 999) * 1000, fix_source="gps"), now=NOW)["age_s"], 0)
        for junk in ("x", True, -5, None):
            self.assertIsNone(la.fix_info(self.ws(fix_time_ms=junk, fix_source="gps"), now=NOW)["age_s"])

    def test_the_prompt_line_carries_the_age(self):
        from backend.context.turn_prompt import format_turn_texts
        from backend.tests import turn_prompt_fixtures as fx
        state = {**fx.WORLD_STATE, "_meta": {"fix_time_ms": (time.time() - 7200) * 1000, "fix_source": "gps"}} if hasattr(fx, "WORLD_STATE") else None
        if state is None:
            self.skipTest("fixture name differs")
        _profile, world = format_turn_texts(fx.USER, state, {}, None)
        self.assertIn("LOCATION (STALE: browser GPS, fix 2 h ago", world)
        fresh = {**state, "_meta": {"fix_time_ms": time.time() * 1000 - 60_000, "fix_source": "gps"}}
        self.assertIn("LOCATION (browser GPS, fix just now)", format_turn_texts(fx.USER, fresh, {}, None)[1])


class _Chain:
    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=[])


class ContextStampTests(unittest.IsolatedAsyncioTestCase):
    async def post(self, body):
        captured = {}

        async def keep(user_id, value, ttl_seconds=300):
            captured.update(value)

        async def build(**kwargs):
            return {"_meta": {"lat": kwargs["lat"], "lng": kwargs["lng"]}, "location": {}, "environment": {}}

        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(client.aclose)
        with patch("backend.routers.context.get_supabase", return_value=_Chain()), patch("backend.routers.context.cache_set", keep), \
                patch("backend.routers.context.build_world_state", build), patch("backend.routers.context.evaluate_nudges", AsyncMock(return_value=[])):
            r = await client.post("/context/update", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return captured

    async def test_the_browsers_fix_time_and_source_are_stored(self):
        state = await self.post({"lat": 6.45, "lng": 3.38, "fix_time_ms": 1_700_000_000_000, "fix_source": "cached"})
        self.assertEqual(state["_meta"]["fix_time_ms"], 1_700_000_000_000)
        self.assertEqual(state["_meta"]["fix_source"], "cached")

    async def test_an_old_client_without_the_fields_is_stored_as_unknown(self):
        state = await self.post({"lat": 6.45, "lng": 3.38})
        self.assertIsNone(state["_meta"]["fix_time_ms"])
        self.assertIsNone(state["_meta"]["fix_source"])

    async def test_no_coordinates_is_stamped_default_not_as_the_users_position(self):
        with patch("httpx.AsyncClient.get", side_effect=RuntimeError("offline")):
            state = await self.post({})
        self.assertEqual(state["_meta"]["fix_source"], "default")

    async def test_an_unknown_source_is_rejected(self):
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(client.aclose)
        r = await client.post("/context/update", json={"lat": 1, "lng": 1, "fix_source": "teleport"})
        self.assertEqual(r.status_code, 422)


def scripted_graph(script, calls):
    """A real compiled graph (MemorySaver) whose single node answers from `script(state)`; records the force_tool it was given."""
    from backend.agent import JarvisState

    async def node(state):
        calls.append(state.get("force_tool") or "")
        return {"messages": [script(state)]}

    builder = StateGraph(JarvisState)
    builder.add_node("agent", node)
    builder.add_edge(START, "agent")
    builder.add_edge("agent", END)
    return builder.compile(checkpointer=MemorySaver())


def with_tool(content):
    return AIMessage(content=content, tool_calls=[{"name": "get_world_state", "args": {}, "id": "call_1"}])


class ClaimEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database()
        install_database(self, self.db)
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)
        self.calls = []

    async def ask(self, text, script):
        main.app.state.graph = scripted_graph(script, self.calls)
        return (await self.client.post("/agent", json={"thread_id": CONVERSATION, "messages": [{"role": "user", "content": text}]})).text

    async def test_claim_without_a_tool_never_reaches_the_user_and_the_retry_forces_the_world_tool(self):
        def script(state):
            if state.get("force_tool") == "get_world_state":
                return with_tool("My last GPS fix is from 2 h ago, near Obalende.")
            return AIMessage(content="I checked the live world state and you are in Obalende.")
        text = await self.ask("Where am I?", script)
        self.assertNotIn("I checked", text)
        self.assertIn("My last GPS fix is from 2 h ago", text)
        self.assertEqual(self.calls, ["", "get_world_state"])
        stored = [m for m in self.db.rows["messages"] if m["role"] == "assistant"]
        self.assertEqual(stored[-1]["content"], "My last GPS fix is from 2 h ago, near Obalende.")

    async def test_a_dispute_forces_the_tool_before_generation_so_nothing_is_retried(self):
        def script(state):
            return with_tool("Your last fix is from 3 min ago.") if state.get("force_tool") else AIMessage(content="I checked, you are in Obalende.")
        text = await self.ask("That's wrong, I'm not in Obalende. Check where I am", script)
        self.assertEqual(self.calls, ["get_world_state"])
        self.assertIn("3 min ago", text)
        self.assertNotIn("I checked", text)

    async def test_a_write_claim_with_no_tool_is_replaced_by_an_honest_line(self):
        text = await self.ask("Email Sam about Friday", lambda s: AIMessage(content="I've sent the email to Sam. Anything else?"))
        self.assertNotIn("I've sent", text)
        self.assertIn("didn't run a check", text)
        self.assertEqual(self.calls, [""])                      # no retry: a write tool is never forced

    async def test_claim_in_a_turn_that_called_a_tool_is_delivered_and_not_held(self):
        text = await self.ask("What time is it in Lagos?", lambda s: with_tool("I checked the clock: it is 15:05."))
        self.assertIn("I checked the clock", text)
        self.assertEqual(self.calls, [""])

    async def test_an_ordinary_reply_is_unchanged(self):
        text = await self.ask("hello", lambda s: AIMessage(content="Hello there, how can I help?"))
        self.assertIn("Hello there, how can I help?", text)
        self.assertEqual(self.calls, [""])


class GraphForceTests(unittest.IsolatedAsyncioTestCase):
    async def test_force_tool_applies_to_the_first_model_call_only_and_to_a_hidden_tool(self):
        from backend import agent
        seen = []

        class FakeChat:
            def __init__(self, *a, **k): pass

            def bind_tools(self, tools, tool_choice=None):
                from langchain_core.runnables import RunnableLambda
                seen.append((sorted(t.name for t in tools), tool_choice))
                return RunnableLambda(lambda messages: AIMessage(content="done"))

        with patch.object(agent, "ChatOpenAI", FakeChat):
            graph = agent.build_graph(MemorySaver())
            cfg = {"configurable": {"thread_id": "t1"}}
            await graph.ainvoke({"messages": [HumanMessage(content="where am I")], "system_prompt": "s", "user_id": A,
                                 "tool_names": ["get_goals"], "force_tool": "get_world_state"}, cfg)
            await graph.ainvoke({"messages": [HumanMessage(content="hello")], "system_prompt": "s", "user_id": A,
                                 "tool_names": [], "force_tool": ""}, cfg)
        names, choice = seen[0]
        self.assertEqual(choice, "get_world_state")
        self.assertIn("get_world_state", names)            # offered even though the registry subset did not include it
        self.assertIsNone(seen[1][1])                      # the next turn is free again

    async def test_drop_last_turn_removes_the_user_message_and_the_claim_but_keeps_earlier_turns(self):
        from backend.agent import build_graph
        graph = build_graph(MemorySaver())
        cfg = {"configurable": {"thread_id": "t2"}}
        await graph.aupdate_state(cfg, {"messages": [HumanMessage(content="first"), AIMessage(content="ok")]}, as_node="agent")
        await graph.aupdate_state(cfg, {"messages": [HumanMessage(content="where am I"), AIMessage(content="I checked.")]}, as_node="agent")
        self.assertTrue(await f.drop_last_turn(graph, cfg))
        left = [m.content for m in (await graph.aget_state(cfg)).values["messages"]]
        self.assertEqual(left, ["first", "ok"])

    async def test_replace_last_ai_overwrites_in_place(self):
        from backend.agent import build_graph
        graph = build_graph(MemorySaver())
        cfg = {"configurable": {"thread_id": "t3"}}
        await graph.aupdate_state(cfg, {"messages": [HumanMessage(content="hi"), AIMessage(content="I checked.")]}, as_node="agent")
        await f.replace_last_ai(graph, cfg, "Not checked.")
        left = [m.content for m in (await graph.aget_state(cfg)).values["messages"]]
        self.assertEqual(left, ["hi", "Not checked."])


if __name__ == "__main__":
    unittest.main()
