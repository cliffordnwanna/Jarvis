-- 012b: the delta after 012. Migration 012 was applied WITHOUT this column; the Telegram inbox job (backend/telegram_inbox.py) records
-- whether each sent reply was the full answer or the privacy pointer here, and logs a daily count of the two (counts only).
-- Apply before setting TELEGRAM_INBOUND=1 (the job writes reply_kind on every finished row). Re-running it is a no-op.
-- reply_kind: NULL for open and failed rows; 'full' or 'pointer' only on 'done' rows. Holds no message text.
-- Rollback: backend/db/migrations/rollback/012b_telegram_reply_kind.sql (or the 012 rollback, which drops the table).

begin;

alter table public.telegram_inbox add column if not exists reply_kind text;

alter table public.telegram_inbox drop constraint if exists telegram_inbox_reply_kind;
alter table public.telegram_inbox add constraint telegram_inbox_reply_kind
  check (reply_kind is null or (status = 'done' and reply_kind in ('full', 'pointer')));

commit;
