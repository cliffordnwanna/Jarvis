import unittest
from unittest.mock import MagicMock, patch

from backend.agent import BASE_SYSTEM_PROMPT
from backend.memory import mem0_client
from backend.memory import tools as memory_tools
from backend.tools import relationship_tools


class DedupeTests(unittest.TestCase):
    def test_exact_and_punctuation_variants_collapse_keeping_highest_rank(self):
        rows = [{"id": "a", "memory": "User's sister's name is Obiageli Cherry Nwanna."},
                {"id": "b", "memory": "users sisters name is obiageli cherry nwanna"},
                {"id": "c", "memory": "User’s sister’s name is Obiageli Cherry Nwanna"},
                {"id": "d", "memory": "User's sister works at Duchess International Hospital."}]
        out = mem0_client.dedupe_results(rows, 5)
        self.assertEqual([r["id"] for r in out], ["a", "d"])

    def test_paraphrases_stay_distinct_and_order_is_preserved(self):
        rows = [{"id": str(i), "memory": f"distinct fact number {i}"} for i in range(8)]
        self.assertEqual([r["id"] for r in mem0_client.dedupe_results(rows, 5)], ["0", "1", "2", "3", "4"])

    def test_blank_memories_are_dropped(self):
        self.assertEqual(mem0_client.dedupe_results([{"id": "x", "memory": "  ."}, {"id": "y", "memory": "real"}], 5), [{"id": "y", "memory": "real"}])

    def test_search_deduped_overfetches_then_truncates_and_never_writes(self):
        fake = MagicMock()
        fake.search.return_value = {"results": [{"id": str(i), "memory": "same fact" if i < 10 else f"other {i}"} for i in range(15)]}
        with patch.object(mem0_client, "get_memory", return_value=fake):
            out = mem0_client.search_deduped("q", "user-1", 5)
        fake.search.assert_called_once_with("q", filters={"user_id": "user-1"}, top_k=15)
        self.assertEqual(len(out["results"]), 5)
        self.assertEqual(out["results"][0]["memory"], "same fact")
        self.assertEqual(sum(r["memory"] == "same fact" for r in out["results"]), 1)
        fake.add.assert_not_called()
        fake.delete.assert_not_called()


class RoutingTextTests(unittest.TestCase):
    def test_prompt_checks_both_sources_before_saying_unknown(self):
        self.assertIn("BOTH places", BASE_SYSTEM_PROMPT)
        self.assertIn("ONLY after BOTH sources come up empty", BASE_SYSTEM_PROMPT)
        self.assertIn("search_my_memory", BASE_SYSTEM_PROMPT)

    def test_old_empty_means_unknown_rule_is_gone(self):
        self.assertNotIn("say you have no information on that person yet", BASE_SYSTEM_PROMPT)
        self.assertNotIn('If results contain type="empty"', BASE_SYSTEM_PROMPT)
        self.assertNotIn("ALWAYS call hybrid_search_notes FIRST", BASE_SYSTEM_PROMPT)

    def test_abstention_guard_for_missing_fields_is_kept(self):
        self.assertIn("NEVER invent facts about people", BASE_SYSTEM_PROMPT)
        self.assertIn("that detail isn't recorded", BASE_SYSTEM_PROMPT)

    def test_tool_descriptions_no_longer_steer_people_to_one_store(self):
        notes = relationship_tools.hybrid_search_notes_tool.description
        self.assertNotIn("ALWAYS CALL THIS before answering any question about a person", notes)
        self.assertIn("search_my_memory", notes)
        mem = memory_tools.search_my_memory.description
        self.assertNotIn("Do NOT use this for questions about specific people", mem)
        self.assertIn("People:", mem)


if __name__ == "__main__":
    unittest.main()
