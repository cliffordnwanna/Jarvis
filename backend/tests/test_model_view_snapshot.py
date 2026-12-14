"""With every new feature flag unset, the model must see exactly what production saw: the system prompt, every tool schema as sent to
OpenAI (names, descriptions, arguments, order) and the request parameters (model, stream, max_completion_tokens).

fixtures/model_view_expected.json was dumped from production's code (main at da3ba1a, before Batches 1-3) by scripts/dump_model_view.py,
with gpt-5.4-mini, Google configured, JARVIS_PORTFOLIO=1 and DRIVE_V2 / NOTION_MCP / NOTION_RAW_TOOLS unset. This test dumps the current tree
the same way in a fresh interpreter and compares. A deliberate prompt or tool change regenerates the fixture (and needs the frozen eval).
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPECTED = pathlib.Path(__file__).resolve().parent / "fixtures" / "model_view_expected.json"
ENV = {
    "OPENAI_API_KEY": "placeholder", "GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "cs", "JARVIS_PORTFOLIO": "1", "PORTFOLIO_TOKEN_KEY": "k" * 40,
    "SUPABASE_URL": "https://x.invalid", "SUPABASE_SERVICE_ROLE_KEY": "x", "SUPABASE_ANON_KEY": "x", "DATABASE_URL": "postgresql://p:x@db.invalid:5432/p",
    "MEM0_TELEMETRY": "false", "JARVIS_CHAT_MODEL": "gpt-5.4-mini", "APP_ENV": "production",
}
SYSTEM = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LOCALAPPDATA",
          "APPDATA", "PROGRAMDATA", "PROGRAMFILES", "OS", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL"}


def dump() -> dict:
    env = {k: v for k, v in os.environ.items() if k.upper() in SYSTEM}       # no DRIVE_V2 / NOTION_MCP / NOTION_RAW_TOOLS, no .env
    env.update(ENV)
    with tempfile.TemporaryDirectory() as cwd:
        out = os.path.join(cwd, "view.json")
        done = subprocess.run([sys.executable, str(ROOT / "scripts" / "dump_model_view.py"), str(ROOT), out], env=env, cwd=cwd,
                              capture_output=True, text=True, timeout=240)
        if done.returncode != 0:
            raise AssertionError(done.stderr[-3000:])
        return json.loads(pathlib.Path(out).read_text(encoding="utf-8"))


class ModelViewSnapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
        cls.actual = dump()

    def test_system_prompt_is_byte_identical(self):
        self.assertEqual(self.actual["prompt"], self.expected["prompt"])
        self.assertEqual(self.actual["messages"], self.expected["messages"])

    def test_tool_schemas_are_byte_identical_and_in_the_same_order(self):
        self.assertEqual(self.actual["tool_names"], self.expected["tool_names"])
        for got, want in zip(self.actual["tools"], self.expected["tools"]):
            self.assertEqual(got, want, want["function"]["name"])
        self.assertEqual(len(self.actual["tools"]), len(self.expected["tools"]))

    def test_request_parameters_are_unchanged(self):
        self.assertEqual(self.actual["params"], self.expected["params"])
        self.assertEqual(self.actual["params"]["max_completion_tokens"], 2048)
        self.assertNotIn("max_tokens", self.actual["params"])


if __name__ == "__main__":
    unittest.main()
