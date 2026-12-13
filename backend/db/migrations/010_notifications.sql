-- DRAFT, NOT APPLIED. Stage 1 of docs/PROACTIVE_PLAN.md. Apply only with the owner's explicit approval, after a verified backup (CLAUDE.md),
-- following "Applying migration 010" in docs/PROACTIVE_PLAN.md. Rollback: backend/db/migrations/rollback/010_notifications.sql.
--
-- What it adds:
--   telegram_links            the owner's linked Telegram chat and his pending one-time link code (SHA-256 hash only, 10-minute expiry,
--                             at most 5 wrong attempts: code_attempts is capped by a CHECK, and the code is voided when it reaches 5)
--   notification_deliveries   one row per proactive message per channel: when it may go, whether it went, the last error CODE (never text)
--   nudge_history.subject_key + local_date (both set or both null) and a unique index on (user_id, nudge_type, subject_key, local_date)
--   users.morning_nudge_time  REUSED as the local morning-briefing time (no new column): only its default for new users becomes 06:30;
--                             existing values are not touched.
--
-- Referenced keys checked read-only on 2026-12-14: users.id uuid PK, nudge_history.id uuid PK, nudge_history.user_id uuid NOT NULL.
-- Old nudge_history rows keep both new columns NULL and the index is partial (WHERE subject_key IS NOT NULL), so no existing row can make
-- the index or the pair check fail. Only backend/notify.py with NOTIFY_DB_KEYS=1 writes keys.
-- Written by the backend only (service role bypasses RLS): RLS on and everything revoked from anon/authenticated on both new tables.
-- No functions, triggers or SECURITY DEFINER code here; the pg_net delivery trigger comes with the delivery job, in its own migration.

begin;

create table if not exists public.telegram_links (
  user_id          uuid primary key references public.users(id) on delete cascade,
  chat_id          bigint unique,
  code_hash        text check (code_hash is null or code_hash ~ '^[0-9a-f]{64}$'),
  code_expires_at  timestamptz,
  code_attempts    integer not null default 0 check (code_attempts between 0 and 5),
  linked_at        timestamptz,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  constraint telegram_links_code_pair check ((code_hash is null) = (code_expires_at is null)),
  constraint telegram_links_code_spent check (code_hash is null or code_attempts < 5),
  constraint telegram_links_linked_pair check ((chat_id is null) = (linked_at is null))
);

create index if not exists telegram_links_pending_code_idx on public.telegram_links (code_expires_at) where code_hash is not null;

alter table public.telegram_links enable row level security;
revoke all on public.telegram_links from anon, authenticated;

create table if not exists public.notification_deliveries (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references public.users(id) on delete cascade,
  nudge_id         uuid not null references public.nudge_history(id) on delete cascade,
  channel          text not null check (channel in ('telegram')),
  kind             text not null check (length(kind) between 1 and 64),
  bypass           boolean not null default false,
  status           text not null default 'pending' check (status in ('pending', 'sending', 'sent', 'failed', 'suppressed')),
  attempts         integer not null default 0 check (attempts between 0 and 10),
  last_error_code  text check (last_error_code is null or length(last_error_code) <= 40),
  send_after       timestamptz not null default now(),
  local_date       date not null,
  sent_at          timestamptz,
  created_at       timestamptz not null default now(),
  unique (nudge_id, channel)
);

create index if not exists notification_deliveries_due_idx on public.notification_deliveries (send_after) where status = 'pending';
create index if not exists notification_deliveries_day_idx on public.notification_deliveries (user_id, local_date);

alter table public.notification_deliveries enable row level security;
revoke all on public.notification_deliveries from anon, authenticated;

alter table public.nudge_history
  add column if not exists subject_key text check (subject_key is null or length(subject_key) between 1 and 200),
  add column if not exists local_date  date,
  add constraint nudge_history_subject_day_pair check ((subject_key is null) = (local_date is null));

create unique index if not exists nudge_history_subject_day_uniq
  on public.nudge_history (user_id, nudge_type, subject_key, local_date)
  where subject_key is not null;

alter table public.users
  alter column morning_nudge_time set default '06:30';

commit;
