"""Stale-goal nudges (2026-12-14: 19 in 7 days): at most ONE goal nudge a day, for the most important stale goal, and never the same goal
twice within 7 days. Offline."""
import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from backend.tests.support import A, Database, install_database
from backend import nudge_engine

NOW = datetime.now(timezone.utc)
G1, G2, G3 = ("50000000-0000-4000-8000-00000000000" + str(i) for i in (1, 2, 3))


def goal(gid, title, days, urgency="medium"):
    return {"id": gid, "title": title, "urgency": urgency, "status": "active", "last_touched_at": (NOW - timedelta(days=days)).isoformat()}


def world(goals):
    return {"environment": {"weather": {}}, "goals": {"active_goals": goals}}


class GoalNudges(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.db.rows["nudge_history"] = []
        install_database(self, self.db)
        self.sent = []

        def fake_notify(user_id, kind, subject, text, urgency="medium", **kw):
            self.sent.append((kind, subject, text))
            self.db.rows["nudge_history"].append({"id": f"n{len(self.sent)}", "user_id": user_id, "nudge_type": kind, "subject_key": subject,
                                                   "message": text, "delivered_at": kw.get("now", NOW).isoformat()})
            return SimpleNamespace(status="created")
        self.enterContext(patch.object(nudge_engine.notify, "notify", fake_notify))

    def run_engine(self, goals, now=NOW):
        with patch.object(nudge_engine, "_now", return_value=now):
            return asyncio.run(nudge_engine.evaluate_nudges(world(goals), A))

    def test_only_the_most_important_stale_goal_gets_a_nudge(self):
        goals = [goal(G1, "Read more", 20, "low"), goal(G2, "Ship JARVIS", 9, "high"), goal(G3, "Run 10k", 30, "medium")]
        self.run_engine(goals)
        self.assertEqual([s[1] for s in self.sent], [f"goal:{G2}"], "high urgency first, one nudge")

    def test_one_goal_nudge_a_day_and_each_goal_at_most_weekly(self):
        goals = [goal(G1, "Read more", 20, "medium"), goal(G2, "Ship JARVIS", 9, "high")]
        self.run_engine(goals)
        self.run_engine(goals, NOW + timedelta(hours=5))                 # same day: nothing more
        self.assertEqual(len(self.sent), 1)
        self.run_engine(goals, NOW + timedelta(days=1))                  # next day: the next goal (G2 had its weekly nudge)
        self.assertEqual([s[1] for s in self.sent], [f"goal:{G2}", f"goal:{G1}"])
        for d in range(2, 7):                                            # both nudged this week: quiet until 7 days have passed
            self.run_engine(goals, NOW + timedelta(days=d))
        self.assertEqual(len(self.sent), 2)
        self.run_engine(goals, NOW + timedelta(days=7, hours=1))
        self.assertEqual(self.sent[-1][1], f"goal:{G2}")

    def test_old_rows_without_subject_key_count_by_title(self):
        self.db.rows["nudge_history"].append({"id": "old", "user_id": A, "nudge_type": "goal", "subject_key": None,
                                              "message": "You haven't made progress on 'Ship JARVIS' in 8 days. Want to pick it up?",
                                              "delivered_at": (NOW - timedelta(days=3)).isoformat()})
        self.run_engine([goal(G2, "Ship JARVIS", 9, "high")], NOW + timedelta(days=1))
        self.assertEqual(self.sent, [])

    def test_fresh_goals_get_nothing(self):
        self.run_engine([goal(G1, "Read more", 2)])
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
