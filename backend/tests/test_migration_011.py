"""Migration 011 (DRAFT, not applied) against CLAUDE.md's SECURITY DEFINER rule and the delivery design. Text checks only: no database."""
import os
import re
import unittest

HERE = os.path.dirname(__file__)


def read(*parts):
    with open(os.path.join(HERE, "..", "db", "migrations", *parts), encoding="utf-8-sig") as f:
        return "\n".join(line.split("--", 1)[0] for line in f.read().splitlines()).lower()


SQL = read("011_delivery_trigger.sql")
ROLLBACK = read("rollback", "011_delivery_trigger.sql")


class Migration011Tests(unittest.TestCase):
    def test_every_security_definer_function_is_locked_down(self):
        functions = re.findall(r"create or replace function public\.(\w+)\(\)(.*?)\$\$;", SQL, re.S)
        self.assertEqual(sorted(name for name, _ in functions), ["jarvis_deliver_on_insert", "jarvis_deliver_sweep"])
        for name, body in functions:
            self.assertIn("security definer set search_path = ''", body, name)
            self.assertIn(f"revoke all on function public.{name}() from public, anon, authenticated;", SQL, name)

    def test_no_grants_no_new_tables(self):
        self.assertNotIn("grant ", SQL)
        self.assertNotIn("create table", SQL)
        self.assertNotIn("drop table", SQL)

    def test_the_trigger_never_fails_the_insert(self):
        body = re.search(r"function public\.jarvis_deliver_on_insert\(\)(.*?)\$\$;", SQL, re.S).group(1)
        self.assertIn("exception when others then", body)
        self.assertIn("raise warning", body)
        self.assertNotIn("raise exception", body)
        self.assertIn("after insert on public.notification_deliveries", SQL)
        self.assertIn("for each statement", SQL)                                   # one call per insert statement, not per row

    def test_the_trigger_and_sweep_call_the_job_only_when_something_is_due(self):
        self.assertIn("status = 'pending' and send_after <= now()", SQL)
        sweep = re.search(r"function public\.jarvis_deliver_sweep\(\)(.*?)\$\$;", SQL, re.S).group(1)
        self.assertRegex(sweep, re.compile(r"if exists \(.*\) then\s+perform public\.jarvis_trigger_job\('deliver'\)", re.S))
        self.assertIn("status = 'sending' and claimed_at < now() - interval '10 minutes'", sweep)    # matches delivery.STUCK_AFTER
        self.assertNotRegex(sweep, r"'sending' and send_after")               # stuck is judged by the claim time, never the due time

    def test_claimed_at_is_added_and_checked(self):
        self.assertIn("alter table public.notification_deliveries add column if not exists claimed_at timestamptz;", SQL)
        self.assertIn("check (status <> 'sending' or claimed_at is not null)", SQL)
        self.assertEqual(SQL.count("create table"), 0)

    def test_sweep_runs_every_minute_through_the_guarded_function(self):
        self.assertIn("cron.schedule('jarvis-deliver-sweep', '* * * * *', $$select public.jarvis_deliver_sweep()$$)", SQL)

    def test_stuck_window_matches_the_job(self):
        from datetime import timedelta
        from backend import delivery
        self.assertEqual(delivery.STUCK_AFTER, timedelta(minutes=10))

    def test_rollback_undoes_everything(self):
        for statement in ("cron.unschedule('jarvis-deliver-sweep')",
                          "drop trigger if exists jarvis_deliver_after_insert on public.notification_deliveries",
                          "drop function if exists public.jarvis_deliver_on_insert()",
                          "drop function if exists public.jarvis_deliver_sweep()",
                          "drop constraint if exists notification_deliveries_claim_check",
                          "drop column if exists claimed_at"):
            self.assertIn(statement, ROLLBACK)
        for destructive in ("drop table", "delete from", "truncate"):
            self.assertNotIn(destructive, ROLLBACK)                              # delivery rows are kept


if __name__ == "__main__":
    unittest.main()
