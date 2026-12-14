"""Output caps: GPT-5 models reject `max_tokens` on Chat Completions and need `max_completion_tokens`.

Two layers:
1. A source scan: no call site in backend/ passes `max_tokens=` to a model client, and no dict sent to one
   has a "max_tokens" key, except the Mem0 config (Mem0's own option name, translated by Mem0; checked below).
2. The payloads really built for the deployed model names: the agent's ChatOpenAI and Mem0's OpenAI LLM.
"""
import ast
import os
import pathlib
import unittest

from langchain_core.messages import HumanMessage

from backend.tests import support  # noqa: F401  (offline environment: placeholder keys, no network)
from backend.models import out_limit

BACKEND = pathlib.Path(__file__).resolve().parents[1]
MODEL_CALLS = {"ChatOpenAI", "AzureChatOpenAI", "create", "LLM", "stream", "parse"}
# Files allowed a "max_tokens" dict key, and why. Anything else fails.
DICT_KEY_ALLOWED = {
    "models.py": "out_limit() itself: returns max_tokens only for pre-GPT-5 models",
    "memory/mem0_client.py": "Mem0's own config option; Mem0 sends max_completion_tokens for gpt-5 (tested below)",
}


def _call_name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")


def _scan():
    kwarg_hits, key_hits = [], []
    for path in BACKEND.rglob("*.py"):
        rel = path.relative_to(BACKEND).as_posix()
        if rel.startswith(("tests/", "venv/")) or "/site-packages/" in rel:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node) in MODEL_CALLS:
                if any(k.arg == "max_tokens" for k in node.keywords):
                    kwarg_hits.append(f"{rel}:{node.lineno}")
            if isinstance(node, ast.Dict):
                for k in node.keys:
                    if isinstance(k, ast.Constant) and k.value == "max_tokens" and rel not in DICT_KEY_ALLOWED:
                        key_hits.append(f"{rel}:{k.lineno}")
    return kwarg_hits, key_hits


class SourceScan(unittest.TestCase):
    def test_no_model_call_passes_max_tokens(self):
        kwarg_hits, key_hits = _scan()
        self.assertEqual(kwarg_hits, [], "use **out_limit(model, n) instead of max_tokens=")
        self.assertEqual(key_hits, [], "use out_limit(model, n) instead of a 'max_tokens' key")

    def test_scan_catches_a_planted_call(self):
        tree = ast.parse("ChatOpenAI(model='gpt-5.4-mini', max_tokens=10)\nclient.chat.completions.create(max_tokens=5)")
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and _call_name(n) in MODEL_CALLS]
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(any(k.arg == "max_tokens" for k in c.keywords) for c in calls))


class Payloads(unittest.TestCase):
    def test_out_limit(self):
        for m in ("gpt-5.4-mini", "gpt-5.4-nano", "openai/gpt-5.5", "o3-mini"):
            self.assertEqual(out_limit(m, 7), {"max_completion_tokens": 7}, m)
        self.assertEqual(out_limit("gpt-4o-mini", 7), {"max_tokens": 7})

    def test_agent_payload_has_max_completion_tokens_only(self):
        from backend import agent
        llm = agent.make_chat_llm(api_key="sk-test-not-real")
        payload = llm._get_request_payload([HumanMessage(content="hi")])
        self.assertEqual(payload["model"], agent.CHAT_MODEL)
        self.assertNotIn("max_tokens", payload)
        self.assertEqual(payload["max_completion_tokens"], agent.AGENT_MAX_OUTPUT)

    def test_agent_payload_for_each_supported_model(self):
        from langchain_openai import ChatOpenAI
        for m in ("gpt-5.4-mini", "gpt-5.4-nano", "gpt-4o-mini"):
            llm = ChatOpenAI(model=m, api_key="sk-test-not-real", **out_limit(m, 99))
            payload = llm._get_request_payload([HumanMessage(content="hi")])
            self.assertNotIn("max_tokens", payload, m)
            self.assertEqual(payload["max_completion_tokens"], 99, m)

    def test_mem0_sends_max_completion_tokens_for_gpt5(self):
        try:
            from mem0.configs.llms.openai import OpenAIConfig
            from mem0.llms.openai import OpenAILLM
        except Exception as exc:  # pragma: no cover - mem0 is a hard dependency of the API
            self.fail(f"mem0 import failed: {exc}")
        for m in ("gpt-5.4-mini", "gpt-5.4-nano"):
            llm = OpenAILLM(OpenAIConfig(model=m, api_key="sk-test-not-real", temperature=0.1, max_tokens=2000))
            params = llm._get_supported_params(messages=[{"role": "user", "content": "hi"}])
            self.assertNotIn("max_tokens", params, m)
            self.assertEqual(params.get("max_completion_tokens"), 2000, m)


if __name__ == "__main__":
    unittest.main()
