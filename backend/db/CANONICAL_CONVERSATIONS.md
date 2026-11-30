# Canonical conversation contract: Milestone 1

This foundation is **dormant**. No HTTP endpoint, agent, voice worker or tool imports it. Existing text/voice persistence, checkpoint ownership checks, frontend interfaces and Phase 1 safeguards are unchanged. It must not be activated before later consistency/recovery gates and isolated database verification pass.

## Authority and internal interface

[canonical.py](canonical.py) defines a provider-neutral contract using existing Pydantic and Supabase dependencies:

- `create_conversation(authenticated_user_id)` creates a fresh database-generated conversation UUID and canonical state atomically. It never accepts an existing conversation ID.
- `commit_event(user_id, conversation_id, UserTurn(...))` accepts the user message and its new turn together. `commit_event(..., MessageEvent(...), turn_id=...)` records assistant content, a group of calls, or a result. These functions persist data only; they do not execute tools or perform recovery.
- `read_history(...)` returns an owned, sequence-ordered page plus snapshot revision and read cursor. The server validates cursor scope, position and revision. A read cursor is not a projection cursor, nor permission to advance runtime state.
- `reconstruct_history(pages)` validates a complete consistent snapshot and retains call IDs, arguments, individual results, operation identities/states, interruption and provenance. It does not generate LangGraph or LiveKit objects. Missing/unknown results, mixed snapshots, malformed legacy records and unrelated calls/turns fail closed.

All callers must supply the server-validated identity, not request-body ownership. Python checks the parent through the existing ownership helper. SQL independently rechecks parent ownership under lock. RPC execution is granted only to `service_role`; browser `anon`/`authenticated` roles cannot call it. Models forbid extra fields such as user ID, message ID, sequence and authoritative cursor state in event payloads.

## Additive schema

[005_canonical_conversations.sql](migrations/005_canonical_conversations.sql) is a draft for an explicitly isolated Supabase development database, **not executed or installed automatically**. It assumes the checked-in core schema, PostgreSQL 13+ (`gen_random_uuid`), and Supabase roles. Existing deployed schema, extension layout, grants and inconsistencies must be reviewed before any authorized execution.

| Record | Purpose |
|---|---|
| Existing `conversations` | Retains existing IDs, owners, titles and historical records; adds a composite owner key. |
| Existing `messages` | Remains canonical committed content. Nullable additive columns hold sequence/revision, turn/event identity, kind, modality, completion, call reference, result outcome, provenance and normalized event payload. All are null on legacy rows; no backfill. |
| `canonical_conversations` | Explicit opt-in marker for newly created canonical conversations; database-owned last sequence, revision and contract version. |
| `conversation_turns` | Stable turn UUID, owned conversation, origin modality and completion/interruption status. |
| `conversation_tool_calls` | Separate stable call UUID per ordinal in an assistant call group, validated arguments, and side-effect classification. |
| `conversation_tool_operations` | Stable operation UUID tied to one side-effecting call and turn; accepted/running/completed/failed/unknown state and exact result reference. No execution/claim/retry dispatcher. |

Composite foreign keys join conversation/owner, turn/conversation/owner, call-group message/kind/turn/owner, and result-message/call/turn/owner. A read-only call cannot receive a side-effect operation. New canonical bookkeeping is backend-only, with RLS enabled, no browser policies/grants, and no direct service-role writes; the security-definer RPCs perform mutations with an empty search path and qualified relations.

The new message-to-conversation ownership FK is `NOT VALID`: it preserves existing inconsistent historical rows without silently repairing or deleting them, while enforcing the constraint on new/changed rows. Validation of those pre-existing rows is a separate gate. Existing RLS policies are retained, with a restrictive browser policy excluding canonical messages. The service role remains trusted and bypasses RLS; this is not certification of every deployed grant or database administrator path.

## Ordering, idempotency and revisions

Every commit locks the owned conversation row before reading canonical state. Within one transaction it validates the event, allocates the next sequence/revision, writes the message and related turn/calls/operations, and returns a confirmed receipt. Exceptions roll back all parts. IDs and sequences are database-generated, not event fields.

Uniqueness is `(conversation_id, source, source_event_id)`. The trusted producer's source must include the session/generation namespace where relevant. Identical normalized JSON under the same event identity returns the original message/turn/sequence/commit-revision and `replayed=true`, even after the turn finishes. A different payload is 409. The immutable stored payload is compared as JSONB, not matched against historical text. IDs and ordinals preserve multiple calls with identical names/arguments as distinct legitimate calls.

Each new event increments revision once, including any associated turn/operation result-state update in that atomic batch. Replays and rejected events increment neither sequence nor revision. Receipt revision is the original event's commit revision; history revision is the current snapshot revision. A receipt's call metadata can reflect a subsequently recorded operation result; use history for a consistent current snapshot.

Pages are bounded to 1-200 messages. The next request carries the returned conversation/sequence/revision. A changed revision yields 409 and requires restarting the snapshot read. The reconstruction helper validates all pages from sequence zero through the snapshot end; gaps in sequence values are permitted, but reordering, duplicate IDs, missing pages and inconsistent metadata are not silently fixed. Status-only transitions and stored projection-cursor advancement are deliberately not exposed in Milestone 1; future mutation APIs must bump revision under the same lock.

## Tool results and uncertainty

Call groups create an `accepted` operation only for side-effecting calls. A trusted later result event may record `completed`, `failed` or `unknown`, atomically associating the result and operation state. This records the caller's confirmed outcome; it is not proof that an external service ran, nor tool-execution wiring. `running` is reserved in the schema for the later execution boundary.

One result record per call is currently allowed. Duplicate delivery uses the original source-event ID; a different event cannot overwrite that result. Unknown outcomes remain unknown, block successful assistant completion and block model-ready reconstruction. Interrupted partial output can still be recorded without claiming success. Explicit reconciliation evidence/events, execution fencing and retry handling belong to Milestone 4 and may require additive schema refinement; they are not implemented here. Automatic memory-extraction operations also remain unwired.

## Legacy boundary and preservation

Only the internal creation RPC enrolls a conversation. Existing conversations, including apparently empty ones with possible legacy checkpoints, are not adopted. A canonical read/write against an unenrolled ID returns 409. No checkpoints are read, matched, migrated, cleared or modified. A legacy writer cannot insert into an enrolled canonical conversation. Canonical messages are immutable through update/delete; canonical deletion is unsupported and fails closed. Existing deletion behavior for unenrolled legacy conversations is unchanged.

No old content, metadata, turn ordering or tool relationships are guessed. Existing raw SQL messages remain readable by the unchanged legacy endpoints; they are not presented as reconstructable canonical records.

## Rollback

[The rollback draft](migrations/rollback/005_canonical_conversations.sql) removes only the new schema objects, with no `CASCADE`. It refuses if any canonical state, message, turn, call or operation exists. After canonical data is created, preserving it takes a separately reviewed migration/retirement plan; dropping the schema is not a safe rollback. Neither direction was executed during this milestone.

## Validation

Offline application contract tests:

```powershell
& .\venv\Scripts\python.exe -m unittest backend.tests.test_canonical -v
& .\venv\Scripts\python.exe -m unittest discover -s backend\tests -t . -v
```

They use the Phase 1 socket-blocking harness, real validation/reconstruction code and mocked RPC responses. They prove ownership preflight, request/response validation, stable identity forwarding, error propagation and reconstruction; **they do not execute PostgreSQL allocation, locking, uniqueness, FKs or RLS**.

[canonical.sql](../tests/canonical.sql) contains real SQL assertions for those boundaries, to be run only in an explicitly isolated, approved database after migration review. It requires two existing test profiles and connection-local settings `jarvis.isolated_database=yes`, `jarvis.test_user_a` and `jarvis.test_user_b`. It never discovers the application's database URL; every fixture write rolls back. These settings are an acknowledgement, not an automatic guarantee that the operator selected a non-production database.

The SQL script has **not been run**. PostgreSQL CLI tools and a SQL parser are not available locally, and no isolated database was supplied. Actual SQL compilation/execution, concurrent multi-process races, privilege/RLS behavior, migration and rollback behavior remain unverified. No dependencies were added to work around that boundary. No live provider, Supabase or checkpoint certification is claimed.
