-- DRAFT, NOT APPLIED. Stage 1 of docs/PROACTIVE_PLAN.md. Requires migration 010 (notification_deliveries) and the existing
-- public.jarvis_trigger_job(text) helper with its two vault secrets (deploy/vercel/pg_cron_jobs.sql; checked live 2026-12-14: present,
-- SECURITY DEFINER, search_path '', no EXECUTE for anon/authenticated). Apply only with the owner's approval.
-- Rollback: backend/db/migrations/rollback/011_delivery_trigger.sql.
--
-- What it adds:
--   1. jarvis_deliver_on_insert(): an AFTER INSERT ... FOR EACH STATEMENT trigger on notification_deliveries. When the statement
--      inserted a row that is already due (status pending, send_after <= now()), it queues POST /internal/jobs/deliver through pg_net.
--      pg_net sends queued requests only after the inserting transaction commits, so the job always sees the new row. Any failure here
--      (missing vault secret, pg_net down) is turned into a WARNING: a delivery row must never fail notify()'s insert.
--   2. jarvis_deliver_sweep() + pg_cron 'jarvis-deliver-sweep' every minute: calls the job ONLY when something is due (a held row whose
--      06:30 has come, a retry whose backoff has passed, or a 'sending' row stuck for 10 minutes), so an idle minute costs one indexed
--      query and no HTTP call. Owner reminders therefore arrive within about a minute even if the insert trigger's request was lost.
-- Both functions are SECURITY DEFINER (they read vault through jarvis_trigger_job), with search_path '' and EXECUTE revoked from
-- public, anon and authenticated (CLAUDE.md). The job itself is authenticated with CRON_SECRET and is a no-op unless NOTIFY_DB_KEYS=1
-- and TELEGRAM_ENABLED=1 on the API.

begin;

create or replace function public.jarvis_deliver_on_insert() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if exists (select 1 from inserted where status = 'pending' and send_after <= now()) then
    begin
      perform public.jarvis_trigger_job('deliver');
    exception when others then
      raise warning 'jarvis deliver trigger: job not queued (%)', sqlstate;
    end;
  end if;
  return null;
end;
$$;
revoke all on function public.jarvis_deliver_on_insert() from public, anon, authenticated;

drop trigger if exists jarvis_deliver_after_insert on public.notification_deliveries;
create trigger jarvis_deliver_after_insert
  after insert on public.notification_deliveries
  referencing new table as inserted
  for each statement execute function public.jarvis_deliver_on_insert();

create or replace function public.jarvis_deliver_sweep() returns void
language plpgsql security definer set search_path = '' as $$
begin
  if exists (select 1 from public.notification_deliveries
             where (status = 'pending' and send_after <= now())
                or (status = 'sending' and send_after <= now() - interval '10 minutes')) then
    perform public.jarvis_trigger_job('deliver');
  end if;
end;
$$;
revoke all on function public.jarvis_deliver_sweep() from public, anon, authenticated;

select cron.schedule('jarvis-deliver-sweep', '* * * * *', $$select public.jarvis_deliver_sweep()$$);

commit;

-- VERIFY (read-only, after a minute):
--   select jobname, schedule, active from cron.job where jobname = 'jarvis-deliver-sweep';
--   select tgname, tgenabled from pg_trigger where tgname = 'jarvis_deliver_after_insert';
--   select proname, prosecdef, has_function_privilege('anon', oid, 'EXECUTE') as anon_exec,
--          has_function_privilege('authenticated', oid, 'EXECUTE') as auth_exec
--     from pg_proc where proname in ('jarvis_deliver_on_insert', 'jarvis_deliver_sweep');   -- expect prosecdef true, both exec false
--   select status, return_message, start_time from cron.job_run_details
--     where jobid = (select jobid from cron.job where jobname = 'jarvis-deliver-sweep') order by start_time desc limit 3;
