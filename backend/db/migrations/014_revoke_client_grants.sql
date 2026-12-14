-- 014: remove Supabase's default table privileges from anon and authenticated on the 13 older public tables.
-- APPLIED by the owner on 2026-12-14 in the SQL editor; verified read-only the same day: 0 anon/authenticated table grants left in public.
-- No row, column, policy or RLS setting changes; nothing is deleted.
--
-- Why: CLAUDE.md requires every table to be reachable only by the backend. Checked 2026-12-14 (read-only), these 13 still held all 14 table
-- privileges for anon and authenticated. Each has RLS on; 12 have an owner-only policy (auth.uid() = user_id), and api_usage has none (already
-- closed). So nothing is exposed to other users today, but a signed-in user could read and write their OWN rows directly through
-- Supabase's REST API, bypassing the API's validation. The 15 newer tables (connections, telegram_*, voice_events, notification_deliveries,
-- portfolio_*, checkpoints*, jarvis_memories*) already have no grants.
--
-- Safe because nothing uses those grants:
--   * the frontend calls Supabase only for sign-in (supabase.auth.*): grep of frontend/app, components, lib found no .from/.rpc/.storage/.channel;
--   * the API and the voice worker use SUPABASE_SERVICE_ROLE_KEY (bypasses RLS and these grants); LangGraph checkpoints and Mem0 connect as
--     postgres; pg_cron / pg_net jobs run as postgres.
-- The owner-only policies are left in place (harmless without grants; they still apply if a grant is ever added back).

begin;

revoke all on table
  public.api_usage,
  public.conversations,
  public.goals,
  public.interaction_log,
  public.memory_files,
  public.messages,
  public.nudge_history,
  public.people,
  public.rag_documents,
  public.relationship_events,
  public.relationship_notes,
  public.users,
  public.world_state
from anon, authenticated;

commit;

-- Check (read-only), expect 0 rows:
--   select table_name, grantee, privilege_type from information_schema.role_table_grants
--    where table_schema = 'public' and grantee in ('anon', 'authenticated');
-- Rollback: backend/db/migrations/rollback/014_revoke_client_grants.sql
