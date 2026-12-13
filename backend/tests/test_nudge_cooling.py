"""'Relationship cooling' nudges are no longer generated (one per cooling contact per day buried the bell). Birthdays and the rest still are."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from backend import nudge_engine
from backend.tests.support import A


def db_with(people):
    inserted = []
    db = Mock()

    def table(name):
        q = Mock()
        for method in ("select", "eq", "is_", "in_", "gte", "lt", "limit", "maybe_single"):   # birthdays now go through notify()
            getattr(q, method).return_value = q
        q.not_ = q
        if name == "people":
            q.execute.return_value = SimpleNamespace(data=people)
        elif name == "nudge_history":
            q.execute.return_value = SimpleNamespace(data=[])        # nothing sent recently
            def insert(row):
                inserted.append(row)
                return SimpleNamespace(execute=lambda: SimpleNamespace(data=[{**row, "id": "n1"}]))
            q.insert.side_effect = insert
        else:
            q.execute.return_value = SimpleNamespace(data=[])
        return q

    db.table.side_effect = table
    return db, inserted


class CoolingNudgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_cooling_and_cold_contacts_produce_no_nudge(self):
        cooling = [{"id": "p1", "name": "Ada", "birthday": None, "strength_signal": "cooling", "contact_frequency_days": 14},
                   {"id": "p2", "name": "Obi", "birthday": None, "strength_signal": "cold", "contact_frequency_days": 30}]
        db, inserted = db_with(cooling)
        with patch.object(nudge_engine, "get_supabase", return_value=db):
            result = await nudge_engine.evaluate_nudges({}, A)
        self.assertEqual(result, [])
        self.assertEqual(inserted, [])
        self.assertFalse(any(r.get("nudge_type") == "relationship_cooling" for r in inserted))

    async def test_a_birthday_still_nudges(self):
        soon = datetime.now(timezone.utc) + timedelta(days=3)       # the engine nudges 7, 2, 1 and 0 whole days ahead; 3 days out is "in 2 days"
        people = [{"id": "p1", "name": "Ada", "birthday": f"1990-{soon.month:02d}-{soon.day:02d}", "strength_signal": "cooling", "contact_frequency_days": 14}]
        db, inserted = db_with(people)
        with patch.object(nudge_engine, "get_supabase", return_value=db):
            result = await nudge_engine.evaluate_nudges({}, A)
        self.assertEqual([n["nudge_type"] for n in result], ["relationship_birthday"])
        self.assertEqual([r["nudge_type"] for r in inserted], ["relationship_birthday"])


if __name__ == "__main__":
    unittest.main()
