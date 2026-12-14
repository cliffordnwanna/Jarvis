-- Rollback for 011_delivery_trigger.sql. Removes the sweep schedule, the trigger and both functions. Delivery rows are not touched:
-- pending ones simply stop being sent until 011 is applied again (or the job is called by hand). Set TELEGRAM_ENABLED=0 first if the
-- intent is to stop messages altogether.
begin;
select cron.unschedule(jobid) from cron.job where jobname = 'jarvis-deliver-sweep';
drop trigger if exists jarvis_deliver_after_insert on public.notification_deliveries;
drop function if exists public.jarvis_deliver_on_insert();
drop function if exists public.jarvis_deliver_sweep();
commit;
