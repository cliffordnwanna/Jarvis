import unittest
from unittest.mock import patch

from backend.memory import preretrieve as pr

# The Run 1 Q12 failure: dad's birthday ranked above mum's.
Q12_ROWS = [
    {"memory": "User's mum's phone number is 08000000000."},
    {"memory": "User's dad's birthday is on May 14."},
    {"memory": "User's mum is Uju Nwanna, a lecturer. Her birthday is on August 22."},
    {"memory": "Nnenna's birthday is on September 17."},
]


class RelationTests(unittest.TestCase):
    def test_terms_and_possessives(self):
        self.assertEqual(pr.relations_in("When is my mum's birthday?"), ["mum"])
        self.assertEqual(pr.relations_in("Mom and Dad’s house"), ["mum", "dad"])
        self.assertEqual(pr.relations_in("What is the weather"), [])

    def test_substrings_do_not_match(self):
        self.assertEqual(pr.relations_in("a personal sonnet about brotherhood"), [])


class BlockTests(unittest.TestCase):
    def test_q12_dad_fact_is_fenced_off_from_mum_question(self):
        block = pr.format_block("When is my mum's birthday?", Q12_ROWS, [])
        mum_part, rest = block.split("FACTS ABOUT OTHER PEOPLE")
        self.assertIn("August 22", mum_part)
        self.assertNotIn("May 14", mum_part)
        self.assertIn("May 14", rest.split("FACTS WITH NO PERSON TAG")[0])
        self.assertIn("never use these", rest)

    def test_no_relationship_term_lists_everything_tagged(self):
        block = pr.format_block("Where do I work?", [{"memory": "User works at Acme."}], [])
        self.assertIn("User works at Acme.", block)
        self.assertNotIn("OTHER PEOPLE", block)

    def test_notes_are_included_and_error_rows_skipped(self):
        notes = [{"content": "Your sister loves jollof.", "type": "note"}, {"content": "boom", "type": "error"}]
        block = pr.format_block("Tell me about my sister", [], notes)
        self.assertIn("sister loves jollof", block)
        self.assertNotIn("boom", block)

    def test_asked_relation_with_no_facts_says_none_found(self):
        block = pr.format_block("What is my sister's name?", [{"memory": "User's dad is Chief."}], [])
        self.assertIn("(none found)", block)

    def test_empty_gives_empty_string(self):
        self.assertEqual(pr.format_block("hi", [], []), "")


class SwitchTests(unittest.IsolatedAsyncioTestCase):
    def test_default_on_and_zero_turns_off(self):
        with patch.dict("os.environ", {}, clear=False):
            import os
            os.environ.pop("JARVIS_PRERETRIEVE", None)
            self.assertTrue(pr.enabled())
        with patch.dict("os.environ", {"JARVIS_PRERETRIEVE": "0"}):
            self.assertFalse(pr.enabled())

    async def test_people_search_only_when_question_is_about_people(self):
        calls = []

        async def fake_mem(q, u, k):
            calls.append("mem")
            return []

        async def fake_notes(q, u):
            calls.append("notes")
            return []

        async def no_names(q, u):
            return False

        with patch.object(pr, "_mem0", fake_mem), patch.object(pr, "_notes", fake_notes), \
                patch.object(pr, "_names_mentioned", no_names):
            await pr.build_block("What's the weather?", "u")
            self.assertEqual(calls, ["mem"])
            calls.clear()
            await pr.build_block("When is my mum's birthday?", "u")
            self.assertEqual(sorted(calls), ["mem", "notes"])

    async def test_never_raises(self):
        async def boom(*a, **k):
            raise RuntimeError("x")

        with patch.object(pr, "_mem0", boom), patch.object(pr, "_names_mentioned", boom):
            self.assertEqual(await pr.build_block("my mum", "u"), "")


if __name__ == "__main__":
    unittest.main()
