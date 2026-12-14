-- Rollback of 012b_telegram_reply_kind.sql. First set TELEGRAM_INBOUND=0 on the API and redeploy (the job writes reply_kind).
-- Drops only the column and its check; the inbox table and everything from 012 stay.

begin;

alter table public.telegram_inbox drop constraint if exists telegram_inbox_reply_kind;
alter table public.telegram_inbox drop column if exists reply_kind;

commit;
