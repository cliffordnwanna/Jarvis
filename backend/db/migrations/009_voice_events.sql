-- APPLIED to the live database on 2026-12-03 (the earliest row is 2026-12-03 15:55 UTC, the day the file was added).
-- Durable voice-session record: app reports and LiveKit webhooks. No transcripts, tokens or room metadata. Written by the backend only
-- (service role bypasses RLS); anon and authenticated get nothing.

create table if not exists public.voice_events (
  id          uuid primary key default gen_random_uuid(),
  created_at  timestamptz not null default now(),
  source      text not null check (source in ('app', 'webhook')),
  event       text not null,
  user_id     uuid,
  room        text,
  detail      jsonb not null default '{}'::jsonb
);

create index if not exists voice_events_created_at_idx on public.voice_events (created_at desc);
create index if not exists voice_events_room_idx on public.voice_events (room, created_at);

alter table public.voice_events enable row level security;
revoke all on public.voice_events from anon, authenticated;

-- ROLLBACK:
--   drop table if exists public.voice_events;
