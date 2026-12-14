-- Rollback of 014: gives back the default Supabase table privileges to anon and authenticated on the same 13 tables (the state before 014).
begin;

grant all on table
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
to anon, authenticated;

commit;
