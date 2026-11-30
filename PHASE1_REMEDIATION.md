# Phase 1 security and reliability completion report

Date: 29 November 2026. Scope: Phase 1 application remediation only.

**Application changes and isolated regressions are complete. Production multi-user isolation is NOT certified.** An explicitly isolated Supabase project with two real test accounts is still required, followed by separate review of database safeguards. No production connection, data change, memory reseeding/deletion, migration, deployment, DNS change or Phase 2 implementation was performed. No commits were created.

## Baseline and preservation

The original read-only audit and approved implementation plan were recovered from the preceding session. This session began with 27 modified tracked files plus unfinished untracked helpers/tests, not just five files. All incoming changed/untracked files were copied and SHA-256 hashed before editing. The baseline and binary diff are retained outside the repository in this session's `files/phase1-baseline` directory.

All five original modifications were read and preserved:

| Original file | Preservation evidence |
|---|---|
| [backend/main.py](backend/main.py) | Token-level streaming and whitespace preserved; regression exercises separate `Hello`, space, `world` chunks. Completion now follows persistence, intentionally. |
| [backend/livekit_agent.py](backend/livekit_agent.py) | Byte-identical to this session's incoming file. VAD settings, transcript publishing and no automatic greeting retained. |
| [frontend/app/page.tsx](frontend/app/page.tsx) | Buffered SSE, greeting and interim/final transcript handling retained. Chromium test splits SSE into three-byte chunks. Added explicit errors and a stale-account transcript guard. |
| [frontend/components/VoiceMode.tsx](frontend/components/VoiceMode.tsx) | Byte-identical to this session's incoming file, including earlier account cleanup and interim/final handling. |
| [DEPLOY_PHASE6.md](DEPLOY_PHASE6.md) | Byte-identical to this session's incoming file; its existing edits remain untouched. |

No files from the incoming manifest were removed. Changes to overlapping files were integrated rather than reset or overwritten.

## Findings addressed

1. Conversation UUID/role validation, ownership on metadata/messages/agent/token/deletion paths, parent/child user filters and fail-closed storage errors.
2. Actual LangGraph state/checkpointer isolation. New keys are `user_uuid:conversation_uuid`; existing bare UUID checkpoints are retained only when the stored owner matches. Ownerless/foreign legacy checkpoints are rejected. Checkpoint deletion failures prevent conversation deletion.
3. Person ownership before child reads/writes, allowlisted updates, relationship RPC result validation, parent checks on reminder/nudge mutations, and rejection of inconsistent cross-owner cascade deletes.
4. Authentication on both legacy proxy routes; production debug routes closed even if debug is enabled; global briefing trigger always unavailable.
5. Restricted arithmetic AST, approved functions/constants, percentages and modulo, bounded numeric growth, input length, node count, depth, powers and rounding precision.
6. Mem0 `stored` / `no_change` / `failed` contract propagated through text and voice tools; conditional acknowledgement instructions; automatic extraction reports its outcome over SSE. Empty/invalid write responses never produce a save acknowledgement. Structured/relationship/profile/location/cache/nudge writes now check confirmation where previously missing.
7. Actual 429 plus Retry-After, preflight bypass and allowed-origin CORS on validation/authentication/rate/storage errors.
8. Account-keyed thread restoration with server verification, logout/switch cleanup, stale-result rejection and same-account token-refresh preservation.

Memory lifecycle deletion remains disabled. No existing memories were changed by tests. `no_change` deliberately means **no new write confirmed**, not that a new fact was saved or that the provider's internal extraction was independently verified.

## Files changed and why

The following is the entire Phase 1 working-tree inventory, including work already present when this session started.

| Files | Purpose / provenance |
|---|---|
| [ownership.py](backend/ownership.py) | Incoming helper extended with parent validation and safe-cascade guard; shared UUID, ownership, confirmed-write and conversation-turn boundaries. |
| [auth.py](backend/auth.py) | Incoming authenticated UUID normalization and development gate retained. |
| [main.py](backend/main.py), [agent.py](backend/agent.py) | Request validation/ownership, persistence-before-DONE, explicit stream/memory errors, truthful memory instructions and bounded agent generation. |
| [checkpointer.py](backend/db/checkpointer.py), [builder.py](backend/context/builder.py) | Authorized compatible checkpoint selection/deletion and owner-scoped summaries; graph step bound. |
| [conversations.py](backend/routers/conversations.py), [memory.py](backend/routers/memory.py) | Incoming owned conversation/message CRUD and legacy routes retained. |
| [people.py](backend/routers/people.py), [relationship_tools.py](backend/tools/relationship_tools.py) | Person and child authorization, update allowlist, confirmed writes, partial failures and validated relationship search results. |
| [reminders.py](backend/routers/reminders.py), [nudges.py](backend/routers/nudges.py), [goals.py](backend/routers/goals.py), [goal_tools.py](backend/tools/goal_tools.py) | Owned mutations; reminders/nudges validate referenced people, including bulk dismissal. |
| [users.py](backend/routers/users.py), [world_tools.py](backend/tools/world_tools.py) | Confirm profile/location writes; validate linked nudge person. |
| [context.py](backend/routers/context.py), [briefing.py](backend/routers/briefing.py) | Incoming guards against hydrating foreign people from inconsistent events retained. |
| [cache.py](backend/db/cache.py), [nudge_engine.py](backend/nudge_engine.py), [scheduler.py](backend/scheduler.py) | Confirm persistence before counting or marking delivery; log write failures; scheduler mutations retain database-derived owner filters. Scheduling architecture unchanged. |
| [llm.py](backend/routers/llm.py) | Authenticated allowlisted bounded proxy, total provider deadline and explicit upstream errors/cleanup. |
| [rate_limit.py](backend/middleware/rate_limit.py), [request_safety.py](backend/middleware/request_safety.py) | Incoming actual 429 response, body/time bounds, sanitized pre-stream errors and CORS ordering retained and exercised. |
| [search_tools.py](backend/tools/search_tools.py) | Incoming AST evaluator retained; percentage normalization corrected to permit binary modulo. |
| [mem0_client.py](backend/memory/mem0_client.py), [tools.py](backend/memory/tools.py), [memory_files.py](backend/memory/memory_files.py) | Explicit memory outcomes, confirmed structured create and sanitized write errors. |
| [voice router](backend/routers/voice.py), [voice conversation](backend/voice/conversation.py), [tool_adapter.py](backend/voice/tool_adapter.py) | Incoming owned token/session/turn guards retained; adapter no longer logs tool arguments or exposes raw exceptions. |
| [livekit_agent.py](backend/livekit_agent.py), [VoiceMode.tsx](frontend/components/VoiceMode.tsx), [DEPLOY_PHASE6.md](DEPLOY_PHASE6.md) | Existing user modifications retained unchanged this session. No voice pipeline redesign. |
| [page.tsx](frontend/app/page.tsx), [account-session.ts](frontend/lib/account-session.ts), [api.ts](frontend/lib/api.ts) | Incoming account isolation retained; explicit persistence errors, premature EOF detection and stale transcript guard added. |
| [backend/tests](backend/tests) | Offline harness and 52 regression tests; obsolete expected-failure markers removed. |
| [frontend/tests](frontend/tests), [playwright.config.mjs](frontend/playwright.config.mjs) | Four existing Node helper tests plus three mounted Chromium account/SSE regression tests. |
| [package.json](frontend/package.json), [package-lock.json](frontend/package-lock.json), [.gitignore](.gitignore) | Compatible browser test tooling, locked dependencies and ignored generated browser results. |
| [README.md](README.md), [this report](PHASE1_REMEDIATION.md) | Test instructions, full authorization inventory, limitations and review gates. |

## Authorization inventory

**Fixed** includes previously started remediation retained and verified here. **Verified (inspection)** means source review plus missing-auth coverage, not a positive live integration test. **Untested** means the listed boundary was not executed. Every private API operation is enumerated dynamically by the missing-auth regression and rejected before database/provider work. External services are mocked in all runtime tests.

### API operations

| Operations | Result | Evidence / remaining boundary |
|---|---|---|
| POST `/agent` | Fixed, tested | JWT-derived state; foreign IDs blocked before context/graph; invalid UUIDs/roles/body identity rejected; persistence failures explicit. |
| GET `/world-state` | Verified | Auth and CORS exercised; cache read uses authenticated UUID. Actual database cache behavior untested. |
| POST, GET `/conversations` | Fixed, tested | Creation collision/foreign owner rejected; list scoped by owner. |
| GET, PATCH, DELETE `/conversations/{id}` | Fixed, tested | Owned UUID required; missing/foreign responses identical; checkpoint and cascade guards. |
| GET `/conversations/{id}/messages` | Fixed, tested | Parent plus message owner filters. |
| GET `/memory/conversations` | Verified (inspection) | Owner-filtered list; auth regression. |
| GET, DELETE `/memory/conversations/{id}` | Fixed, tested | Same owned message/delete boundaries as canonical routes. |
| POST `/memory/search` | Verified (inspection) | JWT UUID supplied to RAG RPC; deployed RPC/grants untested. |
| GET, POST `/people` | Verified (inspection) | Owner-filtered listing, server-assigned creation owner and allowlist. Auth regression. |
| GET `/people/overdue` | Verified (inspection) | Owner-filtered query; auth regression. |
| POST `/people/search` | Fixed | Server identity; relationship results validate note and parent ownership. Poisoned-result regression. |
| GET, PATCH, DELETE `/people/{id}` | Fixed, tested | Owned parent, allowlisted fields, owner-filtered children, cascade guard. |
| GET, POST `/people/{id}/notes` | Fixed, tested | Parent checked before provider/database work; child owner filters; confirmed write. |
| GET, POST `/people/{id}/events` | Fixed, tested | Parent checked; body cannot replace owner/parent; child owner filters. |
| POST `/people/{id}/log` | Fixed, tested | Parent checked; owned interaction and contact update. |
| GET `/people/suggest-message/{id}` | Fixed, tested | Foreign parent denied before generation; notes/events owner-filtered. |
| GET, POST `/goals` | Verified (inspection) | Server owner on insert, owner-filtered active goals; auth regression. |
| PATCH, DELETE `/goals/{id}`, POST `/goals/{id}/touch` | Fixed, tested | Owned UUID required; confirmed update; delete preserves archival semantics. |
| GET, POST `/reminders` | Fixed | Owner filter and referenced-person validation; foreign-parent creation tested; live list integration untested. |
| DELETE `/reminders/{id}` | Fixed, tested | Child and referenced-parent ownership checked; existing completion semantics retained. |
| GET, DELETE `/nudges` | Fixed | List and bulk dismissal validate referenced people; bulk poisoned-parent rejection tested. |
| DELETE `/nudges/{id}`, POST `/nudges/{id}/action` | Fixed, tested | Child and parent checks; confirmed owner-filtered update. |
| GET, PATCH `/users/profile` | Verified; reliability fixed | JWT ID only, allowlisted fields; empty write confirmation fails. |
| POST `/context/update`, GET `/context/latest` | Verified; reliability fixed | JWT ID scopes goals/events/cache/nudges; event parent guard; cache confirmation tested. Full sensor/provider integration untested. |
| GET `/briefing/morning` | Fixed (inspection) | JWT-scoped people/goals/events; guard before hydrating event people; auth regression. Live generation untested. |
| GET `/voice/token` | Fixed, tested | Foreign conversation refused; room/identity derived from JWT; worker rechecks room, participant and owned conversation. Real LiveKit token/session integration untested. |
| POST `/llm/chat/completions`, GET `/llm/models` | Fixed, tested | Missing/expired JWT rejected; provider bounds/identity/cleanup and rejection tested. |
| GET `/debug/context`, GET/DELETE `/debug/memories` | Fixed, tested | 404 in production regardless of debug flag; development requires explicit enablement and JWT. Real debug SQL not executed. |
| GET `/test/morning-briefing` | Fixed, tested | Always 404; no public global scheduler trigger. |
| GET `/health` | Verified (inspection) | Intentionally public; no user data. |
| GET `/docs`, `/redoc`, `/openapi.json`, `/docs/oauth2-redirect` | Verified (inspection) | Framework documentation remains public; no user-owned records. |

### All 24 registered tools

Every user-scoped tool's schema hides `user_id`; real LangGraph ToolNode and LiveKit wrapper tests demonstrate tampered UUID override. This does not imply every provider-backed tool was positively executed in this session.

| Tool | Result | Owner / object boundary |
|---|---|---|
| `get_world_state` | Verified (inspection) | Injected owner -> owner-keyed cache. |
| `send_nudge` | Fixed, tested | Injected owner, checked person, confirmed insert. |
| `get_goals` | Verified, tested in both adapters | Injected owner filters query; foreign model UUID ignored. |
| `manage_goal` | Fixed, tested | Create uses injected owner; touch/complete check referenced goal. Voice delete remains prohibited. |
| `web_search` | Verified (inspection); provider untested | No user-owned records; only registered through authenticated runtimes. |
| `get_exchange_rate` | Verified (inspection); provider untested | No user-owned records. |
| `calculate` | Fixed, tested | Bounded arithmetic only, no executable Python. |
| `create_timer` | Verified (inspection) | Stateless sentinel; no database writes. |
| `hybrid_search_notes_tool` | Fixed, tested | Explicit person checked before embeddings; result note and parent revalidated. |
| `add_person` | Fixed (inspection) | Owner-filtered duplicate lookup; injected owner insert; note failure explicitly partial. |
| `add_note_for_person` | Fixed, tested | Person resolved within owner's people; confirmed insert; no false note acknowledgement. |
| `update_person_tool` | Fixed (inspection) | Owner-scoped name resolution and update allowlist; confirmed write. |
| `find_nearby_places` | Verified (inspection); provider untested | Injected owner scopes location/usage. Quota caveat below. |
| `get_route_and_traffic` | Verified (inspection); provider untested | Same owner-scoped location/usage boundary. |
| `check_traffic_to_saved_location` | Verified (inspection); provider untested | Profile queried by injected UUID; forwards same UUID to route tool. |
| `search_place_by_name` | Verified (inspection); provider untested | Owner-scoped location/usage. |
| `set_named_location` | Fixed, tested for unconfirmed writes | Profile selected/updated by injected UUID; geocoder untested. |
| `create_reminder` | Fixed (inspection) | Linked person resolved under injected owner; failed/missing lookup aborts; confirmed insert. |
| `search_my_memory` | Verified (inspection); provider untested | Mem0 filter uses injected UUID, not model value. |
| `save_to_memory` | Fixed, tested in both adapters and production graph | Typed stored/no_change/failed result; synthetic provider; real LLM interpretation remains untested. |
| `read_memory_file_tool` | Verified, tested | Same slug under two users remains isolated. |
| `update_memory_file_tool` | Verified, tested | Owner/category/slug/version filters; missing old line leaves data unchanged. |
| `append_to_memory_file_tool` | Verified, tested | Owner/category/slug/version filters; foreign row unchanged. |
| `create_memory_file_tool` | Fixed, tested for unconfirmed writes | Server owner; no success without confirmed inserted row. |

### Other data paths

| Path | Result |
|---|---|
| Actual graph/checkpointer operations | Fixed, tested with real LangGraph MemorySaver, including legacy owner checks, manipulated/reassigned IDs, deletion/reuse and failure. PostgreSQL checkpointer/database isolation untested. |
| Voice turn persistence | Fixed at shared owned `persist_turn` boundary; identity validation tested. Live worker event delivery and crash durability untested. |
| Text/voice context, memory index and discovery | Verified (inspection): explicit owner filters. Optional retrieval failures retain existing logged/degraded behavior. Discovery helper is not part of current automatic retrieval. |
| Mem0 direct SQL debug list/delete | Verified (inspection): parameterized required user UUID, protected debug route. Not executed. Legacy `clifford` defaults remain only for manual-script compatibility; active request paths explicitly pass UUIDs. |
| Scheduler | Privileged internal process, not an authenticated API. Database-derived identities and per-owner queries inspected; bad event parents rejected; unconfirmed delivery never marks sent in tested due-event branch. Other jobs not live-tested. |
| RAG import/upsert, seed/restore scripts | Administrative/offline only; not request tools or endpoints. Not run or modified. |
| Disabled destructive memory lifecycle | Not run or enabled. Existing additive behavior preserved. |
| Direct Supabase REST/RPC, grants/RLS, parent-child constraints | **Vulnerable design boundary / live exposure untested:** repository owner-only child policies do not establish parent-owner equality. See required review below. |
| Backend-managed Mem0/checkpoint/usage tables | **Untested database boundary:** actual table grants/RLS and deployed RPC definitions are not established by repository tests. |

## Limits and intentional behavior changes

- Global request body: 256 KiB, measured while reading, 15-second receive timeout. Does not trust Content-Length. Oversize -> 413.
- Proxy: only gpt-4o-mini/gpt-4o; 1-100 messages, 1-16,000 characters each, 64,000 input characters total, 80,000 with server context; 1-4096 output tokens, n=1, temperature 0-2, 90-second total retrieval/provider/stream deadline.
- Agent: 2048 output tokens per model call, 60-second provider timeout, one retry, 16 graph steps and 120-second graph-stream deadline. Synchronous tool operations and executor work cannot be forcibly interrupted by an asyncio deadline.
- Calculator: 512 input characters, 100 AST nodes, depth 16, finite real magnitudes <= 1e100, exponent magnitude <= 100 with preflight growth checks, round precision <= 100. Functions: abs, round, sqrt, sin, cos, tan, log, log10, floor, ceil; constants pi/e/tau. Binary `%` is modulo; `% of` and trailing `%` are percentages.
- Rate limits remain 60/minute/IP (120 for voice), process-local; health/preflight bypass limits. No untrusted forwarding-header identity added.
- SSE now reports persistence/memory outcomes before DONE. Partial/failed persistence has an error event and no DONE. Streaming tokens and whitespace are unchanged. The frontend rejects premature EOF instead of treating it as success.
- Development routes require `APP_ENV=development` AND `ENABLE_DEBUG_ENDPOINTS=true`, plus JWT. Default is closed. No administrator system added.

## Tests and exact commands executed

Commands were run from the repository root unless preceded by `Set-Location frontend`.

```powershell
# Baseline: empty .venv was unsuitable (missing fastapi/dotenv).
& .\.venv\Scripts\python.exe -m unittest discover -s backend\tests -t . -v

# Existing populated environment; executed at baseline and after increments.
& .\venv\Scripts\python.exe -m unittest discover -s backend\tests -t . -v
& .\venv\Scripts\python.exe -m unittest backend.tests.test_phase1 -v
& .\venv\Scripts\python.exe -m unittest backend.tests.test_phase1 backend.tests.test_owned_records -v

Set-Location frontend
npm test
npx --no-install tsc --noEmit --incremental false
# Only after declaring the browser-test dependency:
npm install --ignore-scripts --no-audit --no-fund
npm run test:browser
# First browser attempt reported missing Chromium; installed only that browser:
npx --no-install playwright install chromium
npm run test:browser

$env:NEXT_TELEMETRY_DISABLED='1'
$env:NEXT_PUBLIC_SUPABASE_URL='https://phase1.supabase.invalid'
$env:NEXT_PUBLIC_SUPABASE_ANON_KEY='synthetic-public-test-key'
$env:NEXT_PUBLIC_JARVIS_URL='https://phase1-api.invalid'
npm run build
```

Also executed `git status --short`, `git diff --stat`, `git diff --numstat`, `git diff --check`, targeted diffs and baseline-vs-current `git diff --no-index`. A no-index exit code of 1 denotes expected differences, not test failure. Pylance runtime syntax check parsed 62 backend Python files without importing application configuration. An initial snippet call needed an explicit workspaceRoot and was successfully retried. Pylance workspace diagnostics report missing imports in its system interpreter and existing framework deprecations; runtime tests used the populated repository venv, not that system interpreter. No claim of a strict Python type-check pass is made.

| Increment / check | Result |
|---|---|
| Initial backend .venv run | Failed: three import errors; switched to existing populated venv, no Python install needed. |
| Baseline backend (23 tests) | Failed gate: one expected memory failure and three obsolete expected-failure tests now unexpectedly passing (calculator, debug, 429). |
| Memory increment (15 tests) | Reproduced two additional false-success failures: empty relationship-note and structured-memory inserts. Both fixed. |
| Memory + owned-record increment (21 tests) | Passed. |
| Expanded backend runs (42, then 46, then 50 tests) | Passed after each increment. |
| **Final backend (52 tests)** | **52 passed, no expected failures or skips.** |
| Frontend helper suite | **4 passed.** |
| First browser run | Tooling failure: Chromium absent. Installed declared browser runtime. |
| Second browser run | One passed; one test locator was ambiguous with Next's own route-announcer alert. Narrowed locator, no application regression. |
| **Final Chromium suite** | **3 passed:** mounted A/B switch, logout/fresh account, late prior-account history; owned restoration/token refresh; three-byte SSE fragmentation and visible memory failure. |
| Frontend TypeScript | **Passed** with noEmit and incremental disabled. |
| Frontend production build | **Passed**, synthetic public environment overrides; not a deployed artifact. |
| Python syntax | **62 files passed** at final implementation verification. |

Warnings remain: FastAPI/LangGraph/asyncio deprecations; Node's typeless-module warning; Starlette/AnyIO emits intermittent unclosed receive-stream ResourceWarnings on deliberately injected 500s. These do not fail the assertions but are not hidden or claimed resolved.

Backend tests replace environment variables, suppress dotenv loading, block external socket connections, disable scheduler/checkpointer startup and mock providers/database. Windows event-loop socketpair setup alone is allowed. Browser tests use only synthetic accounts and interception: non-local traffic is mocked or aborted. Playwright owns/stops the temporary frontend server; no backend or voice worker is launched. Node 24.17.0 and Python 3.14.6 were used; this is not Python 3.12 deployment certification. Node helper tests require a Node version supporting `--experimental-strip-types` (22.6+).

## Unresolved issues and required database review

1. **Do not declare multi-user production isolation complete.** No isolated Supabase project was supplied, and the existing local configuration points to production. Real A/B JWTs, PostgREST, RPCs, RLS, cascades, transaction races and AsyncPostgresSaver must be tested together in a dedicated test project. MemorySaver is an actual LangGraph checkpointer, not proof about PostgreSQL grants.
2. Repository child-table policies check `auth.uid() = user_id`, but the foreign keys reference only parent IDs. If direct authenticated writes are granted, inconsistent cross-owner links can still be inserted outside FastAPI. Application parent/cascade guards contain already inconsistent rows but are not atomic database constraints. A concurrent direct writer can defeat a preflight check.
3. **Required separately reviewed forward database safeguards:** verify/create composite parent unique keys and child foreign keys tying `(parent_id, user_id)` to the same owner's parent; add parent-aware write checks or prohibit direct client child writes; inspect/restrict access to backend-only checkpoint/Mem0/usage tables and administrative RPCs. Apply equivalents to any deployed conversation-summary table. Do not rewrite/delete inconsistent data automatically. Existing inconsistent rows require read-only inventory and explicit owner-approved repair. Preserve nullable reminder-person and nudge deletion semantics.
4. Repository migrations do not reproduce all deployed assumptions (including reminder event types/nullability, additional profile fields, Mem0/usage/checkpoint tables). **No migration was created or executed in this phase.** The application fixes need no new table, but the database isolation release gate requires the safeguards above if absent.
5. Process-local rate limiting is not a cross-worker/user spend quota. Existing TomTom quota checking remains non-atomic and fail-open on database errors; its RPC implementation is absent from the checked-in migrations. This was inspected and is disclosed, not presented as fixed by the HTTP 429 change.
6. Request-scoped extraction and voice background persistence are not durable jobs or exactly-once writes. Cancellation/crashes can interrupt them. A failed later step can follow an earlier successful write; errors are now explicit, not rolled back atomically. Scheduler concurrency/duplicate delivery is unchanged.
7. Mem0 results confirm reported operations only. Its internal parser/partial-extraction behavior can return an empty/subset result without surfacing every internal failure; the wrapper never translates that into acknowledgement of an entire requested fact. Real provider/LLM response quality and installed-version behavior need integration tests. The tests prove result propagation into the production graph using a fake model, not that a probabilistic live model can never hallucinate an acknowledgement.
8. Live audio/voice-token revocation, shared text/voice history, long-session history compaction, dependency upgrades and Vercel deployment remain outside Phase 1. Existing dependencies and their security advisories were not audited by these tests.

## Review summary and Git diff

The delegated read-only security reviewer returned no exploitable findings. This limited result is **not** a production security clearance; the explicit database and quota gaps above remain review gates.

| # | Severity | File | Lines | Vulnerability | Confidence |
|---|----------|------|-------|---------------|------------|
| - | - | - | - | No findings returned by the delegated reviewer; see the independently documented unresolved database boundary above. | Not a certification |

The working-tree diff includes the user's prior streaming/voice/documentation changes as well as Phase 1. Its total must not be attributed entirely to this continuation. Baseline: 27 tracked files, +723/-418, plus incoming untracked helpers/tests. Final tracked diff: **38 files, +942/-505**, plus **14 untracked source/test/report files** (including the pre-existing untracked helpers). `git diff --check` passed. No migration or deployment files changed during this continuation; the incoming deployment runbook modification was preserved. No browser-test server remains listening.

**Stop point:** review this diff and the isolated results, then provision a dedicated Supabase test environment and review database safeguards. No shared-history, voice-feature, schema-migration or Vercel work has begun.
