-- 015: no client grants for anything created from now on, and no client EXECUTE on our own functions.
-- WRITTEN, NOT APPLIED. Owner reviews first. Changes privileges only; no table, row, policy or function body changes.
--
-- Checked 2026-12-14 (read-only), after 014 (0 client table grants left):
--   * every public table is owned by postgres, and postgres's DEFAULT privileges in schema public still give anon and authenticated
--     everything on new tables (arwdDxtm), sequences (rwU) and functions (EXECUTE). So the next table created would be open again.
--   * handle_new_user() is SECURITY DEFINER (the on_auth_user_created trigger on auth.users) and was executable by anon/authenticated.
--     CLAUDE.md: every SECURITY DEFINER function revokes EXECUTE from public, anon, authenticated. Revoking EXECUTE does not stop a
--     trigger from firing (Postgres checks it when the trigger is created, not when it runs).
--   * six SECURITY INVOKER functions were executable by anon/authenticated through PUBLIC. The API calls hybrid_search_notes (and
--     increment_tomtom_usage, already closed) as service_role, so service_role is granted EXECUTE explicitly below.
--   * the 118 functions of the vector extension stay as they are (owned by the extension; pgvector operators need them).
--   * supabase_admin's own default privileges cannot be changed from the SQL editor's postgres role; only objects supabase_admin creates use
--     them (Supabase internals), not ours.

begin;

-- 1. Future objects created by postgres in public: no client privileges.
alter default privileges for role postgres in schema public revoke all on tables from anon, authenticated;
alter default privileges for role postgres in schema public revoke all on sequences from anon, authenticated;
alter default privileges for role postgres in schema public revoke execute on functions from public, anon, authenticated;

-- 2. Our existing functions: no client EXECUTE; the API's service role keeps it.
revoke execute on function public.handle_new_user() from public, anon, authenticated;
revoke execute on function public.set_contact_frequency() from public, anon, authenticated;
revoke execute on function public.recompute_strength_signals() from public, anon, authenticated;
revoke execute on function public.default_contact_frequency(text) from public, anon, authenticated;
revoke execute on function public.hybrid_search_notes(text, vector, uuid, uuid, double precision, double precision, integer) from public, anon, authenticated;
revoke execute on function public.match_relationship_notes(vector, uuid, uuid, double precision, integer) from public, anon, authenticated;
revoke execute on function public.match_rag_documents(vector, uuid, double precision, integer) from public, anon, authenticated;

grant execute on function public.recompute_strength_signals() to service_role;
grant execute on function public.default_contact_frequency(text) to service_role;
grant execute on function public.hybrid_search_notes(text, vector, uuid, uuid, double precision, double precision, integer) to service_role;
grant execute on function public.match_relationship_notes(vector, uuid, uuid, double precision, integer) to service_role;
grant execute on function public.match_rag_documents(vector, uuid, double precision, integer) to service_role;

commit;

-- Check (read-only). Expect:
--   (a) no anon/authenticated entries in postgres's defaults:
--       select pg_get_userbyid(defaclrole), defaclobjtype, defaclacl::text from pg_default_acl d
--         join pg_namespace n on n.oid = d.defaclnamespace where n.nspname = 'public' and pg_get_userbyid(defaclrole) = 'postgres';
--   (b) 0 rows:
--       select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace
--        where n.nspname = 'public' and p.proname in ('handle_new_user','set_contact_frequency','recompute_strength_signals',
--              'default_contact_frequency','hybrid_search_notes','match_relationship_notes','match_rag_documents')
--          and (has_function_privilege('anon', p.oid, 'EXECUTE') or has_function_privilege('authenticated', p.oid, 'EXECUTE'));
--   (c) true for each: select has_function_privilege('service_role', 'public.hybrid_search_notes(text, vector, uuid, uuid, double precision, double precision, integer)', 'EXECUTE');
-- Rollback: backend/db/migrations/rollback/015_default_privileges.sql
