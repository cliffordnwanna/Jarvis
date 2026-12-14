"""deploy/db/migrate_010.py refuses to apply without a fresh, intact before-010 backup. Offline: temporary files, no database."""
import importlib.util
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("migrate_010", Path(__file__).resolve().parents[2] / "deploy" / "db" / "migrate_010.py")
migrate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(migrate)


class BackupGateTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def make(self, name="before-010-20261214-010000.json", users=({"id": "u"},)):
        path = self.dir / name
        path.write_text(json.dumps({"tables": {"users": list(users), "nudge_history": []}}), encoding="utf-8")
        path.with_suffix(".sha256").write_text(migrate.sha256(path) + "\n", encoding="utf-8")
        return path

    def test_a_fresh_intact_backup_passes(self):
        migrate.check_backup(self.make())

    def test_refusals(self):
        with self.assertRaises(SystemExit):
            migrate.check_backup(self.make(name="snapshot.json"))                     # not a before-010 backup
        stale = self.make()
        old = time.time() - 2 * 3600
        os.utime(stale, (old, old))
        with self.assertRaises(SystemExit):
            migrate.check_backup(stale)                                              # older than an hour
        tampered = self.make()
        tampered.write_text(tampered.read_text(encoding="utf-8") + " ", encoding="utf-8")
        with self.assertRaises(SystemExit):
            migrate.check_backup(tampered)                                           # hash no longer matches
        with self.assertRaises(SystemExit):
            migrate.check_backup(self.make(users=()))                                # no users rows: not a real backup
        with self.assertRaises(SystemExit):
            migrate.check_backup(self.dir / "before-010-20261214-020000.json")       # missing

    def test_only_the_session_pooler_is_used(self):
        url = "postgresql://user:pw@pooler.example.invalid:{}/postgres"
        self.assertEqual(migrate.session_url({"DATABASE_URL": url.format(5432)}), url.format(5432))
        self.assertEqual(migrate.session_url({"MEM0_DATABASE_URL": url.format(5432), "DATABASE_URL": url.format(6543)}), url.format(5432))
        with self.assertRaises(SystemExit):
            migrate.session_url({"DATABASE_URL": url.format(6543)})                 # the transaction pooler is refused
        with self.assertRaises(SystemExit):
            migrate.session_url({})

    def test_apply_needs_a_backup_argument(self):
        with self.assertRaises(SystemExit):
            migrate.main(["apply"])


if __name__ == "__main__":
    unittest.main()
