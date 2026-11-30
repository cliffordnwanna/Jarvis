-- NOT executed by unittest. Run only after review in an explicitly isolated Supabase DB.
-- Requires two existing test profiles and migration 005. All fixture writes roll back.
-- Set jarvis.isolated_database = 'yes', jarvis.test_user_a and jarvis.test_user_b
-- on this connection explicitly. Never use the application's DATABASE_URL implicitly.
begin;

create function pg_temp.response_event(p_kind text, p_event text, p_content text default '') returns jsonb
language sql as $$
  select jsonb_build_object('source', 'sql-test', 'event_id', p_event, 'modality', 'voice',
    'kind', p_kind, 'content', p_content, 'completion', 'complete', 'calls', '[]'::jsonb,
    'tool_call_id', null, 'outcome', null,
    'provenance', jsonb_build_object('origin', 'tool', 'references', '[]'::jsonb));
$$;

do $$
declare
  a uuid;
  b uuid;
  c uuid;
  foreign_c uuid;
  legacy uuid;
  t uuid;
  other_t uuid;
  call_read uuid;
  call_write uuid;
  op uuid;
  group_id uuid;
  first jsonb;
  duplicate jsonb;
  event jsonb;
  receipt jsonb;
  history jsonb;
  initial_history jsonb;
begin
  if current_setting('jarvis.isolated_database', true) is distinct from 'yes' then
    raise exception 'Explicit isolated-database acknowledgement required';
  end if;
  a := current_setting('jarvis.test_user_a')::uuid;
  b := current_setting('jarvis.test_user_b')::uuid;
  if a = b or not exists (select 1 from public.users where id = a)
           or not exists (select 1 from public.users where id = b) then
    raise exception 'Two distinct existing isolated test profiles required';
  end if;
  if has_function_privilege('authenticated', 'public.canonical_commit_event(uuid,uuid,uuid,jsonb)', 'execute')
     or has_function_privilege('anon', 'public.canonical_read_history(uuid,uuid,bigint,bigint,integer)', 'execute')
     or has_table_privilege('authenticated', 'public.conversation_tool_operations', 'insert') then
    raise exception 'Canonical functions/tables exposed to client roles';
  end if;
  c := (public.canonical_create_conversation(a)->>'conversation_id')::uuid;
  foreign_c := (public.canonical_create_conversation(b)->>'conversation_id')::uuid;
  event := jsonb_build_object('source','sql-test','event_id','user-1','modality','text','content','Prepare');

  begin
    perform public.canonical_read_history(a, foreign_c);
    raise exception 'Foreign read allowed';
  exception when sqlstate 'PT404' then null;
  end;
  begin
    perform public.canonical_commit_event(a, foreign_c, null, event);
    raise exception 'Foreign turn/message allowed';
  exception when sqlstate 'PT404' then null;
  end;
  begin
    insert into public.conversation_turns(conversation_id,user_id,modality) values (c,b,'text');
    raise exception 'Cross-owner turn FK missing';
  exception when foreign_key_violation then null;
  end;

  first := public.canonical_commit_event(a,c,null,event);
  t := (first->>'turn_id')::uuid;
  duplicate := public.canonical_commit_event(a,c,null,event);
  if (first - 'replayed') is distinct from (duplicate - 'replayed') or duplicate->>'replayed' <> 'true'
     or (select count(*) from public.messages where conversation_id=c) <> 1 then
    raise exception 'Duplicate event inserted another message or changed its identity/revision';
  end if;
  begin
    perform public.canonical_commit_event(a,c,null,event || '{"content":"Different"}'::jsonb);
    raise exception 'Conflicting event reused';
  exception when sqlstate 'PT409' then null;
  end;
  begin
    perform public.canonical_commit_event(a,c,null,event || '{"sequence":99}'::jsonb);
    raise exception 'Caller-supplied sequence accepted';
  exception when sqlstate 'PT422' then null;
  end;

  event := pg_temp.response_event('tool_calls','calls-1') || jsonb_build_object('calls', jsonb_build_array(
    jsonb_build_object('name','get_goals','arguments','{}'::jsonb,'side_effecting',false),
    jsonb_build_object('name','create_reminder','arguments','{"text":"Prepare"}'::jsonb,'side_effecting',true)));
  receipt := public.canonical_commit_event(a,c,t,event);
  group_id := (receipt->>'message_id')::uuid;
  call_read := (receipt->'calls'->0->>'id')::uuid;
  call_write := (receipt->'calls'->1->>'id')::uuid;
  op := (receipt->'calls'->1->>'operation_id')::uuid;
  if jsonb_array_length(receipt->'calls') <> 2 or call_read = call_write or op is null
     or receipt->'calls'->1->>'operation_state' <> 'accepted' then
    raise exception 'Tool group or operation identities lost';
  end if;
  duplicate := public.canonical_commit_event(a,c,t,event);
  if duplicate->'calls' is distinct from receipt->'calls' then
    raise exception 'Tool replay regenerated call/operation IDs';
  end if;
  begin
    perform public.canonical_commit_event(b,c,t,event);
    raise exception 'Foreign operation intent accepted';
  exception when sqlstate 'PT404' then null;
  end;
  begin
    insert into public.conversation_tool_operations(tool_call_id,turn_id,conversation_id,user_id)
      values (call_read,t,c,a);
    raise exception 'Read-only call accepted a side-effect operation';
  exception when foreign_key_violation then null;
  end;
  begin
    insert into public.conversation_tool_calls(message_id,turn_id,conversation_id,user_id,ordinal,name,arguments,side_effecting)
      values (group_id,t,c,b,2,'bad_owner','{}',true);
    raise exception 'Cross-owner tool call allowed';
  exception when foreign_key_violation then null;
  end;
  begin
    update public.conversation_tool_operations set user_id=b where id=op;
    raise exception 'Cross-owner operation allowed';
  exception when foreign_key_violation then null;
  end;
  initial_history := public.canonical_read_history(a,c);
  begin
    perform public.canonical_commit_event(a,c,t,pg_temp.response_event('assistant','premature','Done'));
    raise exception 'Unresolved operations treated as successful completion';
  exception when sqlstate 'PT409' then null;
  end;
  if public.canonical_read_history(a,c) is distinct from initial_history then
    raise exception 'Rejected completion advanced revision or left a partial write';
  end if;

  event := pg_temp.response_event('tool_result','result-1','Goals found') ||
    jsonb_build_object('tool_call_id',call_read,'outcome','completed');
  perform public.canonical_commit_event(a,c,t,event);
  event := pg_temp.response_event('tool_result','result-2','Reminder confirmed') ||
    jsonb_build_object('tool_call_id',call_write,'outcome','completed');
  perform public.canonical_commit_event(a,c,t,event);
  begin
    update public.conversation_tool_operations set result_message_id =
      (select id from public.messages where tool_call_id=call_read) where id=op;
    raise exception 'Operation accepted another call result';
  exception when foreign_key_violation then null;
  end;
  perform public.canonical_commit_event(a,c,t,pg_temp.response_event('assistant','answer-1','Prepared') ||
    '{"completion":"interrupted"}'::jsonb);
  history := public.canonical_read_history(a,c);
  if history->>'revision' <> '5' or history->>'last_sequence' <> '5'
     or (select array_agg((value->>'sequence')::int order by ordinality)
         from jsonb_array_elements(history->'messages') with ordinality) <> array[1,2,3,4,5]
     or history->'messages'->2->>'tool_call_id' <> call_read::text
     or history->'messages'->3->>'tool_call_id' <> call_write::text
     or history->'messages'->1->'calls'->1->>'operation_state' <> 'completed'
     or history->'turns'->0->>'status' <> 'interrupted' then
    raise exception 'Sequence, revision, result linkage or interruption not preserved';
  end if;
  history := public.canonical_read_history(a,c,0,null,2);
  if history->>'has_more' <> 'true' or history->>'next_sequence' <> '2' then
    raise exception 'Invalid first-page cursor';
  end if;
  history := public.canonical_read_history(a,c,2,5,200);
  if history->>'has_more' <> 'false' or jsonb_array_length(history->'messages') <> 3 then
    raise exception 'Invalid continuation cursor';
  end if;
  receipt := public.canonical_commit_event(a,c,null,
    '{"source":"sql-test","event_id":"user-2","modality":"voice","content":"Next"}');
  other_t := (receipt->>'turn_id')::uuid;
  begin
    perform public.canonical_read_history(a,c,2,5);
    raise exception 'Stale snapshot revision accepted';
  exception when sqlstate 'PT409' then null;
  end;
  begin
    perform public.canonical_commit_event(a,c,other_t,pg_temp.response_event('tool_result','unrelated','Wrong') ||
      jsonb_build_object('tool_call_id',call_write,'outcome','completed'));
    raise exception 'Unrelated turn result accepted';
  exception when sqlstate 'PT409' then null;
  end;
  event := pg_temp.response_event('tool_calls','calls-unknown') || jsonb_build_object('calls', jsonb_build_array(
    jsonb_build_object('name','create_reminder','arguments','{}'::jsonb,'side_effecting',true)));
  receipt := public.canonical_commit_event(a,c,other_t,event);
  call_write := (receipt->'calls'->0->>'id')::uuid;
  op := (receipt->'calls'->0->>'operation_id')::uuid;
  perform public.canonical_commit_event(a,c,other_t,pg_temp.response_event('tool_result','unknown-result','Unconfirmed') ||
    jsonb_build_object('tool_call_id',call_write,'outcome','unknown'));
  begin
    perform public.canonical_commit_event(a,c,other_t,pg_temp.response_event('assistant','unknown-success','Done'));
    raise exception 'Unknown side effect treated as successful completion';
  exception when sqlstate 'PT409' then null;
  end;
  if (select state from public.conversation_tool_operations where id=op) <> 'unknown' then
    raise exception 'Unknown operation state lost';
  end if;
  perform public.canonical_commit_event(a,c,other_t,pg_temp.response_event('assistant','unknown-partial','Interrupted') ||
    '{"completion":"interrupted"}'::jsonb);
  begin
    insert into public.messages(conversation_id,user_id,role,content) values(c,a,'user','Legacy write');
    raise exception 'Legacy writer polluted canonical history';
  exception when sqlstate 'PT409' then null;
  end;

  insert into public.conversations(user_id,title) values(a,'Legacy fixture') returning id into legacy;
  insert into public.messages(conversation_id,user_id,role,content) values(legacy,a,'user','Preserve me');
  begin
    perform public.canonical_read_history(a,legacy);
    raise exception 'Ambiguous legacy history adopted';
  exception when sqlstate 'PT409' then null;
  end;
  begin
    insert into public.messages(conversation_id,user_id,role,content) values(legacy,b,'user','Wrong owner');
    raise exception 'Legacy parent-owner FK missing';
  exception when foreign_key_violation then null;
  end;
  if (select content from public.messages where conversation_id=legacy) <> 'Preserve me' then
    raise exception 'Legacy data changed';
  end if;
  raise notice 'Canonical SQL assertions passed; fixture writes will roll back';
end;
$$;
rollback;
