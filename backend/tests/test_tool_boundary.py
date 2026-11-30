import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from backend.tests import test_phase1
from backend.tests.support import A, B, CONVERSATION
from backend import agent
from backend.db.checkpointer import owned_graph_config
from backend.memory import mem0_client, tools as memory_tools
from backend.tools.goal_tools import get_goals
from backend.voice.tool_adapter import _build_voice_tool
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class OutcomeModel(BaseChatModel):
    """Offline provider double; the production graph and ToolNode remain real."""
    tool_name: str = "save_to_memory"
    arguments: dict = {}
    observed: dict | list | None = None

    @property
    def _llm_type(self):
        return "offline-outcome-model"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if isinstance(messages[-1], ToolMessage):
            self.observed = json.loads(messages[-1].content)
            if isinstance(self.observed, dict):
                content = self.observed["detail"]
            else:
                content = json.dumps(self.observed)
            message = AIMessage(content=content)
        else:
            message = AIMessage(content="", tool_calls=[{
                "name": self.tool_name, "args": self.arguments, "id": "synthetic-call", "type": "tool_call",
            }])
        return ChatResult(generations=[ChatGeneration(message=message)])


class ToolBoundaryTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_phase1.Phase1Tests.asyncSetUp

    async def test_real_agent_injects_identity_and_returns_memory_outcomes(self):
        for payload, error, status in [
            ({"results": [{"id": "confirmed", "event": "ADD"}]}, None, "stored"),
            ({"results": []}, None, "no_change"),
            (None, RuntimeError("private provider detail"), "failed"),
        ]:
            model = OutcomeModel(arguments={"fact": "synthetic", "user_id": B})
            add = Mock(return_value=payload, side_effect=error)
            with self.subTest(status=status), patch.object(agent, "ChatOpenAI", return_value=model), patch.object(mem0_client, "get_memory", return_value=SimpleNamespace(add=add)):
                graph = agent.build_graph()
                config = await owned_graph_config(graph, CONVERSATION, A)
                result = await graph.ainvoke({"messages": [("user", "remember synthetic")], "user_id": A, "system_prompt": agent.BASE_SYSTEM_PROMPT}, config)
            self.assertEqual(add.call_args.kwargs["user_id"], A)
            self.assertEqual(model.observed["status"], status)
            self.assertEqual(result["messages"][-1].content, model.observed["detail"])
            self.assertNotIn("private provider detail", result["messages"][-1].content)

    async def test_both_adapters_ignore_tampered_identity_on_real_data_read(self):
        self.db.rows["goals"] = [
            {"id": "a", "user_id": A, "status": "active", "title": "A goal"},
            {"id": "b", "user_id": B, "status": "active", "title": "B private goal"},
        ]
        model = OutcomeModel(tool_name="get_goals", arguments={"user_id": B})
        with patch.object(agent, "ChatOpenAI", return_value=model):
            graph = agent.build_graph()
            result = await graph.ainvoke({"messages": [("user", "goals")], "user_id": A, "system_prompt": "offline"}, await owned_graph_config(graph, CONVERSATION, A))
        self.assertIn("A goal", result["messages"][-1].content)
        self.assertNotIn("B private goal", result["messages"][-1].content)
        voice = _build_voice_tool(get_goals, A)
        result = await voice({"user_id": B})
        self.assertEqual([row["title"] for row in result], ["A goal"])

    async def test_voice_memory_failure_is_not_acknowledged(self):
        add = Mock(side_effect=RuntimeError("private provider detail"))
        with patch.object(mem0_client, "get_memory", return_value=SimpleNamespace(add=add)):
            result = await _build_voice_tool(memory_tools.save_to_memory, A)({"fact": "synthetic", "user_id": B})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(add.call_args.kwargs["user_id"], A)

    async def test_every_user_scoped_tool_hides_identity_from_model(self):
        for tool in agent.ALL_TOOLS:
            if "user_id" in tool.args_schema.model_fields:
                with self.subTest(tool=tool.name):
                    self.assertNotIn("user_id", tool.tool_call_schema.model_json_schema()["properties"])
