-- Rollback of 012_telegram_inbox.sql. First set TELEGRAM_INBOUND=0 on the API and redeploy (the webhook then stores nothing).
-- Drops the open inbox rows' text with the table; finished rows hold no text (the exchanges stay in messages).

begin;

select cron.unschedule('jarvis-telegram-sweep') where exists (select 1 from cron.job where jobname = 'jarvis-telegram-sweep');
drop trigger if exists jarvis_telegram_after_insert on public.telegram_inbox;
drop function if exists public.jarvis_telegram_sweep();
drop function if exists public.jarvis_telegram_on_insert();
drop table if exists public.telegram_inbox;

commit;
