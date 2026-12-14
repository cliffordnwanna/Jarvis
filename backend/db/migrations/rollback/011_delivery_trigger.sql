-- Rollback for 011_delivery_trigger.sql. Set TELEGRAM_ENABLED=0 and redeploy the API FIRST: the delivery job writes claimed_at, which
-- this drops. Removes the sweep schedule, the trigger, both functions, the claim check and claimed_at. Delivery rows are kept: pending
-- ones simply wait until 011 is applied again. A row still 'sending' loses its claim time and will not be treated as stuck.
begin;
select cron.unschedule('jarvis-deliver-sweep') where exists (select 1 from cron.job where jobname = 'jarvis-deliver-sweep');
drop trigger if exists jarvis_deliver_after_insert on public.notification_deliveries;
drop function if exists public.jarvis_deliver_on_insert();
drop function if exists public.jarvis_deliver_sweep();
alter table public.notification_deliveries drop constraint if exists notification_deliveries_claim_check;
alter table public.notification_deliveries drop column if exists claimed_at;
commit;
