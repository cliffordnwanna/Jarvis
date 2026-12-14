"""TOOLS.md is generated from the tool registry (scripts/gen_tools_md.py). This fails when it is stale."""
import importlib.util
import pathlib
import unittest

from backend.tests import support  # noqa: F401  (offline environment)

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _generator():
    spec = importlib.util.spec_from_file_location("gen_tools_md", ROOT / "scripts" / "gen_tools_md.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ToolsMd(unittest.TestCase):
    def test_tools_md_matches_the_registry(self):
        expected = _generator().render()
        current = (ROOT / "TOOLS.md").read_text(encoding="utf-8").replace("\r\n", "\n")
        self.assertEqual(current, expected, "TOOLS.md is stale: run scripts/gen_tools_md.py")

    def test_every_registered_tool_is_in_a_group(self):
        from backend.agent import ALL_TOOLS, tool_groups
        grouped = {id(t) for _, tools in tool_groups() for t in tools}
        self.assertTrue({id(t) for t in ALL_TOOLS} <= grouped)
        for condition, tools in tool_groups():
            names = [t.name for t in tools]
            self.assertEqual(len(names), len(set(names)), f"a name repeats inside {condition}")
        self.assertEqual(len({t.name for t in ALL_TOOLS}), len(ALL_TOOLS), "two registered tools share a name")

    def test_no_tool_lets_the_model_supply_user_id(self):
        from backend.agent import tool_groups
        shown_properties = _generator().shown_properties
        for _, tools in tool_groups():
            for t in tools:
                shown = shown_properties(t)
                self.assertNotIn("user_id", shown, t.name)
                self.assertNotIn("messages", shown, t.name)

    def test_identity_section_says_injected(self):
        text = (ROOT / "TOOLS.md").read_text(encoding="utf-8")
        self.assertIn('InjectedState("user_id")', text)
        self.assertNotIn("instruction-enforced", text)


if __name__ == "__main__":
    unittest.main()
