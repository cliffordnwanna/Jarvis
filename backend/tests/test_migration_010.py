"""Migration 010 (DRAFT, not applied) against the rules in CLAUDE.md and against the columns the code writes. Text checks only: no database."""
import ast
import os
import re
import unittest

HERE = os.path.dirname(__file__)
MIGRATION = os.path.join(HERE, "..", "db", "migrations", "010_notifications.sql")
ROLLBACK = os.path.join(HERE, "..", "db", "migrations", "rollback", "010_notifications.sql")


def read(path):
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def strip_comments(sql):
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


class Migration010Tests(unittest.TestCase):
    sql = strip_comments(read(MIGRATION)).lower()

    def test_every_new_table_has_rls_on_and_grants_revoked(self):
        tables = re.findall(r"create table if not exists public\.(\w+)", self.sql)
        self.assertEqual(sorted(tables), ["notification_deliveries", "telegram_links"])
        for table in tables:
            self.assertIn(f"alter table public.{table} enable row level security;", self.sql)
            self.assertIn(f"revoke all on public.{table} from anon, authenticated;", self.sql)

    def test_no_functions_triggers_or_security_definer(self):
        for word in ("security definer", "create function", "create or replace function", "create trigger", "grant "):
            self.assertNotIn(word, self.sql)

    def test_the_unique_index_cannot_fail_on_old_rows(self):
        index = re.search(r"create unique index if not exists nudge_history_subject_day_uniq(.*?);", self.sql, re.S).group(1)
        self.assertIn("(user_id, nudge_type, subject_key, local_date)", index)
        self.assertIn("where subject_key is not null", index)
        self.assertNotRegex(self.sql, r"update public\.nudge_history")      # no backfill: old rows keep subject_key null

    def test_runs_in_one_transaction(self):
        self.assertTrue(self.sql.strip().startswith("begin;"))
        self.assertTrue(self.sql.strip().endswith("commit;"))

    def test_columns_the_code_writes_exist_in_the_migration(self):
        def written_keys(path):
            tree = ast.parse(read(os.path.join(HERE, "..", *path)))
            keys = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict):
                    keys |= {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            return keys
        deliveries = re.search(r"create table if not exists public\.notification_deliveries \((.*?)\n\);", self.sql, re.S).group(1)
        for column in ("user_id", "nudge_id", "channel", "kind", "bypass", "status", "last_error_code", "send_after", "local_date", "attempts"):
            self.assertIn(column, written_keys(["notify.py"]))
            self.assertRegex(deliveries, rf"\n\s+{column}\s")
        links = re.search(r"create table if not exists public\.telegram_links \((.*?)\n\);", self.sql, re.S).group(1)
        for column in ("user_id", "chat_id", "code_hash", "code_expires_at", "code_attempts", "linked_at", "updated_at"):
            self.assertIn(column, written_keys(["channels", "linking.py"]))
            self.assertRegex(links, rf"\n\s+{column}\s")
        self.assertIn("add column if not exists subject_key", self.sql)
        self.assertIn("add column if not exists local_date", self.sql)
        self.assertNotIn("briefing_time", self.sql)                                      # morning_nudge_time is reused
        self.assertIn("alter column morning_nudge_time set default '06:30'", self.sql)
        self.assertNotRegex(self.sql, r"update public\.users")                           # the owner's own value is not touched

    def test_subject_key_and_local_date_are_set_together(self):
        self.assertIn("check ((subject_key is null) = (local_date is null))", self.sql)

    def test_wrong_link_code_attempts_are_capped_at_5_by_the_database(self):
        self.assertIn("code_attempts    integer not null default 0 check (code_attempts between 0 and 5)", self.sql)
        self.assertIn("check (code_hash is null or code_attempts < 5)", self.sql)        # a spent code cannot stay pending

    def test_rollback_refuses_to_drop_linked_chats_or_deliveries(self):
        rollback = strip_comments(read(ROLLBACK)).lower()
        self.assertIn("raise exception", rollback)
        for statement in ("drop table if exists public.notification_deliveries", "drop table if exists public.telegram_links",
                          "drop index if exists public.nudge_history_subject_day_uniq", "drop column if exists subject_key",
                          "drop constraint if exists nudge_history_subject_day_pair",
                          "alter column morning_nudge_time set default '08:00:00'"):
            self.assertIn(statement, rollback)
        self.assertLess(rollback.index("raise exception"), rollback.index("drop table"))
        self.assertNotIn("briefing_time", rollback)


if __name__ == "__main__":
    unittest.main()
