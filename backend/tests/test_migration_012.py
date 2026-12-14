"""Migration 012 (DRAFT, not applied) against CLAUDE.md's new-table and SECURITY DEFINER rules and the Stage 2 inbox design. Text checks
only: no database."""
import os
import re
import unittest

HERE = os.path.dirname(__file__)


def read(*parts):
    with open(os.path.join(HERE, "..", "db", "migrations", *parts), encoding="utf-8-sig") as f:
        return "\n".join(line.split("--", 1)[0] for line in f.read().splitlines()).lower()


SQL = read("012_telegram_inbox.sql")
ROLLBACK = read("rollback", "012_telegram_inbox.sql")


class Migration012Tests(unittest.TestCase):
    def test_the_new_table_has_rls_and_no_client_access(self):
        self.assertEqual(SQL.count("create table"), 1)
        self.assertIn("alter table public.telegram_inbox enable row level security;", SQL)
        self.assertIn("revoke all on table public.telegram_inbox from anon, authenticated;", SQL)
        self.assertNotIn("grant ", SQL)
        self.assertNotIn("create policy", SQL)                                    # service role only

    def test_update_id_is_the_key_so_telegram_retries_are_no_ops(self):
        self.assertIn("update_id        bigint primary key", SQL)

    def test_no_chat_id_and_text_only_while_open(self):
        table = re.search(r"create table if not exists public\.telegram_inbox \((.*?)\n\);", SQL, re.S).group(1)
        self.assertNotIn("chat", table)
        self.assertIn("check (status in ('pending', 'processing') or text is null)", table)
        self.assertIn("check (status not in ('pending', 'processing') or text is not null)", table)

    def test_a_row_is_claimed_once_and_never_processed_twice(self):
        self.assertIn("check (attempts between 0 and 1)", SQL)
        self.assertIn("check (status <> 'processing' or claimed_at is not null)", SQL)
        self.assertIn("check (status not in ('done', 'failed') or processed_at is not null)", SQL)
        self.assertIn("check (status in ('pending', 'processing', 'done', 'failed'))", SQL)
        self.assertIn("check (error_code is null or length(error_code) <= 40)", SQL)
        self.assertIn("check (reply_kind is null or (status = 'done' and reply_kind in ('full', 'pointer')))", SQL)

    def test_every_security_definer_function_is_locked_down(self):
        functions = re.findall(r"create or replace function public\.(\w+)\(\)(.*?)\$\$;", SQL, re.S)
        self.assertEqual(sorted(name for name, _ in functions), ["jarvis_telegram_on_insert", "jarvis_telegram_sweep"])
        for name, body in functions:
            self.assertIn("security definer set search_path = ''", body, name)
            self.assertIn(f"revoke all on function public.{name}() from public, anon, authenticated;", SQL, name)

    def test_the_trigger_never_fails_the_webhook_insert(self):
        body = re.search(r"function public\.jarvis_telegram_on_insert\(\)(.*?)\$\$;", SQL, re.S).group(1)
        self.assertIn("exception when others then", body)
        self.assertIn("raise warning", body)
        self.assertNotIn("raise exception", body)
        self.assertIn("perform public.jarvis_trigger_job('telegram')", body)
        self.assertIn("after insert on public.telegram_inbox", SQL)
        self.assertIn("for each statement", SQL)

    def test_sweep_calls_the_job_only_when_needed_and_matches_the_job(self):
        from datetime import timedelta
        from backend import telegram_inbox
        sweep = re.search(r"function public\.jarvis_telegram_sweep\(\)(.*?)\$\$;", SQL, re.S).group(1)
        self.assertRegex(sweep, re.compile(r"if exists \(.*\) then\s+perform public\.jarvis_trigger_job\('telegram'\)", re.S))
        self.assertIn("status = 'processing' and claimed_at < now() - interval '10 minutes'", sweep)
        self.assertEqual(telegram_inbox.STUCK_AFTER, timedelta(minutes=10))
        self.assertIn("cron.schedule('jarvis-telegram-sweep', '* * * * *', $$select public.jarvis_telegram_sweep()$$)", SQL)

    def test_the_job_is_allowlisted_under_the_trigger_name(self):
        from backend import telegram_inbox
        from backend.routers import internal
        self.assertIs(internal.JOBS["telegram"], telegram_inbox.run)

    def test_rollback_undoes_everything_and_touches_nothing_else(self):
        for statement in ("cron.unschedule('jarvis-telegram-sweep')",
                          "drop trigger if exists jarvis_telegram_after_insert on public.telegram_inbox",
                          "drop function if exists public.jarvis_telegram_sweep()",
                          "drop function if exists public.jarvis_telegram_on_insert()",
                          "drop table if exists public.telegram_inbox"):
            self.assertIn(statement, ROLLBACK)
        for other in ("messages", "conversations", "telegram_links", "notification_deliveries", "delete from", "truncate"):
            self.assertNotIn(other, ROLLBACK)


if __name__ == "__main__":
    unittest.main()
