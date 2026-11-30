-- DRAFT: isolated development rollback only, after review. Refuses to erase history.
begin;
do $$
begin
  if exists (select 1 from public.canonical_conversations)
     or exists (select 1 from public.messages where canonical_sequence is not null)
     or exists (select 1 from public.conversation_turns)
     or exists (select 1 from public.conversation_tool_calls)
     or exists (select 1 from public.conversation_tool_operations) then
    raise exception 'Canonical data exists; rollback requires a separately reviewed preservation plan';
  end if;
end;
$$;

drop function public.canonical_read_history(uuid, uuid, bigint, bigint, integer);
drop function public.canonical_commit_event(uuid, uuid, uuid, jsonb);
drop function public.canonical_receipt(uuid, boolean);
drop function public.canonical_calls(uuid);
drop function public.canonical_create_conversation(uuid);
drop function public.canonical_lock(uuid, uuid);
drop trigger canonical_message_guard on public.messages;
drop function public.canonical_guard_message();
drop policy messages_canonical_private on public.messages;
alter table public.messages drop constraint messages_tool_result_call_fk,
  drop constraint messages_canonical_turn_fk;
drop table public.conversation_tool_operations;
drop table public.conversation_tool_calls;
drop table public.conversation_turns;
drop table public.canonical_conversations;
drop index public.messages_one_tool_result;
alter table public.messages
  drop constraint messages_conversation_owner_fk,
  drop constraint messages_canonical_identity_key,
  drop constraint messages_canonical_kind_key,
  drop constraint messages_result_identity_key,
  drop constraint messages_sequence_key,
  drop constraint messages_source_event_key,
  drop constraint messages_canonical_shape,
  drop column canonical_sequence, drop column canonical_revision, drop column turn_id,
  drop column source, drop column source_event_id, drop column kind, drop column modality,
  drop column completion, drop column tool_call_id, drop column outcome,
  drop column provenance, drop column canonical_payload;
alter table public.conversations drop constraint conversations_id_owner_key;
commit;
