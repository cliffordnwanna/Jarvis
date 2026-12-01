# Deployment

| Part | Where | How it deploys | Rollback |
|---|---|---|---|
| Frontend (`jarvis`) | Vercel | Git: a push to `main` builds production; other branches build previews (behind Vercel login, no CORS to the API) | Promote the previous deployment in Vercel |
| API (`jarvis-api`) | Vercel, region `lhr1` | Git: **only `main` builds** (`ignoreCommand` in the root `vercel.json` skips every other branch). CLI deploy from a clean checkout stays available as a fallback | `vercel rollback`, or promote the previous deployment |
| Voice worker | LiveKit Cloud | Manual: `lk agent deploy` from a clean checkout of a tagged commit (a deploy affects live sessions) | `lk agent rollback` to the previous version |
| Database | Supabase | Migrations only with explicit approval and a verified backup | Backups outside the repository |

## Rules that keep a push safe
- CI (`.github/workflows/ci.yml`) runs the backend and frontend tests on every push. Merge to `main` only when it is green.
- Anything that changes a prompt, a tool description or retrieval must pass the frozen memory eval before it reaches `main` (see `docs/EVAL_FREEZE.md`). A merge to `main` ships it.
- API previews are deliberately off: a preview would run branch code with production secrets against the production database.
- Frontend previews have their own `NEXT_PUBLIC_*` variables (Preview scope), pointing at the production API.
- `main` only moves forward: no force pushes, no history rewrites.

## Two traps that bit this project
- `vercel.json` must be plain UTF-8 **without a byte-order mark** (PowerShell 5.1 adds one). Vercel refuses the whole build. A test guards it.
- The bundled `backend/.tiktoken_cache/*` file is hash-checked at load time. Line-ending conversion corrupts it (`.gitattributes` marks it binary), and the library then re-downloads it on every cold start.

## Verifying a release
1. Region header: `X-Vercel-Id` reads `lhr1::lhr1` for the API.
2. `/health` returns `{"status":"ok"}`; `/agent`, `/transcribe` and `/speak` return 401 without a login.
3. Run the frozen eval (about $0.17) and compare with the previous run.
4. Worker: logs show `registered worker`; `lk agent versions` shows the commit.
