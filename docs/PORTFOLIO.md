# LivePortfolio (read path)

Status key: **verified** (tested offline here, or read from the server's published metadata), **unverified** (needs the real consent / deploy).
Off unless `JARVIS_PORTFOLIO=1`. Read-only: there is no tool that writes to the portfolio (edits are a later, separately approved step).

## What it does
JARVIS reads the owner's published portfolio through the LivePortfolio MCP server (`portfolio_get`), keeps a PII-free snapshot and ~10-40 retrieval
chunks, and answers career questions (CV, projects, skills, employers, education) from them, citing "LivePortfolio (vN)". It never writes to Mem0
or notes. If the portfolio and memory disagree it says so and shows both; a conflict report is available on demand in Settings.

## Design
- **OAuth** (verified from public metadata): `https://liveportfolio.site/.well-known/oauth-protected-resource` names a Supabase Auth issuer; its metadata lists
  authorize, token and **registration** endpoints, `grant_types` incl. `refresh_token`, PKCE `S256`, and public clients (`none`). JARVIS registers once as a public
  client (no client secret), sends the owner through one consent page, stores only the **refresh token, encrypted** (Fernet, key `PORTFOLIO_TOKEN_KEY`).
  Unverified until the first consent: the scope the server wants (`PORTFOLIO_OAUTH_SCOPE`, default `openid offline_access`) and that a refresh token is
  actually returned for this client. The docs say the access token is not bound to the MCP address by audience (no RFC 8707 support in the metadata).
- **Tables** (migration `007_portfolio.sql`, new tables only, RLS on, grants revoked): `portfolio_snapshots` (last 10 versions, PII-stripped), `portfolio_sync_state`,
  `portfolio_chunks` (replaced wholesale per version: upsert, then delete vanished, then count check; never empty during a sync), `portfolio_oauth`.
  Chunks are a separate table, not rows in Mem0/notes, so a replace can never touch what the owner has taught JARVIS. Retrieval ranks ~30 chunks in the API (cosine + keywords), no pgvector RPC.
- **PII:** `email`, `phone`, `whatsapp` keys, `mailto:`/`tel:`/`wa.me` links, stray addresses and 9+ digit numbers are removed before storing, embedding, logging or prompting. The server also withholds them unless the owner allowed contact details at consent: leave that off.
- **Untrusted text:** portfolio text enters a prompt only as quoted evidence between `<<<PORTFOLIO` / `PORTFOLIO>>>` with its own delimiters neutralised, never in the system prompt, and the model has no tool that can act on it.
- **Where it is used:** pre-retrieval adds a portfolio block for career questions; tool `portfolio_read` (registry triggers include "where do I work now", "what projects do I have", and "list my skills"); also in voice (read-only). The voice worker needs `JARVIS_PORTFOLIO=1`, `PORTFOLIO_TOKEN_KEY` (same value as the API) and the Google client pair as secrets, or the tools do not register and voice says so (`backend/voice/honesty.py`).
- **Sync:** after consent, "Sync now" in Settings, and a daily `portfolio_sync` job (`/internal/jobs/portfolio_sync`, `deploy/vercel/pg_cron_portfolio.sql`, draft). Errors go to `last_error`, never raise.
- **Settings:** `/settings` shows a LivePortfolio section only when the API answers `/portfolio/status` (404 when the flag is off).

## Env (names only)
`JARVIS_PORTFOLIO=1`, `PORTFOLIO_TOKEN_KEY` (long random string, owner-generated, never printed), optional `PORTFOLIO_MCP_URL`, `PORTFOLIO_OAUTH_SCOPE`, `PUBLIC_API_URL`, `FRONTEND_URL`.

## Rollback
`JARVIS_PORTFOLIO=0` (or unset) and redeploy: routes 404, the tool and the prompt block disappear. Snapshots and chunks are derived and safe to drop (rollback SQL at the bottom of migration 007).
Disconnect in Settings forgets the token; also revoke the app at `https://liveportfolio.site/oauth/connections`.

## Not built
Edits (preview / apply / undo through `portfolio_apply_changes` with the server's approval link). A resolve-conflict button (resolving means changing memory; tell JARVIS in chat which source is current).
