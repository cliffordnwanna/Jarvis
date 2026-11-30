-- DRAFT: isolated development database only. Not applied by application startup.
-- Existing messages/checkpoints are neither backfilled nor adopted.
begin;

alter table public.conversations add constraint conversations_id_owner_key unique (id, user_id);
alter table public.messages
  add column canonical_sequence bigint,
  add column canonical_revision bigint,
  add column turn_id uuid,
  add column source text,
  add column source_event_id text,
  add column kind text,
  add column modality text,
  add column completion text,
  add column tool_call_id uuid,
  add column outcome text,
  add column provenance jsonb,
  add column canonical_payload jsonb,
  add constraint messages_conversation_owner_fk foreign key (conversation_id, user_id)
    references public.conversations(id, user_id) not valid,
  add constraint messages_canonical_identity_key unique (id, turn_id, conversation_id, user_id),
  add constraint messages_canonical_kind_key unique (id, kind, turn_id, conversation_id, user_id),
  add constraint messages_result_identity_key unique (id, tool_call_id, turn_id, conversation_id, user_id),
  add constraint messages_sequence_key unique (conversation_id, canonical_sequence),
  add constraint messages_source_event_key unique (conversation_id, source, source_event_id),
  add constraint messages_canonical_shape check (
    (canonical_sequence is null and canonical_revision is null and turn_id is null
     and source is null and source_event_id is null and kind is null and modality is null
     and completion is null and tool_call_id is null and outcome is null
     and provenance is null and canonical_payload is null)
    or
    (canonical_sequence is not null and canonical_sequence > 0
     and canonical_revision is not null and canonical_revision > 0 and turn_id is not null
     and source is not null and source_event_id is not null
     and source ~ '^[A-Za-z0-9:._-]{1,128}$' and source_event_id ~ '^[A-Za-z0-9:._-]{1,128}$'
     and kind is not null and modality is not null and modality in ('text', 'voice')
     and completion is not null and completion in ('complete', 'interrupted')
     and provenance is not null and jsonb_typeof(provenance) = 'object'
     and canonical_payload is not null and jsonb_typeof(canonical_payload) = 'object'
     and ((kind = 'user' and role = 'user')
       or (kind in ('assistant', 'tool_calls') and role = 'assistant')
       or (kind = 'tool_result' and role = 'tool'))
     and ((kind = 'tool_result' and tool_call_id is not null and outcome is not null
           and outcome in ('completed', 'failed', 'unknown'))
       or (kind <> 'tool_result' and tool_call_id is null and outcome is null)))
  );

create table public.canonical_conversations (
  conversation_id uuid primary key,
  user_id uuid not null,
  revision bigint not null default 0 check (revision >= 0),
  last_sequence bigint not null default 0 check (last_sequence >= 0),
  contract_version integer not null default 1 check (contract_version = 1),
  unique (conversation_id, user_id),
  foreign key (conversation_id, user_id) references public.conversations(id, user_id)
);

create table public.conversation_turns (
  id uuid primary key default pg_catalog.gen_random_uuid(),
  conversation_id uuid not null,
  user_id uuid not null,
  modality text not null check (modality in ('text', 'voice')),
  status text not null default 'accepted'
    check (status in ('accepted', 'running', 'completed', 'interrupted', 'cancelled', 'failed')),
  created_at timestamptz not null default now(),
  unique (id, conversation_id, user_id),
  foreign key (conversation_id, user_id)
    references public.canonical_conversations(conversation_id, user_id)
);

alter table public.messages add constraint messages_canonical_turn_fk
  foreign key (turn_id, conversation_id, user_id)
  references public.conversation_turns(id, conversation_id, user_id);

create table public.conversation_tool_calls (
  id uuid primary key default pg_catalog.gen_random_uuid(),
  message_id uuid not null,
  message_kind text not null default 'tool_calls' check (message_kind = 'tool_calls'),
  turn_id uuid not null,
  conversation_id uuid not null,
  user_id uuid not null,
  ordinal integer not null check (ordinal >= 0 and ordinal < 16),
  name text not null check (name ~ '^[A-Za-z0-9_]{1,128}$'),
  arguments jsonb not null check (jsonb_typeof(arguments) = 'object'),
  side_effecting boolean not null,
  unique (message_id, ordinal),
  unique (id, turn_id, conversation_id, user_id),
  unique (id, turn_id, conversation_id, user_id, side_effecting),
  foreign key (message_id, message_kind, turn_id, conversation_id, user_id)
    references public.messages(id, kind, turn_id, conversation_id, user_id)
);

alter table public.messages add constraint messages_tool_result_call_fk
  foreign key (tool_call_id, turn_id, conversation_id, user_id)
  references public.conversation_tool_calls(id, turn_id, conversation_id, user_id);
create unique index messages_one_tool_result on public.messages(tool_call_id) where tool_call_id is not null;

create table public.conversation_tool_operations (
  id uuid primary key default pg_catalog.gen_random_uuid(),
  tool_call_id uuid not null unique,
  side_effecting boolean not null default true check (side_effecting),
  turn_id uuid not null,
  conversation_id uuid not null,
  user_id uuid not null,
  state text not null default 'accepted'
    check (state in ('accepted', 'running', 'completed', 'failed', 'unknown')),
  result_message_id uuid,
  created_at timestamptz not null default now(),
  foreign key (tool_call_id, turn_id, conversation_id, user_id, side_effecting)
    references public.conversation_tool_calls(id, turn_id, conversation_id, user_id, side_effecting),
  foreign key (result_message_id, tool_call_id, turn_id, conversation_id, user_id)
    references public.messages(id, tool_call_id, turn_id, conversation_id, user_id),
  check ((state in ('accepted', 'running') and result_message_id is null)
      or state = 'unknown'
      or (state in ('completed', 'failed') and result_message_id is not null))
);

-- The existing permissive messages policy is retained for legacy rows only.
create policy messages_canonical_private on public.messages as restrictive
  for all to anon, authenticated
  using (canonical_sequence is null) with check (canonical_sequence is null);
alter table public.canonical_conversations enable row level security;
alter table public.conversation_turns enable row level security;
alter table public.conversation_tool_calls enable row level security;
alter table public.conversation_tool_operations enable row level security;
revoke all on public.canonical_conversations, public.conversation_turns,
  public.conversation_tool_calls, public.conversation_tool_operations
  from public, anon, authenticated, service_role;
grant select on public.canonical_conversations, public.conversation_turns,
  public.conversation_tool_calls, public.conversation_tool_operations to service_role;

create function public.canonical_guard_message() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if tg_op in ('UPDATE', 'DELETE') and old.canonical_sequence is not null then
    raise exception using errcode = 'PT409', message = 'Canonical messages are immutable';
  end if;
  if tg_op = 'DELETE' then
    return old;
  end if;
  if new.canonical_sequence is null and exists (
    select 1 from public.canonical_conversations where conversation_id = new.conversation_id
  ) then
    raise exception using errcode = 'PT409', message = 'Canonical conversation requires canonical writer';
  end if;
  return new;
end;
$$;
create trigger canonical_message_guard before insert or update or delete on public.messages
  for each row execute function public.canonical_guard_message();

-- A parent lock serializes commits and snapshot reads across API/voice processes.
create function public.canonical_lock(p_user_id uuid, p_conversation_id uuid)
returns public.canonical_conversations
language plpgsql security definer set search_path = '' as $$
declare v_state public.canonical_conversations;
begin
  perform 1 from public.conversations
    where id = p_conversation_id and user_id = p_user_id for update;
  if not found then
    raise exception using errcode = 'PT404', message = 'Record not found';
  end if;
  select * into v_state from public.canonical_conversations
    where conversation_id = p_conversation_id and user_id = p_user_id;
  if not found or exists (
    select 1 from public.messages where conversation_id = p_conversation_id
      and (canonical_sequence is null or user_id <> p_user_id)
  ) then
    raise exception using errcode = 'PT409', message = 'Legacy or ambiguous history requires review';
  end if;
  return v_state;
end;
$$;

create function public.canonical_create_conversation(p_user_id uuid) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare v_id uuid;
begin
  insert into public.conversations(user_id, title) values (p_user_id, 'New conversation') returning id into v_id;
  insert into public.canonical_conversations(conversation_id, user_id) values (v_id, p_user_id);
  return jsonb_build_object('conversation_id', v_id, 'user_id', p_user_id);
end;
$$;

create function public.canonical_calls(p_message_id uuid) returns jsonb
language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'id', c.id, 'message_id', c.message_id, 'turn_id', c.turn_id, 'ordinal', c.ordinal,
    'name', c.name, 'arguments', c.arguments, 'side_effecting', c.side_effecting,
    'operation_id', o.id, 'operation_state', o.state
  ) order by c.ordinal), '[]'::jsonb)
  from public.conversation_tool_calls c
  left join public.conversation_tool_operations o on o.tool_call_id = c.id
    and o.turn_id = c.turn_id and o.conversation_id = c.conversation_id and o.user_id = c.user_id
  where c.message_id = p_message_id;
$$;

create function public.canonical_receipt(p_message_id uuid, p_replayed boolean) returns jsonb
language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('conversation_id', conversation_id, 'user_id', user_id,
    'message_id', id, 'turn_id', turn_id, 'sequence', canonical_sequence,
    'revision', canonical_revision, 'replayed', p_replayed, 'calls', public.canonical_calls(id))
  from public.messages where id = p_message_id;
$$;

create function public.canonical_commit_event(
  p_user_id uuid, p_conversation_id uuid, p_turn_id uuid, p_event jsonb
) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  v_state public.canonical_conversations;
  v_existing public.messages;
  v_turn uuid := p_turn_id;
  v_message uuid := pg_catalog.gen_random_uuid();
  v_call uuid;
  v_kind text;
  v_role text;
  v_payload jsonb;
  v_item jsonb;
  v_ordinal integer := 0;
  v_outcome text;
  v_side_effecting boolean;
  v_provenance jsonb;
begin
  v_state := public.canonical_lock(p_user_id, p_conversation_id);
  if jsonb_typeof(p_event) is distinct from 'object' or octet_length(p_event::text) > 65536 then
    raise exception using errcode = 'PT422', message = 'Invalid event';
  end if;
  if jsonb_typeof(p_event->'source') is distinct from 'string' or p_event->>'source' !~ '^[A-Za-z0-9:._-]{1,128}$'
     or jsonb_typeof(p_event->'event_id') is distinct from 'string' or p_event->>'event_id' !~ '^[A-Za-z0-9:._-]{1,128}$'
     or p_event->>'modality' is null or p_event->>'modality' not in ('text', 'voice')
     or jsonb_typeof(p_event->'content') is distinct from 'string'
     or length(p_event->>'content') > 16000 then
    raise exception using errcode = 'PT422', message = 'Invalid event';
  end if;
  v_kind := case when p_turn_id is null then 'user' else p_event->>'kind' end;
  if (p_turn_id is null and (p_event - array['source','event_id','modality','content']) <> '{}'::jsonb)
     or (p_turn_id is not null and (p_event - array['source','event_id','modality','content',
         'kind','completion','calls','tool_call_id','outcome','provenance']) <> '{}'::jsonb) then
    raise exception using errcode = 'PT422', message = 'Unexpected event fields';
  end if;
  v_payload := jsonb_build_object('turn_id', p_turn_id, 'event', p_event);
  select * into v_existing from public.messages
    where conversation_id = p_conversation_id and user_id = p_user_id
      and source = p_event->>'source' and source_event_id = p_event->>'event_id';
  if found then
    if v_existing.canonical_payload is distinct from v_payload then
      raise exception using errcode = 'PT409', message = 'Source event payload conflict';
    end if;
    return public.canonical_receipt(v_existing.id, true);
  end if;

  if p_turn_id is null then
    if p_event->>'content' !~ '[^[:space:]]' then
      raise exception using errcode = 'PT422', message = 'Empty user message';
    end if;
    insert into public.conversation_turns(conversation_id, user_id, modality)
      values (p_conversation_id, p_user_id, p_event->>'modality') returning id into v_turn;
    v_provenance := '{"origin":"user","references":[]}'::jsonb;
  else
    perform 1 from public.conversation_turns
      where id = p_turn_id and conversation_id = p_conversation_id and user_id = p_user_id
        and status in ('accepted', 'running');
    if not found then
      raise exception using errcode = 'PT409', message = 'Turn unavailable';
    end if;
    if v_kind is null or v_kind not in ('assistant', 'tool_calls', 'tool_result')
       or p_event->>'completion' is null or p_event->>'completion' not in ('complete', 'interrupted')
       or jsonb_typeof(p_event->'calls') is distinct from 'array'
       or jsonb_array_length(p_event->'calls') > 16 then
      raise exception using errcode = 'PT422', message = 'Invalid message shape';
    end if;
    v_provenance := p_event->'provenance';
    if jsonb_typeof(v_provenance) is distinct from 'object'
       or (v_provenance - array['origin','references']) <> '{}'::jsonb
       or v_provenance->>'origin' is null or v_provenance->>'origin' not in ('assistant','tool','vision')
       or jsonb_typeof(v_provenance->'references') is distinct from 'array'
       or jsonb_array_length(v_provenance->'references') > 32 then
      raise exception using errcode = 'PT422', message = 'Invalid provenance';
    end if;
    for v_item in select value from jsonb_array_elements(v_provenance->'references') loop
      perform 1 from public.messages where id = (v_item #>> '{}')::uuid
        and conversation_id = p_conversation_id and user_id = p_user_id;
      if not found then
        raise exception using errcode = 'PT409', message = 'Invalid provenance reference';
      end if;
    end loop;
    if v_kind = 'tool_calls' then
      if jsonb_array_length(p_event->'calls') = 0 or p_event->>'tool_call_id' is not null
         or p_event->>'outcome' is not null or p_event->>'completion' <> 'complete' then
        raise exception using errcode = 'PT422', message = 'Invalid tool-call group';
      end if;
      for v_item in select value from jsonb_array_elements(p_event->'calls') loop
        if jsonb_typeof(v_item) is distinct from 'object'
           or (v_item - array['name','arguments','side_effecting']) <> '{}'::jsonb
           or v_item->>'name' is null or v_item->>'name' !~ '^[A-Za-z0-9_]{1,128}$'
           or jsonb_typeof(v_item->'arguments') is distinct from 'object'
           or jsonb_typeof(v_item->'side_effecting') is distinct from 'boolean' then
          raise exception using errcode = 'PT422', message = 'Invalid tool call';
        end if;
      end loop;
    elsif v_kind = 'tool_result' then
      v_outcome := p_event->>'outcome';
      if jsonb_array_length(p_event->'calls') <> 0 or p_event->>'tool_call_id' is null
         or v_outcome is null or v_outcome not in ('completed', 'failed', 'unknown')
         or p_event->>'completion' <> 'complete' then
        raise exception using errcode = 'PT422', message = 'Invalid tool result';
      end if;
      v_call := (p_event->>'tool_call_id')::uuid;
      select side_effecting into v_side_effecting from public.conversation_tool_calls
        where id = v_call and turn_id = v_turn and conversation_id = p_conversation_id and user_id = p_user_id;
      if not found or exists (select 1 from public.messages where tool_call_id = v_call) then
        raise exception using errcode = 'PT409', message = 'Unrelated or already resolved call';
      end if;
    elsif jsonb_array_length(p_event->'calls') <> 0 or p_event->>'tool_call_id' is not null
          or p_event->>'outcome' is not null or p_event->>'content' !~ '[^[:space:]]' then
      raise exception using errcode = 'PT422', message = 'Invalid assistant message';
    end if;
  end if;

  v_role := case when v_kind = 'user' then 'user' when v_kind = 'tool_result' then 'tool' else 'assistant' end;
  insert into public.messages(id, conversation_id, user_id, role, content, canonical_sequence,
    canonical_revision, turn_id, source, source_event_id, kind, modality, completion,
    tool_call_id, outcome, provenance, canonical_payload)
  values (v_message, p_conversation_id, p_user_id, v_role, p_event->>'content', v_state.last_sequence + 1,
    v_state.revision + 1, v_turn, p_event->>'source', p_event->>'event_id', v_kind,
    p_event->>'modality', coalesce(p_event->>'completion', 'complete'),
    case when v_kind = 'tool_result' then v_call end, v_outcome, v_provenance, v_payload);

  if v_kind = 'tool_calls' then
    for v_item in select value from jsonb_array_elements(p_event->'calls') loop
      insert into public.conversation_tool_calls(message_id, turn_id, conversation_id, user_id,
        ordinal, name, arguments, side_effecting)
      values (v_message, v_turn, p_conversation_id, p_user_id, v_ordinal,
        v_item->>'name', v_item->'arguments', (v_item->>'side_effecting')::boolean) returning id into v_call;
      if (v_item->>'side_effecting')::boolean then
        insert into public.conversation_tool_operations(tool_call_id, turn_id, conversation_id, user_id)
          values (v_call, v_turn, p_conversation_id, p_user_id);
      end if;
      v_ordinal := v_ordinal + 1;
    end loop;
  elsif v_kind = 'tool_result' and v_side_effecting then
    update public.conversation_tool_operations set state = v_outcome, result_message_id = v_message
      where tool_call_id = v_call and turn_id = v_turn and conversation_id = p_conversation_id
        and user_id = p_user_id and state in ('accepted', 'running');
    if not found then
      raise exception using errcode = 'PT409', message = 'Operation requires reconciliation';
    end if;
  elsif v_kind = 'assistant' then
    if p_event->>'completion' = 'complete' and exists (select 1 from public.conversation_tool_calls c
      left join public.messages r on r.tool_call_id = c.id
      where c.turn_id = v_turn and (r.id is null or r.outcome = 'unknown')) then
      raise exception using errcode = 'PT409', message = 'Unresolved tools prevent completion';
    end if;
    update public.conversation_turns
      set status = case when p_event->>'completion' = 'interrupted' then 'interrupted' else 'completed' end
      where id = v_turn;
  end if;
  update public.canonical_conversations set last_sequence = v_state.last_sequence + 1, revision = v_state.revision + 1
    where conversation_id = p_conversation_id and user_id = p_user_id;
  update public.conversations set last_message_at = now() where id = p_conversation_id and user_id = p_user_id;
  return public.canonical_receipt(v_message, false);
exception when invalid_text_representation then
  raise exception using errcode = 'PT422', message = 'Invalid canonical identifier';
end;
$$;

create function public.canonical_read_history(
  p_user_id uuid, p_conversation_id uuid, p_after bigint default 0,
  p_revision bigint default null, p_limit integer default 100
) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  v_state public.canonical_conversations;
  v_messages jsonb;
  v_turns jsonb;
  v_next bigint;
begin
  v_state := public.canonical_lock(p_user_id, p_conversation_id);
  if p_after is null or p_after < 0 or p_after > v_state.last_sequence
     or p_limit is null or p_limit < 1 or p_limit > 200 then
    raise exception using errcode = 'PT422', message = 'Invalid history cursor';
  end if;
  if (p_revision is null and p_after <> 0) or (p_revision is not null and p_revision <> v_state.revision) then
    raise exception using errcode = 'PT409', message = 'History revision changed; restart read';
  end if;
  select coalesce(jsonb_agg(jsonb_build_object('id', m.id, 'turn_id', m.turn_id,
    'sequence', m.canonical_sequence, 'role', m.role, 'kind', m.kind, 'content', m.content,
    'source', m.source, 'event_id', m.source_event_id, 'modality', m.modality, 'completion', m.completion,
    'tool_call_id', m.tool_call_id, 'outcome', m.outcome, 'provenance', m.provenance,
    'calls', public.canonical_calls(m.id)) order by m.canonical_sequence), '[]'::jsonb),
    coalesce(max(m.canonical_sequence), p_after)
    into v_messages, v_next
    from (select * from public.messages where conversation_id = p_conversation_id and user_id = p_user_id
      and canonical_sequence > p_after order by canonical_sequence limit p_limit) m;
  select coalesce(jsonb_agg(jsonb_build_object('id', t.id, 'status', t.status, 'modality', t.modality)
    order by t.id), '[]'::jsonb) into v_turns
    from public.conversation_turns t where t.conversation_id = p_conversation_id and t.user_id = p_user_id
      and t.id in (select (value->>'turn_id')::uuid from jsonb_array_elements(v_messages));
  return jsonb_build_object('conversation_id', p_conversation_id, 'user_id', p_user_id,
    'revision', v_state.revision, 'last_sequence', v_state.last_sequence, 'after_sequence', p_after,
    'next_sequence', v_next, 'has_more', v_next < v_state.last_sequence, 'messages', v_messages, 'turns', v_turns);
end;
$$;

revoke all on function public.canonical_guard_message(), public.canonical_lock(uuid, uuid),
  public.canonical_calls(uuid), public.canonical_receipt(uuid, boolean),
  public.canonical_create_conversation(uuid), public.canonical_commit_event(uuid, uuid, uuid, jsonb),
  public.canonical_read_history(uuid, uuid, bigint, bigint, integer)
  from public, anon, authenticated, service_role;
grant execute on function public.canonical_create_conversation(uuid),
  public.canonical_commit_event(uuid, uuid, uuid, jsonb),
  public.canonical_read_history(uuid, uuid, bigint, bigint, integer) to service_role;

commit;
