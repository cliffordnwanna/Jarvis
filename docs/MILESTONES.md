# JARVIS milestones M1-M9 (definitions, status, gates)

Reconstructed 2026-11-30 from the approved revised order (canonical history first, vision last) and the owner's later decisions:
slim the distributed machinery (no projection cursors, fencing, leases or reconciliation), fix voice quality and memory routing first,
camera last. Nothing here is a commitment to build in this order: the owner decides after the memory eval.
Every milestone ships behind a flag (off by default), with a baseline-relative diff, tests, exact results and unresolved risks.
Status column updated 2026-12-13. The proactive direction (reach the owner, talk, act with approval) is planned in `docs/PROACTIVE_PLAN.md`.

| # | Milestone | Scope | Status (2026-12-13) | Gate to call it done |
|---|---|---|---|---|
| M1 | Canonical conversation contract | One authoritative committed history in PostgreSQL: message identity and sequence, turn and source-event identity, tool-call/result links, modality, idempotent commits, server-issued IDs for new conversations (legacy IDs keep working), legal operation states | Unchanged: draft only (`backend/db/canonical.py`, migration 005). **Not applied.** `tests/canonical.sql` has never run | Backup verified; `canonical.sql` read for destructive statements; 005 applied; two-user ownership/RLS/idempotency/concurrent-commit tests pass; pre-existing rows verified by ID |
| M2 | Shared text and voice history | Text and voice commit the same turns through one `commit_turn()` with an idempotency key; voice hydrates from SQL; one serialized writer per voice session | Partly: voice writes through a serialized queue into the same `messages` rows and conversation as text; text sees recent voice turns in its prompt. No `commit_turn()` / idempotency key | Cross-modal continuation tests (text then voice, voice then text); replay/ordering tests; interrupted utterances recorded as interrupted |
| M3 | Shared context and memory | One context builder for both modalities; scoped summaries; routing fix; voice gets profile, name, location, world context; lean tool set | Mostly done: shared context and per-turn retrieval in voice; routing fix scored (frozen eval 25/25, 10/10 since Run 5); per-turn tool selection in chat and voice (`JARVIS_TOOL_REGISTRY=1`, prompt about 43% smaller); voice has every chat tool except three write tools, with honesty rules. Open: idempotent extraction keyed by turn; push-to-talk; silence-wait / turn-detector A/B | Eval criteria in `docs/EVAL_CRITERIA.md` met; voice answers name and location questions; token cost per turn falls |
| M4 | Tool-operation states (slimmed) | Stable operation ID per side-effecting call; legal transitions accepted, running, completed, failed, unknown; an unknown outcome is never auto-replayed. **No** leases, fencing or reconciliation service | Not started (schema in 005 only). Now the base of Stage 5 of `PROACTIVE_PLAN.md` (actions with approval) | Transition tests; destructive-operation restrictions and tool identity injection preserved |
| M5 | Webcam publishing and track management | Explicit camera activation, visible status, token grants limited to mic and camera, worker accepts only the validated user's camera track, reconnect and cleanup | Not started; deferred behind the proactive work | Track-validation tests with fake participants; SDK signatures inspected before coding |
| M6 | Bounded frame buffer | In-memory only, about 1 fps sampling, 1-3 frames, maximum age, cleared on camera-off/unsubscribe/session end, never logged or persisted | Not started | Bounds, staleness and cleanup tests |
| M7 | On-demand vision | `inspect_current_view` returns ok / no_camera / stale / denied / error; vision model sees one frame and the question, no tools; its output is untrusted text; findings stored as a read-only tool result; existing TTS speaks it | Not started | Fake-model tests including no-camera and stale; real image inference gate |
| M8 | Frontend camera and transcript | Camera toggle (off by default), worker acknowledgement so the badge means "JARVIS is receiving", transcript shows "JARVIS looked at your camera" without the image | Assistant transcript lines published (deployed); camera not started | Playwright with a fake media stream |
| M9 | Integration and regression | Phase 1 suite plus everything above; deploy behind flags | Continuous: 545 offline backend tests, 62 frontend unit tests. CI is manual-only for now (see `.github/workflows/ci.yml`); the suites run locally before every push | The release gates below |

## Release gates (separate from the milestones; none are met by offline tests)
PostgreSQL checkpoint integration; two-user Supabase isolation and RLS with real accounts; composite ownership constraints; real LiveKit
audio and video sessions; real image inference with the configured provider; cross-process recovery and reconnect.

## Shipped outside M1-M9 since 2026-11-30
Hosting moved to Vercel (API lhr1, frontend) and LiveKit Cloud (voice worker); the VPS is retired. Models: GPT-5.4 mini/nano. Deep research with
server-side routing. Dictation and read-aloud (Deepgram). Google connections (Gmail read-only, Calendar, Drive read-only; migration 008) and the
LivePortfolio read path (migration 007; first successful sync 2026-12-13, version 130). Voice: per-turn numbers-only record (`voice_events`,
migration 009), 20 s tool cap with a spoken filler, LiveKit session recording off, OpenAI speech-to-text backup for Deepgram.

**Voice Google access fixed (2026-12-14).** Cause: the voice worker held a different Google OAuth client from the API; a refresh token only
works with the client that issued it, so every voice Google call was refused, and the old code treated each refusal as "revoked" and deleted
the stored Gmail token (2026-12-09 and 2026-12-13). Fix: a refusal now clears a token only on Google's `invalid_grant` (1964de0, worker
`voice-wip92` = version oWusnQEVQqKy); the API's client pair applied to the worker with `sync-google-secrets.ps1 -FromEnvFile` (23:58 UTC
2026-12-13); Gmail reconnected. Check: "What's my latest email?" by voice called gmail_search and gmail_read and answered with the newest
message; the worker log for that session has no `refresh refused` line, no `[connections]` line and no ERROR line.

## Programme approved 2026-12-14 (batches 0-7)
One commit per batch, tests first, every feature behind a flag that is off by default. **Hard gate:** nothing from Batches 1-6 merges
to `main` until the frozen eval (owed since wip95), the router eval and the tool-task eval all pass (run from a phone hotspot: this
network blocks `*.vercel.app`). Branch `agent-v2`. No migration, secret or worker deploy without asking.

| Batch | Scope | Flag | Status |
|---|---|---|---|
| 0 | UI pass A-E merged to `main` (fast-forward `da3ba1a`) | `JARVIS_GENUI` / `NEXT_PUBLIC_GENUI` (cards, off) | Done 2026-12-14: CI green, frontend and API production deployments Ready |
| 1 | Consistency: agent output cap through `out_limit()`; TOOLS.md generated from the registry | none (no behaviour change) | Built on `agent-v2`, not merged |
| 2 | Google Drive v2: folder/recent/content search/read incl. Slides; create Doc/Sheet in a "JARVIS" folder (`drive.file`) | `DRIVE_V2` | Built on `agent-v2`, not merged. Live check needs: DRIVE_V2 on, one Drive reconnect, the Sheets API enabled for appending |
| 3 | Notes in Notion through its hosted MCP server, connected like LivePortfolio (revised 2026-12-14; no integration token) | `NOTION_MCP` (+ `NOTION_RAW_TOOLS` escape hatch, off) | Built on `agent-v2`, not merged. Spike: 65 tools, no `notion-ai-search` on this plan, 6 allowlisted tools about 12.0k tokens; the 5 wrapper tools measure 620 tokens. Live check needs NOTION_MCP on and Notion connected in Settings |
| 4 | Briefing v2 at the owner's local time, gathered before writing, missed-briefing alarm | `BRIEFING_V2` | Not started |
| 5 | Calendar, Goals and People pages | none (frontend) | Not started |
| 6 | Voice writes with spoken read-back and an explicit yes | worker deploy needs OK | Not started |
| 7 | Email and event alerts (after Briefing v2 has run live for 3 days) | - | Not started |

Batch 1 finding (2026-12-14): `build_graph()` passed `max_tokens=2048` to `ChatOpenAI`, but nothing was broken. langchain-openai 1.6.7
renames it before sending (`ChatOpenAI._default_params` and `_get_request_payload`, `langchain_openai/chat_models/base.py` lines
3812-3832), so OpenAI received `max_completion_tokens=2048`. Mem0 2.2.1 does the same for `gpt-5*` (`mem0/llms/base.py`
`_uses_max_completion_tokens`, lines 77-94 and 162-165). The agent now calls `out_limit()` itself, and `test_model_output_limits`
checks the payload actually built for each model. It also scans `backend/` for any `max_tokens` passed to a model client.

## Decided since 2026-11-30
- CI: runs on every push and pull request to main again since 2026-12-14 (public repo: standard runners are free); the full suites still run locally before each push.
- No `source='worker'` migration for `voice_events` for now.
- Gemini Live (speech-to-speech): not now; it would bypass the claim checks and tool selection. Gemini as a model backup stays off until it passes the eval.
- Skipping Vercel builds by changed folder: tried with `git diff` in `ignoreCommand`, broke every deploy (`.vercelignore` drops `.git`), reverted. Needs another mechanism.
- Direction: proactive JARVIS (Telegram channel, quiet hours 22:00-06:30 Lagos, cap 8 proactive messages a day, Langfuse Cloud EU with message text masked). See `PROACTIVE_PLAN.md`.

## Open problems
- Idle-wake: the worker sometimes does not take a dispatch after a long idle; cause unproven.
- Approved, not done: silence-wait / turn-detector A/B; research on a Gemini Flash model backup (cost, retention) and a TTS backup (no OpenAI TTS after 2027-01-06).
- Deferred: spoken confirmation for writes; camera (M5-M8); the worker holding the master encryption key.

## Cross-cutting items already decided (2026-11-30)
- Voice latency: Deepgram TTS (sample chosen by ear), English-only STT (deployed), push-to-talk and preemptive generation after the eval.
- Observability: now planned as Langfuse Cloud (EU) instead of an `agent_traces` table (Stage 4 of `PROACTIVE_PLAN.md`).
- Memory v2 (entities + facts + curator) comes after the eval, never before.
