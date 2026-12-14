-- Rollback of 013: drops only nudge_history.seen_at (the API then answers POST /nudges/seen with {"stored": false}).
begin;
alter table public.nudge_history drop column if exists seen_at;
commit;
