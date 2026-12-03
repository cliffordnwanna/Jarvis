"""Location accuracy: stored with the fix, shown to the model, and an imprecise fix never names a neighbourhood."""
import time
import unittest
from unittest import mock

from backend.context.location_age import APPROX_M, fix_info, location_label
from backend.context.turn_prompt import format_turn_texts

USER = "00000000-0000-0000-0000-000000000001"


def state(accuracy, source="gps", district="Ipaja"):
    return {
        "temporal": {"timezone": "Africa/Lagos", "time_of_day": "morning"},
        "location": {"district": district, "city": "Lagos", "country": "Nigeria", "lat": 6.5, "lng": 3.3},
        "environment": {"weather": {}},
        "_meta": {"fix_time_ms": int(time.time() * 1000), "fix_source": source, "fix_accuracy_m": accuracy},
    }


class AccuracyTests(unittest.TestCase):
    def test_threshold_is_500_metres(self):
        self.assertEqual(APPROX_M, 500)
        self.assertFalse(fix_info(state(500))["imprecise"])
        self.assertTrue(fix_info(state(501))["imprecise"])
        self.assertTrue(fix_info(state(501))["approximate"])

    def test_missing_or_bad_accuracy_is_not_imprecise(self):
        for bad in (None, "12", True, -5):
            info = fix_info(state(bad))
            self.assertFalse(info["imprecise"], bad)
            self.assertIsNone(info["accuracy_m"], bad)

    def test_label_carries_accuracy_and_the_approximate_warning(self):
        self.assertIn("accuracy ±18 m", location_label(fix_info(state(18))))
        self.assertNotIn("APPROXIMATE", location_label(fix_info(state(18))))
        label = location_label(fix_info(state(4200)))
        self.assertIn("accuracy ±4.2 km", label)
        self.assertIn("APPROXIMATE", label)

    def test_imprecise_fix_drops_the_neighbourhood_from_the_prompt(self):
        _, text = format_turn_texts(USER, state(4200), {}, None)
        self.assertNotIn("Ipaja", text)
        self.assertIn("Lagos", text)
        _, precise = format_turn_texts(USER, state(18), {}, None)
        self.assertIn("Ipaja", precise)


class WorldStateToolTests(unittest.IsolatedAsyncioTestCase):
    async def _call(self, accuracy):
        from backend.tools import world_tools
        async def fake(_uid):
            return state(accuracy), 5.0
        with mock.patch.object(world_tools, "cache_get_with_age", fake):
            return await world_tools.get_world_state.coroutine(USER)

    async def test_imprecise_fix_hides_the_neighbourhood_from_the_tool_result(self):
        out = await self._call(4200)
        self.assertNotIn("district", out["location"])
        self.assertEqual(out["location"]["city"], "Lagos")
        self.assertTrue(out["location_fix"]["imprecise"])
        self.assertIn("APPROXIMATE", out["location_fix"]["label"])

    async def test_precise_fix_keeps_it(self):
        out = await self._call(18)
        self.assertEqual(out["location"]["district"], "Ipaja")


class McpImportFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_mcp_package_is_a_short_error_and_the_cause_is_logged(self):
        from backend.portfolio import mcp_client
        with mock.patch.object(mcp_client, "_IMPORT_ERROR", ImportError("No module named 'fake_dep'")):
            with self.assertLogs("backend.portfolio.mcp_client", level="ERROR") as logs:
                with self.assertRaises(mcp_client.PortfolioError) as ctx:
                    await mcp_client.call_tool("token", "list_projects")
        self.assertIn("fake_dep", "\n".join(logs.output))
        self.assertNotIn("fake_dep", str(ctx.exception))
        self.assertNotIn("token", str(ctx.exception).lower().replace("livePortfolio", ""))


if __name__ == "__main__":
    unittest.main()
