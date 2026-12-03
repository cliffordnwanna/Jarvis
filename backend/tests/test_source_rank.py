"""Latest/current-version questions prefer official primary domains, show dates, and let the newest dated source win."""
import unittest
from datetime import date

from backend import source_rank as s
from backend.research.graph import _authority


class LatestQueryTests(unittest.TestCase):
    def test_detects_latest_version_questions(self):
        for q in ("What is the latest version of Python?", "current Python release", "newest Node LTS version", "what version of Next.js is current",
                  "latest python", "most recent release of Django"):
            self.assertTrue(s.is_latest_query(q), q)
        for q in ("Who founded Tesla?", "Nigerian Naira to USD exchange rate today", "history of the Python language", "latest news about OpenAI"):
            self.assertFalse(s.is_latest_query(q), q)

    def test_official_domain_for_the_product_named(self):
        self.assertEqual(s.official_domain("What is the latest version of Python?"), "python.org")
        self.assertEqual(s.official_domain("latest Next.js release"), "nextjs.org")
        self.assertEqual(s.official_domain("latest monty python film"), "python.org")      # known limit: a crude keyword match; it only adds one extra search
        self.assertEqual(s.official_domain("latest release of my gardening app"), "")


class DateTests(unittest.TestCase):
    def test_dates_from_the_api_field_and_from_text(self):
        self.assertEqual(s.result_date({"published_date": "2026-10-07T00:00:00Z"}), (date(2026, 10, 7), "published"))
        self.assertEqual(s.result_date({"content": "Python 3.14.1 was released on December 2, 2025."}), (date(2025, 12, 2), "in text"))
        self.assertEqual(s.result_date({"title": "Release 14 Mar 2024"}), (date(2024, 3, 14), "in text"))
        self.assertEqual(s.result_date({"content": "no date here"}), (None, ""))
        self.assertIsNone(s.find_date("on 2026-02-31"))                                      # an impossible date is not a date

    def test_the_newest_date_in_a_page_is_used(self):
        self.assertEqual(s.find_date("3.13 released October 7, 2024; 3.14 released October 7, 2025"), date(2025, 10, 7))


class RankingTests(unittest.TestCase):
    blog = {"url": "https://someblog.com/python-3-12", "title": "Python 3.12 is the latest", "content": "Posted Oct 2, 2023. Python 3.12 is the latest."}
    old_docs = {"url": "https://docs.example.net/py", "title": "Old docs", "content": "Python 3.11 (2022-10-24)"}
    official = {"url": "https://www.python.org/downloads/", "title": "Download Python", "content": "Latest Python 3 Release - Python 3.14.1 (Dec 2, 2025)"}
    newer_official = {"url": "https://docs.python.org/3/whatsnew/", "title": "What's new", "content": "Python 3.15 released 2026-10-01"}

    def test_official_first_then_newest_dated(self):
        ranked = s.rank([self.blog, self.old_docs, self.official, self.newer_official], latest=True)
        self.assertEqual([r["url"] for r in ranked[:2]], [self.newer_official["url"], self.official["url"]])
        self.assertEqual(ranked[-1]["url"], self.old_docs["url"])

    def test_other_questions_keep_the_engine_order(self):
        results = [self.blog, self.official]
        self.assertEqual(s.rank(results, latest=False), results)

    def test_output_shows_host_date_and_the_rule(self):
        text = s.format_results([self.blog, self.official], latest=True, summary="Python 3.12 is the latest")
        self.assertIn("NEWEST dated source wins", text)
        self.assertIn("python.org — 2025-12-02 (in text)", text)
        self.assertIn("[official]", text)
        self.assertNotIn("Summary:", text)                    # the engine's own summary is where the stale version came from
        self.assertLess(text.index("python.org"), text.index("someblog.com"))

    def test_undated_results_are_marked(self):
        self.assertIn("date unknown", s.format_results([{"url": "https://x.org/a", "title": "t", "content": "c"}], latest=True))

    def test_research_graph_uses_the_shared_list(self):
        self.assertEqual(_authority("https://www.python.org/"), 2)
        self.assertEqual(_authority("https://nodejs.org/en"), 1)                 # only a .org here; product sites count as primary only for latest/current questions
        self.assertEqual(_authority("https://nodejs.org/en", True), 2)
        self.assertEqual(_authority("https://support.google.com/x"), 0)          # the list for ordinary questions is unchanged
        self.assertEqual(_authority("https://someblog.com/x"), 0)
        self.assertEqual(_authority("https://example.org/x"), 1)


if __name__ == "__main__":
    unittest.main()
