-- DRAFT, NOT APPLIED. Stage 2 of docs/PROACTIVE_PLAN.md: the owner talks to JARVIS on Telegram. Requires migrations 010 (telegram_links)
-- and 011, and the existing public.jarvis_trigger_job(text) helper with its two vault secrets (deploy/vercel/pg_cron_jobs.sql).
-- Apply only with the owner's approval and a verified backup (docs/RESTORE.md), and only after the API that serves
-- POST /internal/jobs/telegram is live. TELEGRAM_INBOUND=1 (Vercel, API project) needs this migration applied first; until then the
-- webhook keeps its Stage 1 behaviour and stores nothing.
-- Rollback: backend/db/migrations/rollback/012_telegram_inbox.sql.
--
-- What it adds:
--   1. public.telegram_inbox: one row per message from the owner's LINKED chat, keyed on Telegram's update_id (Telegram's retries of the
--      same update hit the primary key and are no-ops). The webhook inserts the row and returns 200; nothing else happens in that request.
--      No chat id is stored (the reply goes to the chat in telegram_links). The message text is kept only while the row is open
--      ('pending' or 'processing'): a CHECK makes it NULL once the row is 'done' or 'failed'; the exchange itself lives in messages, like
--      any chat turn. attempts is capped at 1: a row is claimed once and never processed twice.
--   2. jarvis_telegram_on_insert(): AFTER INSERT ... FOR EACH STATEMENT, queues POST /internal/jobs/telegram through pg_net when the
--      statement inserted a pending row. pg_net sends only after the inserting transaction commits, so the job always sees the row. Any
--      failure (vault secret missing, pg_net down) becomes a WARNING: the webhook's insert must never fail because of it.
--   3. jarvis_telegram_sweep() + pg_cron 'jarvis-telegram-sweep' every minute: calls the job ONLY when a row is pending (the trigger's call
--      was lost) or a 'processing' row was claimed more than 10 minutes ago (the run died; the job marks it failed 'unknown_outcome' and asks
--      the owner to send it again, never re-running it). An idle minute costs one indexed query and no HTTP call.
--   reply_kind ('full' | 'pointer', done rows only) records whether the privacy rule replaced the answer with a pointer to the app;
--   the job logs a daily count of the two (counts only).
-- RLS on, everything revoked from anon and authenticated (CLAUDE.md); the API uses the service role. Both functions are SECURITY DEFINER
-- (they read vault through jarvis_trigger_job), search_path '', EXECUTE revoked from public, anon and authenticated.

begin;

create table if not exists public.telegram_inbox (
  update_id        bigint primary key,
  user_id          uuid not null references public.users(id) on delete cascade,
  text             text,
  status           text not null default 'pending',
  attempts         smallint not null default 0,
  claimed_at       timestamptz,
  processed_at     timestamptz,
  error_code       text,
  conversation_id  uuid,
  reply_kind       text,
  received_at      timestamptz not null default now(),
  constraint telegram_inbox_status_check   check (status in ('pending', 'processing', 'done', 'failed')),
  constraint telegram_inbox_attempts_check check (attempts between 0 and 1),
  constraint telegram_inbox_claim_check    check (status <> 'processing' or claimed_at is not null),
  constraint telegram_inbox_finished_check check (status not in ('done', 'failed') or processed_at is not null),
  constraint telegram_inbox_text_check     check (status in ('pending', 'processing') or text is null),
  constraint telegram_inbox_open_text      check (status not in ('pending', 'processing') or text is not null),
  constraint telegram_inbox_error_check    check (error_code is null or length(error_code) <= 40),
  constraint telegram_inbox_reply_kind     check (reply_kind is null or (status = 'done' and reply_kind in ('full', 'pointer')))
);

create index if not exists telegram_inbox_open_idx on public.telegram_inbox (received_at)
  where status in ('pending', 'processing');

alter table public.telegram_inbox enable row level security;
revoke all on table public.telegram_inbox from anon, authenticated;

create or replace function public.jarvis_telegram_on_insert() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if exists (select 1 from inserted where status = 'pending') then
    begin
      perform public.jarvis_trigger_job('telegram');
    exception when others then
      raise warning 'jarvis telegram trigger: job not queued (%)', sqlstate;
    end;
  end if;
  return null;
end;
$$;
revoke all on function public.jarvis_telegram_on_insert() from public, anon, authenticated;

drop trigger if exists jarvis_telegram_after_insert on public.telegram_inbox;
create trigger jarvis_telegram_after_insert
  after insert on public.telegram_inbox
  referencing new table as inserted
  for each statement execute function public.jarvis_telegram_on_insert();

create or replace function public.jarvis_telegram_sweep() returns void
language plpgsql security definer set search_path = '' as $$
begin
  if exists (select 1 from public.telegram_inbox
             where status = 'pending'
                or (status = 'processing' and claimed_at < now() - interval '10 minutes')) then
    perform public.jarvis_trigger_job('telegram');
  end if;
end;
$$;
revoke all on function public.jarvis_telegram_sweep() from public, anon, authenticated;

select cron.schedule('jarvis-telegram-sweep', '* * * * *', $$select public.jarvis_telegram_sweep()$$);

commit;

-- VERIFY (read-only, after a minute):
--   select relrowsecurity from pg_class where oid = 'public.telegram_inbox'::regclass;                       -- true
--   select grantee, privilege_type from information_schema.role_table_grants
--     where table_schema = 'public' and table_name = 'telegram_inbox' and grantee in ('anon', 'authenticated');  -- no rows
--   select conname from pg_constraint where conrelid = 'public.telegram_inbox'::regclass order by conname;   -- 8 checks + pkey + fkey
--   select jobname, schedule, active from cron.job where jobname = 'jarvis-telegram-sweep';
--   select tgname, tgenabled from pg_trigger where tgname = 'jarvis_telegram_after_insert';
--   select proname, prosecdef, has_function_privilege('anon', oid, 'EXECUTE') as anon_exec,
--          has_function_privilege('authenticated', oid, 'EXECUTE') as auth_exec
--     from pg_proc where proname in ('jarvis_telegram_on_insert', 'jarvis_telegram_sweep');   -- expect prosecdef true, both exec false
--   select status, error_code, reply_kind, count(*) from public.telegram_inbox group by 1, 2, 3;   -- counts only, never text
