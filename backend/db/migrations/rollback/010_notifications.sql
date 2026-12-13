-- Rollback for 010_notifications.sql. Set NOTIFY_DB_KEYS=0 and TELEGRAM_ENABLED=0 and redeploy the API FIRST (notify() then stops writing
-- the new columns and delivery rows). Refuses while a chat is linked or any delivery row exists: unlink in Settings / review the deliveries
-- first, so nothing is lost silently. nudge_history.subject_key and local_date are dropped with their values (derived; the nudges stay).
-- users.morning_nudge_time goes back to its original default (08:00); existing values are not touched, exactly as on the way in.
begin;
do $$
begin
  if exists (select 1 from public.telegram_links where chat_id is not null)
     or exists (select 1 from public.notification_deliveries) then
    raise exception 'Linked chats or delivery rows exist; unlink and review them before rolling back 010';
  end if;
end;
$$;

drop table if exists public.notification_deliveries;
drop table if exists public.telegram_links;
drop index if exists public.nudge_history_subject_day_uniq;
alter table public.nudge_history drop constraint if exists nudge_history_subject_day_pair;
alter table public.nudge_history drop column if exists local_date, drop column if exists subject_key;
alter table public.users alter column morning_nudge_time set default '08:00:00';
commit;
