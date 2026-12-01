# JARVIS

A personal AI assistant that answers from **grounded memory** and says "not recorded" instead of guessing. Text chat, dictation, read-aloud and live voice, all on one agent.

Built end to end: a LangGraph agent on FastAPI, a Next.js app, a LiveKit voice worker, and an evaluation harness used to measure every change.

**Live app:** https://jarvis-eta-self.vercel.app (login required; it holds one person's private data, so it is not open to visitors.)

## Results, measured

| | Before | After |
|---|---|---|
| Visible memory questions answered correctly (frozen 40-question eval) | 84.7% | **100%** |
| "I don't know" questions answered without inventing (10 of 10) | not measured | **100%** |
| Median text answer latency | 6.4 s | **2.4 s** |
| Time to prepare context before the model starts (page open) | 2.1 s | **0.28 s** |
| Input tokens per question | 13.7k | **8.9k** (11.7k with all 24 tools, as in production) |

How: the eval was frozen with written pass criteria before any change was run, and every miss was reported against those criteria instead of relaxing them. The biggest wins came from data and routing (a retrieval step that checks every memory source and labels each fact by who it is about), not from a bigger model. The latency work came from measuring a per-step breakdown: the API function ran in a different region from the database, a fixed sleep, an N+1 ownership check and blocking calls on the event loop.

## What it does

- **Text chat** with streamed answers, tools (places, routes, weather, web search, reminders, goals) and long-term memory.
- **Grounded memory:** facts are retrieved before the model answers, tagged by person, and anything about someone else is fenced off. If memory has nothing, it says so.
- **Dictation** (tap, speak, tap): audio goes to speech-to-text with names derived from the user's own data as keyterms. Nothing is recorded unless you tap, and audio is never stored.
- **Read aloud** on any reply, only when tapped.
- **Live voice** over LiveKit, with push-to-talk and an idle disconnect.

## Architecture

```
Next.js app (Vercel)  ──►  FastAPI API (Vercel, London)  ──►  Supabase Postgres + pgvector (RLS on)
        │                        │  LangGraph agent + shared tools
        │                        │  memory: Mem0 + people/notes store, labelled retrieval
        │                        └─ internal cron routes (pg_cron + pg_net)
        └─ LiveKit Cloud voice worker (Python)  ──► same context builder, STT, TTS
```

- **Frontend:** Next.js 14, TypeScript, Tailwind, PWA.
- **Backend:** FastAPI, LangGraph, OpenAI models (names live in one config file), Mem0 on pgvector.
- **Voice:** LiveKit Agents, Deepgram speech-to-text and text-to-speech.
- **Data:** Supabase Postgres with row-level security on every table.

## How it is tested

- 200+ offline backend tests (no network, database or secrets), including a snapshot test that pins the exact text prompt.
- Frontend type check, unit tests, and Chromium browser tests that use a fake microphone against a mocked API.
- A frozen memory evaluation (kept outside the repository because it holds personal facts) with a cost cap per run. See `docs/EVAL_CRITERIA.md` and `docs/EVAL_FREEZE.md` for the method and every run's honest result.
- GitHub Actions runs the backend and frontend tests on every push (`.github/workflows/ci.yml`).

## Security and privacy design

- Every request is authenticated with a Supabase JWT; the user id comes from the verified token, never from the request body.
- Row-level security on all tables; the service key is backend-only.
- Internal job routes accept only a separate secret; the evaluation endpoint is read-only and disabled unless configured.
- Rate limits, bounded request bodies, per-route size limits, and kill switches for dictation and read-aloud.
- Speech providers are called with the model-improvement opt-out set on every request; audio and transcripts are not logged.

## Repository layout

```
backend/        FastAPI app, LangGraph agent, memory, tools, voice worker, tests
frontend/       Next.js app, components, unit and browser tests
eval/           evaluation runner, scorer and comparison tool
deploy/         Vercel and LiveKit deployment notes and scripts
docs/           plans, evaluation method and results, milestones
app.py          Vercel entrypoint for the API
```

## Run it locally

```bash
python -m venv venv && source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r backend/requirements.txt
cp .env.example .env                                       # fill in your own keys
uvicorn backend.main:app --reload

cd frontend && npm install && npm run dev
python -m unittest discover -s backend/tests -t .          # backend tests
cd frontend && npm test && npx tsc --noEmit                # frontend tests
```

## Status

A working personal project under active development. Deployment notes: `deploy/vercel/RUNBOOK.md`. Product requirements: `JARVIS_v3_PRD.md`.
