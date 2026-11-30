# JARVIS on Vercel + LiveKit Cloud: runbook (you run these)

Status: DRAFT. Nothing here has been deployed. Do not push the WIP branch.
PowerShell, from the repo root `C:\Users\Clifford.nwanna\Dev\Jarvis` unless stated.
Plan: **production is the test environment** (no live users; stable URLs keep CORS and Auth redirects simple).
Layout: **two Vercel projects** (backend API from the repo root; frontend from `frontend/`) + a **LiveKit Cloud agent** (voice).
Why two projects: Vercel's single-project "services" mode has unverified details for our layout (dotted entrypoint, where
`requirements.txt` is found) and does not strip the `/api` prefix our routes lack.

## Rollback target (recorded before any change)
Current production frontend, from your Vercel dashboard: deployment `jarvis-q5bocc5ob-cliffords-projects-0027534f.vercel.app`,
commit `fb137b3` ("docs: update README to match current implementation"), created Nov 10, domain `jarvis-eta-self.vercel.app`.
It points at the retired VPS, so it is already non-functional. To restore it after a bad frontend deploy: Vercel -> that project ->
Deployments -> that deployment -> ... -> **Promote to Production** (or Instant Rollback).

## 0. One-time prerequisites (about 5 min)
1. Supabase dashboard -> Database -> Extensions: enable **pg_cron** and **pg_net** (`supabase_vault` is already installed).
2. `npx vercel login`.
3. LiveKit CLI `lk` (the one unavoidable install). Install docs: https://docs.livekit.io/home/cli/ . Then `lk cloud auth`.
4. Supabase -> Database -> Settings: note the **pooler client/connection limits** (I could not read them). The API uses :6543
   (2 connections per instance); Mem0 (pool 2) and the voice worker use :5432.

## 1. Backend API project (production)
```powershell
npx vercel link
#   -> create a NEW project, name: jarvis-api, root directory: ./
```
**Turn off Deployment Protection for this project** (otherwise Vercel answers 401 before your code runs; the API has its own login check):
Vercel dashboard -> project `jarvis-api` -> **Settings** -> **Deployment Protection** -> set **Vercel Authentication** to **Disabled** -> Save.
(Also leave "Protection Bypass"/"Password Protection" off for this project.)
```powershell
.\deploy\vercel\push-env.ps1 -Target production -FrontendOrigin https://jarvis-eta-self.vercel.app
npx vercel deploy --prod
```
Note the URL it prints (production alias, e.g. `https://jarvis-api.vercel.app`). Check:
```powershell
Invoke-RestMethod https://<backend-url>/health
```
- HTML login page or 401 on `/health` = Deployment Protection still on.
- Build/import errors: `npx vercel logs <deployment-url>`; paste me the last ~30 lines (no keys).
- Region: project Settings -> Functions -> **Function Region** -> London (lhr1) if Hobby offers it.
- The script asks for no secrets on screen; if the CLI asks for a Git branch, press Enter.

## 2. Frontend project (production)
```powershell
cd frontend
npx vercel link            # choose the EXISTING project behind jarvis-eta-self.vercel.app
npx vercel env add NEXT_PUBLIC_JARVIS_URL production        # value: https://<backend-url>  (no trailing slash, no /api)
npx vercel env add NEXT_PUBLIC_SUPABASE_URL production
npx vercel env add NEXT_PUBLIC_SUPABASE_ANON_KEY production
npx vercel deploy --prod
cd ..
```
Supabase -> Authentication -> URL Configuration: make sure `https://jarvis-eta-self.vercel.app` is in Redirect URLs.

## GATE 2 - text tests (about 10 min, at https://jarvis-eta-self.vercel.app)
- Sign in; send a message; it must stream.
- Refresh; history must persist.
- Ask "who is my sister?"; it must answer from memory.
- Ask for something that uses a tool (exchange rate or traffic).
Pass = all four. On failure: Vercel -> `jarvis-api` -> Logs; paste me the error lines (no keys).

## 3. Voice worker on LiveKit Cloud (Europe)
```powershell
.\deploy\livekit\make-worker-secrets.ps1               # writes %TEMP%\jarvis-worker.secrets (names printed only)
lk project list; lk project set-default "<your jarvis project name>"   # the project whose URL is jarvis-atee52sm.livekit.cloud
lk agent create --region eu-central --secrets-file $env:TEMP\jarvis-worker.secrets --yes backend
Remove-Item $env:TEMP\jarvis-worker.secrets
lk agent status
lk agent logs                                           # expect the worker to register; paste me errors
```
- `eu-central` is the only Europe region code I verified; the region cannot be changed later.
- Free Build plan: 1,000 min/month hard cap, 5 concurrent sessions, and the agent may scale to zero after sessions end; LiveKit's docs
  say the next session then waits 10-20 s (unmeasured here; Gate 4 measures it). Rollback on Build = revert code and `lk agent deploy`.
- Backend `LIVEKIT_*` env and `lk project set-default` must be the SAME LiveKit project.

## GATE 3 - voice tests (about 10 min)
- Connect and speak; transcript appears without refresh; no greeting before you speak.
- Interrupt it mid-sentence.
- Ask the memory question and a tool question by voice.
- Note how long the first session after idle takes to answer.

## 4. Cron (only after the backend production URL exists and you tell me "go")
Open `deploy\vercel\pg_cron_jobs.sql`; copy the secret with `Get-Content $HOME\.jarvis\cron_secret | Set-Clipboard`; paste it and the
backend URL where marked; run it in the Supabase SQL editor. After the next 5-minute mark run its VERIFY queries (expect 200s).
`push-env.ps1` already sets `DISABLE_INPROCESS_SCHEDULER=1`, so the jobs run only from cron.

## GATE 4 - cold start
Idle 30+ minutes, then time the first text reply (send -> first token) and the first voice session (tap -> first reply). Record both; do not tune yet.

## If something breaks
- API: Vercel -> `jarvis-api` -> Deployments -> promote an older one. Logs: `npx vercel logs <url>`.
- Frontend: promote the recorded deployment above.
- Voice: `lk agent logs`, `lk agent status`, `lk agent versions`.
- Database: RLS rollback block at the bottom of `backend/db/migrations/006_rls_hardening.sql`.
- Scheduler: unschedule statements at the bottom of `pg_cron_jobs.sql`.

## Lessons from the first real deploy (2026-11-30)
- `vercel.json` needs `"framework": "fastapi"`: a new CLI-created project defaults to "Other" and silently deploys nothing (404 everywhere).
  Do not add a `functions` block (its patterns are matched against an `api/` folder and fail the build).
- Vercel's filesystem is read-only: Mem0 creates `~/.mem0` at import time and crashes. `app.py` sets `MEM0_DIR=/tmp/.mem0` and
  `MEM0_TELEMETRY=False` before importing anything.
- Windows PowerShell 5.1 pipes add a hidden byte-order mark to the value (`"ï»¿1"`): never pipe values into `vercel env add`; use `--value`.
- Runtime logs: `npx vercel logs -n 5 -x --no-color --environment production` (project-level; per-deployment `-d` returned nothing; entries lag ~1 min).
- The frontend project has Root Directory `frontend`, so it cannot be deployed from `frontend/` itself, and the repo-root `.vercelignore` drops
  `frontend/`. It was deployed from a clean temp copy `X\frontend\...` with `VERCEL_ORG_ID`/`VERCEL_PROJECT_ID` set to the `jarvis` project.
- `jarvis-eta-self.vercel.app` does not resolve from the dev machine (local DNS); use the phone/another network to test, or the deployment URL.

## Known unverified items (these are what the gates test)
- Vercel accepting root `app.py` + `requirements.txt` + `excludeFiles` as written; bundle size; Python version (add `.python-version` = `3.12` if needed).
- `/agent` SSE streaming through Vercel; API cold-start time.
- Hobby limits: Function Region choice, `maxDuration` (default 300 s).
- `lk agent create` flags on your CLI version (`lk agent create --help`), the Docker build, the 10-minute build limit.
- Supabase `pg_net` behavior and cron timing on the Free plan.
