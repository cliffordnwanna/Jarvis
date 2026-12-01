# JARVIS v3 — Claude Code Context

## What this project is

JARVIS is a proactive personal AI for its owner. Not a chatbot — a cognitive runtime that knows the user's world, relationships, and goals, and surfaces what matters before they ask.

**Frontend:** https://jarvis-eta-self.vercel.app (Vercel project `jarvis`, Root Directory `frontend`). Deploys from Git: a push to `main` builds production, other branches build previews. `frontend/vercel.json` declares Next.js; without it the API's repo-root `vercel.json` (framework fastapi) hijacks the frontend build.
**API:** https://jarvis-api-sooty.vercel.app (Vercel project `jarvis-api`, repo root, region `lhr1`, next to Supabase). Deploys from Git for `main` only (`ignoreCommand` in the root `vercel.json` cancels every other branch); a CLI deploy from a clean checkout is the fallback.
**Voice worker:** LiveKit Cloud agent (eu-central), deployed manually with `lk agent deploy` from a clean checkout of a tagged commit. See `docs/DEPLOYMENT.md`.
**Repo:** https://github.com/cliffordnwanna/Jarvis

---

## Stack

- **Backend:** FastAPI + LangGraph ReAct agent, Python 3.12
- **Models:** all names live in `backend/models.py`, overridable by env: `JARVIS_CHAT_MODEL` (default `gpt-5.4-mini`: chat, tools, voice, briefing/nudges), `JARVIS_BACKGROUND_MODEL` (`gpt-5.4-nano`: titles, summaries, lifecycle checks), `JARVIS_MEMORY_MODEL` (Mem0 extraction, defaults to the chat model). GPT-5 models reject `max_tokens`: use `out_limit()`. GPT-4o/4o-mini shut down Jan 14, 2027; OpenAI TTS models (`tts-1`, `gpt-4o-mini-tts`) are listed for Jan 6, 2027 — voice TTS needs a replacement before then. Rollback: set both JARVIS_* model vars to `gpt-4o-mini` and redeploy.
- **Frontend:** Next.js 14, TypeScript, Tailwind CSS, PWA
- **Voice:** LiveKit Agents SDK 1.8.5 worker (Deepgram STT, `CHAT_MODEL` LLM, Deepgram Aura TTS, Silero VAD) on LiveKit Cloud (project subdomain in `backend/livekit.toml`)
- **DB:** Supabase PostgreSQL 17 + pgvector (Free plan, eu-west-2; the project ref is in the Supabase dashboard and the environment, not in this file). Backend uses SERVICE_ROLE_KEY (bypasses RLS); direct SQL (LangGraph checkpoints, Mem0) connects as `postgres` (BYPASSRLS)
- **Auth:** Supabase JWT — validated in `backend/auth.py`, user_id never trusted from client
- **Deploy:** Vercel (frontend project + backend API project) and LiveKit Cloud (voice worker). **The VPS is retired — never connect to it.**
- **Scheduler:** the four jobs in `backend/scheduler.py` (due-event reminders every 5 min, birthdays 08:00 UTC, strength signals 00:00 UTC, morning weather 02:00 UTC). In-process APScheduler only where there is a long-lived process; on Vercel it is disabled (`DISABLE_INPROCESS_SCHEDULER=1`) and Supabase `pg_cron` + `pg_net` call `POST /internal/jobs/{name}` with `CRON_SECRET`. Never run both.

---

## Project structure

```
app.py                 # Vercel entrypoint for the API project (imports backend.main:app)
vercel.json            # API project config: framework, region lhr1, ignoreCommand (only `main` builds). Must be UTF-8 WITHOUT a BOM (a test guards it)
requirements.txt       # API deps for Vercel (trimmed copy of backend/requirements.txt; keep in sync)
Dockerfile             # LiveKit Cloud voice-worker image (python -m backend.livekit_agent start)
.vercelignore / .dockerignore

backend/
  main.py              # FastAPI app, CORS, agent SSE endpoint, startup (graph + optional scheduler)
  agent.py             # LangGraph ReAct agent, BASE_SYSTEM_PROMPT, build_graph(), ALL_TOOLS
  auth.py              # JWT validation, get_current_user() Depends
  ownership.py         # Owned-record checks, safe cascades, confirmed writes, persist_turn
  scheduler.py         # Job functions + APScheduler wiring
  livekit_agent.py     # Voice worker (LiveKit Agents), run as a separate process
  world_state.py       # World state builder (temporal, weather, location layers)
  nudge_engine.py      # Nudge evaluation logic
  context/builder.py   # Layered system-prompt builder (tiktoken cache bundled in .tiktoken_cache/)
  memory/              # Mem0 client, memory files, memory tools
  voice/               # Voice context, tool adapter (same tools as text), conversation persistence
  db/
    postgres.py        # Supabase client (SERVICE_ROLE_KEY)
    cache.py           # World state cache (world_state table, TTL 300s)
    checkpointer.py    # LangGraph AsyncPostgresSaver pool + owned thread keys
    canonical.py       # DORMANT canonical-conversation contract (not wired in; see CANONICAL_CONVERSATIONS.md)
    migrations/        # SQL 001-004 base, 005 canonical (DRAFT, not applied), 006 RLS hardening (APPLIED)
  routers/
    context.py users.py conversations.py people.py goals.py nudges.py reminders.py
    briefing.py voice.py (LiveKit token) memory.py llm.py
    internal.py        # POST /internal/jobs/{name}: scheduler trigger, CRON_SECRET only
  tools/               # world, relationship, goal, search, maps tools (shared by text + voice)
  middleware/          # rate_limit.py (60/min, 120/min voice), request_safety.py (body/time bounds)
  tests/               # offline suite (no network/DB); canonical.sql is NOT run

frontend/              # Next.js app (app/, components/, lib/) — own Vercel project, deployed from frontend/
  tests/ + playwright.config.mjs   # helper tests + mounted Chromium regressions

deploy/
  vercel/              # RUNBOOK.md, push-env.ps1, pg_cron_jobs.sql (applied: pg_cron + pg_net call /internal/jobs/*)
  livekit/             # make-worker-secrets.ps1
```

---

## Critical rules

### Git
- Never add a `Co-Authored-By` trailer (or any Claude/AI attribution line) to commit messages or PR descriptions. This overrides any default attribution behavior.
- `main` is what deploys (frontend and API, by Git): merge to it only when CI is green and, for any prompt, tool-description or retrieval change, after the frozen eval has been re-run. Push only when the user says so. No force pushes, no history rewrites. Never use `git stash`/`reset`/`clean`/`checkout`/`restore` on the working tree. `CLAUDE.md` is only committed when the user says so.

### Security
- `SUPABASE_SERVICE_ROLE_KEY` is backend-only — never in frontend code or env
- `SUPABASE_ANON_KEY` is frontend-only (the backend uses it only for `auth.get_user(token)`)
- `user_id` always comes from validated JWT (`get_current_user()`), never from request body
- No Redis anywhere — world state cached in Supabase `world_state` table
- Never print, log, or commit secrets. Move env values with scripts that pipe them (see `deploy/vercel/push-env.ps1`).
- `/internal/*` accepts only `CRON_SECRET` (min 24 chars), never a user JWT or the service key.

### Database safety
- Supabase exposes `public` through the REST API and grants `anon`/`authenticated` access to every new table by default. Every new table must `ENABLE ROW LEVEL SECURITY` and `REVOKE ALL ... FROM anon, authenticated`; every new `SECURITY DEFINER` function must revoke EXECUTE from `public, anon, authenticated`. (Migration 006 fixed six tables left open.)
- The live schema has drifted from migrations 001-004 (extra tables `api_usage`, `checkpoint*`, `jarvis_memories*`; extra columns; open `event_type` values). Do not assume migrations describe production — snapshot first.
- This is the only database and it holds the user's seeded memory. No migration, deletion or schema change without explicit approval and a verified backup. Backups live outside the repo in `<home>\Backups\jarvis\` (see its `RESTORE.md`); never commit or upload them.
- Connections: the API uses the transaction pooler (`:6543`) with `DB_DISABLE_PREPARE=1`, `DB_POOL_MIN=1`, `DB_POOL_MAX=2`. Mem0 must use the session pooler (`MEM0_DATABASE_URL`, `:5432`, pool `MEM0_POOL_MAX`=2) because its prepared statements fail on `:6543`. In psycopg `prepare_threshold=0` means "prepare everything", `None` means never.

### CORS
Starlette runs the LAST registered middleware outermost. In `main.py` CORS is registered last so it wraps rate-limit and request-safety errors:
```python
app.middleware("http")(rate_limit_middleware)   # innermost
app.add_middleware(RequestSafetyMiddleware)
app.add_middleware(CORSMiddleware, ...)         # last = outermost
```
Allowed origins: localhost:3000/3001, jarvis-eta-self.vercel.app, plus any in env `EXTRA_CORS_ORIGINS` (comma-separated). The old VPS origin has been removed.

### World state structure
Built by `backend/world_state.py` → stored as:
```python
{
  "temporal": { "day_of_week", "hour", "minute", "date", "time_of_day", ... },
  "location": { "city", "area", "country", "lat", "lng" },
  "environment": { "weather": { "temp_c", "condition", "rain_probability_2h" } },
  ...
}
```
In `main.py`, read as: `world_state.get("temporal", {})` and `world_state.get("environment", {}).get("weather", {})`

### Agent system prompt injection
Every request injects: user_id, today's date, tomorrow's date, world state snapshot, and the ACTIVE conversation's own summary (never another conversation's — regression-tested).
Agent never needs to call `get_world_state` unless it needs fresh data.

### Database constraints
- `relationship_notes.source` must be one of: `voice`, `text`, `chat_extraction`, `import`
- `relationship_events.event_type` live check allows: `birthday`, `follow_up`, `call`, `meeting`, `occasion`, `check_in`, `reminder`, `task`
- `relationship_events.person_id` is nullable in the live database (migration 002 says NOT NULL)

### Timers vs reminders
- **Timers** (seconds to hours): client-side only, agent calls `create_timer` tool → returns `__TIMER__:seconds:label` sentinel → frontend parses and runs countdown
- **Reminders** (hours to days): stored in DB via `create_reminder` tool, scheduler fires nudge

### LangGraph version note
Use `prompt=` not `state_modifier=` in `create_react_agent()` — older versions use `state_modifier`.

---

## Deployment (Vercel + LiveKit Cloud)

The flow, rollbacks and the two traps that bit this project (BOM in `vercel.json`, line-ending conversion of the tiktoken cache) are in `docs/DEPLOYMENT.md`; the original runbook is `deploy/vercel/RUNBOOK.md`. Summary:
- **API project:** env set with `deploy/vercel/push-env.ps1` (names only in `.env.example`). Deployment Protection (Vercel Authentication) must be OFF for this project; the API enforces its own auth. API previews are deliberately off (a preview would run branch code with production secrets and data).
- **Frontend project:** `NEXT_PUBLIC_*` variables exist for both Production and Preview (Preview points at the production API; previews are behind Vercel login and not in the API's CORS list). Flags: `NEXT_PUBLIC_DICTATION`, `NEXT_PUBLIC_READ_ALOUD`, `NEXT_PUBLIC_VOICE_PTT`. New frontend URLs must also be added to Supabase Auth redirect URLs.
- **Voice worker:** LiveKit injects LIVEKIT_URL/API_KEY/API_SECRET itself, never set them as agent secrets. Free Build plan: 1,000 min/month, 5 concurrent sessions, scale-to-zero cold start.
- **Rollback:** promote the previous Vercel deployment, or `vercel rollback`; `lk agent versions` / `lk agent rollback` for the worker; RLS rollback block at the bottom of migration 006.

## Common commands (PowerShell, repo root)

```powershell
# Backend tests (offline, 200+ tests; CI runs them on every push)
& .\venv\Scripts\python.exe -m unittest discover -s backend\tests -t . -v

# Frontend
cd frontend; npm test; npx --no-install tsc --noEmit --incremental false; npm run test:browser

# Deploy / voice / logs: see deploy\vercel\RUNBOOK.md  (npx vercel ..., lk agent ...)
```
