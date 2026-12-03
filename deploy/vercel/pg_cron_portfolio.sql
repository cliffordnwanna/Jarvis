-- DRAFT. NOT APPLIED. Daily LivePortfolio sync. Uses the helper public.jarvis_trigger_job() from pg_cron_jobs.sql (already applied), so nothing new is stored.
-- Run in the Supabase SQL editor after JARVIS_PORTFOLIO=1 is live and the owner has connected LivePortfolio in Settings.
-- 03:00 UTC. The job is a no-op unless JARVIS_PORTFOLIO=1 and a user has connected.
select cron.schedule('jarvis-portfolio-sync', '0 3 * * *', $$select public.jarvis_trigger_job('portfolio_sync')$$);

-- ROLLBACK:
-- select cron.unschedule('jarvis-portfolio-sync');
