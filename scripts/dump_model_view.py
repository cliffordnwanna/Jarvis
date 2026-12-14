"""Dump what the model receives from a code tree: the static system prompt, every tool schema as sent to OpenAI, and the request
parameters build_graph's chat model sends. usage: python dump_model_view.py <repo root> <out.json>. Runs no network call."""
import json, sys
import dotenv
dotenv.load_dotenv = lambda *a, **k: False
root, out = sys.argv[1], sys.argv[2]
sys.path.insert(0, root)

captured = []
import langchain_openai
_Orig = langchain_openai.ChatOpenAI


class Spy(_Orig):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        captured.append(self)


langchain_openai.ChatOpenAI = Spy
from backend import agent  # noqa: E402
agent.ChatOpenAI = Spy
from langchain_core.messages import HumanMessage, SystemMessage  # noqa: E402
from langchain_core.utils.function_calling import convert_to_openai_tool  # noqa: E402
from backend.tools.registry import request_more_tools  # noqa: E402

agent.build_graph()
llm = captured[-1]
tools = [convert_to_openai_tool(t) for t in agent.ALL_TOOLS] + [convert_to_openai_tool(request_more_tools)]
payload = llm._get_request_payload([SystemMessage(content=agent.BASE_SYSTEM_PROMPT), HumanMessage(content="hello")], tools=tools)
params = {k: v for k, v in payload.items() if k not in ("messages", "tools")}
json.dump({"prompt": agent.BASE_SYSTEM_PROMPT, "tool_names": [t.name for t in agent.ALL_TOOLS], "tools": payload["tools"],
           "messages": payload["messages"], "params": params}, open(out, "w", encoding="utf-8"), indent=1, sort_keys=True, ensure_ascii=False, default=str)
