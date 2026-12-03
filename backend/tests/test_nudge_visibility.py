"""The bell must count recent nudges only: 326 undismissed rows from June onwards made it say "9+" forever. Nothing is deleted or dismissed."""
import unittest
from datetime import datetime, timedelta, timezone

import httpx

from backend.auth import get_current_user
from backend.middleware import rate_limit
from backend.tests.support import A, Database, install_database, main


class NudgeVisibilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_undismissed_nudges_are_not_listed_but_stay_in_the_table(self):
        db = Database()
        install_database(self, db)
        now = datetime.now(timezone.utc)
        db.rows["nudge_history"] = [
            {"id": "new", "user_id": A, "message": "recent", "delivered_at": (now - timedelta(hours=3)).isoformat(), "dismissed_at": None},
            {"id": "old", "user_id": A, "message": "morning briefing from July", "delivered_at": (now - timedelta(days=120)).isoformat(), "dismissed_at": None},
        ]
        main.app.dependency_overrides[get_current_user] = lambda: A
        self.addCleanup(main.app.dependency_overrides.clear)
        rate_limit._request_counts.clear()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False), base_url="http://offline.invalid")
        self.addAsyncCleanup(client.aclose)
        r = await client.get("/nudges")
        self.assertEqual([n["id"] for n in r.json()], ["new"])
        self.assertEqual(len(db.rows["nudge_history"]), 2)                       # nothing deleted
        self.assertTrue(all(n["dismissed_at"] is None for n in db.rows["nudge_history"]))   # nothing dismissed


if __name__ == "__main__":
    unittest.main()
