-- 013: nudge_history.seen_at, so the Today badge counts nudges the owner has not SEEN (opening Today marks them), on every device.
-- WRITTEN, NOT APPLIED. Owner reviews first. Additive only: one nullable column; no row is changed, nothing is deleted.
-- Before it is applied the API still works: POST /nudges/seen answers {"stored": false}, the app keeps a per-device seen list, and nudges
-- delivered on Telegram (notification_deliveries.status = 'sent') count as seen either way.
-- Live state checked 2026-12-14 (read-only): nudge_history has RLS on, with one policy, nudges_own = (auth.uid() = user_id), and still holds
-- Supabase's default table grants to anon/authenticated (owner-only through the policy). Adding a column changes neither. Tightening those
-- grants is a separate decision, not part of this migration.

begin;

alter table public.nudge_history add column if not exists seen_at timestamptz;

commit;

-- Rollback: backend/db/migrations/rollback/013_nudge_seen_at.sql
