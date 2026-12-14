-- Rollback of 012_telegram_inbox.sql. First set TELEGRAM_INBOUND=0 on the API and redeploy (the webhook then stores nothing).
-- Drops the open inbox rows' text with the table; finished rows hold no text (the exchanges stay in messages).
-- Also undoes 012b (reply_kind): dropped explicitly first, then with the table. Safe whether or not 012b was applied.

begin;

alter table if exists public.telegram_inbox drop constraint if exists telegram_inbox_reply_kind;
alter table if exists public.telegram_inbox drop column if exists reply_kind;
select cron.unschedule('jarvis-telegram-sweep') where exists (select 1 from cron.job where jobname = 'jarvis-telegram-sweep');
drop trigger if exists jarvis_telegram_after_insert on public.telegram_inbox;
drop function if exists public.jarvis_telegram_sweep();
drop function if exists public.jarvis_telegram_on_insert();
drop table if exists public.telegram_inbox;

commit;
