-- Rollback of 015: restores postgres's default privileges in public and client EXECUTE on the seven functions (the state before 015).
begin;

alter default privileges for role postgres in schema public grant all on tables to anon, authenticated;
alter default privileges for role postgres in schema public grant all on sequences to anon, authenticated;
alter default privileges for role postgres in schema public grant execute on functions to public, anon, authenticated;

grant execute on function public.handle_new_user() to public, anon, authenticated;
grant execute on function public.set_contact_frequency() to public, anon, authenticated;
grant execute on function public.recompute_strength_signals() to public, anon, authenticated;
grant execute on function public.default_contact_frequency(text) to public, anon, authenticated;
grant execute on function public.hybrid_search_notes(text, vector, uuid, uuid, double precision, double precision, integer) to public, anon, authenticated;
grant execute on function public.match_relationship_notes(vector, uuid, uuid, double precision, integer) to public, anon, authenticated;
grant execute on function public.match_rag_documents(vector, uuid, double precision, integer) to public, anon, authenticated;

commit;
