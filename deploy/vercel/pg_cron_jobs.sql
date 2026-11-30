-- DRAFT. NOT APPLIED. Run in the Supabase SQL editor ONLY after the backend production URL exists
-- and `GET <url>/health` works. Replaces the in-process APScheduler (which cannot run on Vercel).
-- Prerequisite: Dashboard -> Database -> Extensions: enable pg_cron and pg_net.
--
-- SECURITY NOTES
--  * Uses a dedicated CRON_SECRET (NOT the service-role key). pg_net keeps request headers in its queue
--    table until sent, so assume this one secret is readable by database login roles; it only grants
--    "run these four allowlisted jobs", nothing else. Rotate it by changing the Vercel env var + vault secret.
--  * The helper function is SECURITY DEFINER in `public`: execute is revoked from public/anon/authenticated
--    (the same default-exposure mistake that left six tables open before migration 006).

-- 1) One-time: store the two values (replace the placeholders; do not keep this edited text anywhere).
select vault.create_secret('<PASTE CRON_SECRET>', 'jarvis_cron_secret');
select vault.create_secret('https://<your-backend-production-domain>', 'jarvis_backend_url');

-- 2) Helper that calls the backend.
create or replace function public.jarvis_trigger_job(p_job text) returns bigint
language plpgsql security definer set search_path = '' as $$
declare
  v_url text;
  v_secret text;
  v_id bigint;
begin
  select decrypted_secret into v_url    from vault.decrypted_secrets where name = 'jarvis_backend_url';
  select decrypted_secret into v_secret from vault.decrypted_secrets where name = 'jarvis_cron_secret';
  if v_url is null or v_secret is null then
    raise exception 'jarvis vault secrets missing';
  end if;
  select net.http_post(
    url := v_url || '/internal/jobs/' || p_job,
    headers := jsonb_build_object('Authorization', 'Bearer ' || v_secret, 'Content-Type', 'application/json'),
    body := '{}'::jsonb,
    timeout_milliseconds := 120000
  ) into v_id;
  return v_id;
end;
$$;
revoke all on function public.jarvis_trigger_job(text) from public, anon, authenticated;

-- 3) Schedules (pg_cron runs in UTC; identical cadence to backend/scheduler.py start_scheduler()).
select cron.schedule('jarvis-check-due-events',          '*/5 * * * *', $$select public.jarvis_trigger_job('check_due_events')$$);
select cron.schedule('jarvis-check-birthdays',           '0 8 * * *',   $$select public.jarvis_trigger_job('check_birthdays')$$);
select cron.schedule('jarvis-recompute-strength-signals','0 0 * * *',   $$select public.jarvis_trigger_job('recompute_strength_signals')$$);
select cron.schedule('jarvis-morning-weather-briefing',  '0 2 * * *',   $$select public.jarvis_trigger_job('morning_weather_briefing')$$);

-- VERIFY (after the next 5-minute mark):
--   select jobname, status, return_message, start_time from cron.job_run_details order by start_time desc limit 5;
--   select id, status_code, timed_out, error_msg, created from net._http_response order by created desc limit 5;
--   (expect status_code 200; 401 = secret mismatch; timed_out = backend cold start/slow job)

-- ROLLBACK / PAUSE:
--   select cron.unschedule('jarvis-check-due-events');
--   select cron.unschedule('jarvis-check-birthdays');
--   select cron.unschedule('jarvis-recompute-strength-signals');
--   select cron.unschedule('jarvis-morning-weather-briefing');
--   drop function public.jarvis_trigger_job(text);
