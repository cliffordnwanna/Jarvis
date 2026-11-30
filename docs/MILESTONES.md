# JARVIS milestones M1-M9 (definitions, status, gates)

Reconstructed 2026-11-30 from the approved revised order (canonical history first, vision last) and the owner's later decisions:
slim the distributed machinery (no projection cursors, fencing, leases or reconciliation), fix voice quality and memory routing first,
camera last. Nothing here is a commitment to build in this order: the owner decides after the memory eval.
Every milestone ships behind a flag (off by default), with a baseline-relative diff, tests, exact results and unresolved risks.

| # | Milestone | Scope | Status today | Gate to call it done |
|---|---|---|---|---|
| M1 | Canonical conversation contract | One authoritative committed history in PostgreSQL: message identity and sequence, turn and source-event identity, tool-call/result links, modality, idempotent commits, server-issued IDs for new conversations (legacy IDs keep working), legal operation states | Draft only: `backend/db/canonical.py`, `migrations/005` (no cursor tables), rollback, offline tests. **Not applied.** Its SQL tests (`tests/canonical.sql`) have never run | Backup verified; `canonical.sql` read for destructive statements; 005 applied; two-user ownership/RLS/idempotency/concurrent-commit tests pass; pre-existing rows verified by ID |
| M2 | Shared text and voice history | Text and voice commit the same turns through one `commit_turn()` with an idempotency key; voice hydrates from SQL; one serialized writer per voice session | Partly: voice writes go through a serialized thread queue; both modalities still write the legacy `messages` rows | Cross-modal continuation tests (text then voice, voice then text); replay/ordering tests; interrupted utterances recorded as interrupted |
| M3 | Shared context and memory | One context builder for both modalities; summary lookup scoped to the active conversation (done); person/memory routing fix (built, eval pending); voice gets the same profile, name, location and world context; idempotent memory extraction keyed by turn; conversation-scoped summaries; lean tool set | Routing fix deployed and being scored; voice does not yet know your name or location | Eval criteria in `docs/EVAL_CRITERIA.md` met; voice answers "what's my name" and location questions; token cost per turn falls (separate goal) |
| M4 | Tool-operation states (slimmed) | Stable operation ID per side-effecting call; legal transitions accepted, running, completed, failed, unknown; an unknown outcome is never auto-replayed. **No** leases, fencing or reconciliation service | Schema in 005 only | Transition tests; destructive-operation restrictions and tool identity injection preserved |
| M5 | Webcam publishing and track management | Explicit camera activation, visible status, token grants limited to mic and camera, worker accepts only the validated user's camera track, reconnect and cleanup | Not started | Track-validation tests with fake participants; SDK signatures inspected before coding |
| M6 | Bounded frame buffer | In-memory only, about 1 fps sampling, 1-3 frames, maximum age, cleared on camera-off/unsubscribe/session end, never logged or persisted | Not started | Bounds, staleness and cleanup tests |
| M7 | On-demand vision | `inspect_current_view` returns ok / no_camera / stale / denied / error; vision model sees one frame and the question, no tools; its output is untrusted text; findings stored as a read-only tool result; existing TTS speaks it | Not started | Fake-model tests including no-camera and stale; real image inference gate |
| M8 | Frontend camera and transcript | Camera toggle (off by default), worker acknowledgement so the badge means "JARVIS is receiving", transcript shows "JARVIS looked at your camera" without the image | Assistant transcript lines now published (deployed) | Playwright with a fake media stream |
| M9 | Integration and regression | Phase 1 suite plus everything above; deploy behind flags | Continuous: 101 offline tests pass | The release gates below |

## Release gates (separate from the milestones; none are met by offline tests)
PostgreSQL checkpoint integration; two-user Supabase isolation and RLS with real accounts; composite ownership constraints; real LiveKit
audio and video sessions; real image inference with the configured provider; cross-process recovery and reconnect.

## Cross-cutting items already decided
- Voice latency: Deepgram TTS (sample chosen by ear), English-only STT (deployed), push-to-talk and preemptive generation after the eval.
- Observability: `agent_traces` table and streamed "How I answered" steps, after the routing fix is scored.
- Memory v2 (entities + facts + curator) comes after the eval, never before.
