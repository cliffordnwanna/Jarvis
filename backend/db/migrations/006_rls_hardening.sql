-- 006_rls_hardening.sql
-- APPLIED to the live JARVIS database on 2026-11-30, BEFORE 005_canonical_conversations.sql.
-- (Numbered 006 because it was applied out of order; apply it before 005 on any fresh restore.)
--
-- Why: live schema had drifted from migrations 001-004. Six backend-only tables (LangGraph
-- checkpoints + Mem0 vectors) had RLS off and full anon/authenticated grants, so the public
-- anon key could read them via the REST API (proved: row counts visible before, 401/42501 after).
-- world_state had a USING (true) policy for role public; increment_tomtom_usage (SECURITY DEFINER)
-- was executable by anon.
--
-- Backend is unaffected: DATABASE_URL connects as `postgres` (owner, BYPASSRLS) and supabase-py uses
-- the service_role key (BYPASSRLS). The only caller of increment_tomtom_usage is backend/tools/maps_tools.py
-- via the service-role client. The frontend never queries tables directly.
--
-- Note: `checkpoint*` tables are created by AsyncPostgresSaver.setup() and `jarvis_memories*` by Mem0 on
-- first use. On a fresh database run those first, then this file. Re-running is safe except `create policy`
-- (drop it first if it already exists).
begin;

alter table public.checkpoints           enable row level security;
alter table public.checkpoint_blobs      enable row level security;
alter table public.checkpoint_writes     enable row level security;
alter table public.checkpoint_migrations enable row level security;
alter table public.jarvis_memories       enable row level security;
alter table public.jarvis_memories_test  enable row level security;
revoke all on public.checkpoints, public.checkpoint_blobs, public.checkpoint_writes,
  public.checkpoint_migrations, public.jarvis_memories, public.jarvis_memories_test from anon, authenticated;

drop policy if exists world_state_service_role on public.world_state;
create policy world_state_own on public.world_state for all
  using (auth.uid() = user_id) with check (auth.uid() = user_id);

revoke execute on function public.increment_tomtom_usage(uuid, date) from public, anon, authenticated;
grant  execute on function public.increment_tomtom_usage(uuid, date) to service_role;

commit;

-- ROLLBACK (emergency only; re-opens the exposure):
-- begin;
-- alter table public.checkpoints disable row level security;
-- alter table public.checkpoint_blobs disable row level security;
-- alter table public.checkpoint_writes disable row level security;
-- alter table public.checkpoint_migrations disable row level security;
-- alter table public.jarvis_memories disable row level security;
-- alter table public.jarvis_memories_test disable row level security;
-- grant all on public.checkpoints, public.checkpoint_blobs, public.checkpoint_writes,
--   public.checkpoint_migrations, public.jarvis_memories, public.jarvis_memories_test to anon, authenticated;
-- drop policy world_state_own on public.world_state;
-- create policy world_state_service_role on public.world_state for all using (true) with check (true);
-- grant execute on function public.increment_tomtom_usage(uuid, date) to public, anon, authenticated;
-- commit;
