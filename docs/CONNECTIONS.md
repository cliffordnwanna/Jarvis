# Connections (Gmail, Calendar, Drive)

One generic mechanism: a row per (user, provider) in `connections` (migration 008), refresh tokens encrypted with a key derived (HKDF, one context per
provider) from `PORTFOLIO_TOKEN_KEY`, access tokens kept in memory only. A connection is offered once its credentials are set; there is no feature flag.
LivePortfolio keeps its own table (`portfolio_oauth`): it uses dynamic client registration and was waiting on its first consent when this was built.

## Setup (once)
1. Google Cloud (personal account): enable the Gmail, Calendar and Drive APIs; OAuth consent screen **External, In production** (in Testing, refresh tokens
   expire after 7 days; one user means only an "unverified app" warning); add yourself as a user.
2. OAuth client of type **Web application**. Authorised redirect URI, exactly: `https://jarvis-api-sooty.vercel.app/connections/google/callback`
3. `npx vercel env add GOOGLE_CLIENT_ID production --value <id> --yes` and the same for `GOOGLE_CLIENT_SECRET` (never in chat or the repo). Redeploy the API.
4. The voice worker needs the same two variables only if it should read Google (it registers the same read tools): `lk agent update-secrets`.
5. Apply `backend/db/migrations/008_connections.sql` (after approval and a backup check). Settings then shows Connections; press Connect per service.

## Scopes (one consent per service, minimum each)
| Service | Scope | Can |
|---|---|---|
| Gmail | `gmail.readonly` | search and read. No send scope exists: JARVIS can only build a compose link you click. |
| Calendar | `calendar.events` | read; create and change events (clock guard: the time must come from `time_math`) |
| Drive | `drive.readonly` | search and read Docs, Sheets (CSV) and PDFs |

Personal Google accounts only: an account at `wemabank.com` is rejected after the code exchange, the new token is revoked, and nothing is stored.
Voice gets the read tools only (calendar writes wait for a voice confirmation guard).

## Safety
- Live queries only. No mailbox sync, no embeddings of mail or Drive content. Email, event and file text is wrapped as quoted DATA with its delimiters
  neutralised, and the wrapper tells the model never to follow instructions inside it. Bodies are not logged.
- A revoked or expired token flips the row to `needs_reconnect` once; there is no retry loop. Disconnect revokes the token at Google.

## Try it after connecting
- Gmail: "find my latest email from Tunde", then "open it". Calendar: "what's on my calendar tomorrow"; "add lunch with Ada Friday at 1pm" (read back the day and time it gives).
- Drive: "find the doc named project plan", then "what does it say". Draft: "draft an email to Ada about the invoice" (you get a link; JARVIS cannot send).

## Adding a provider
Add its entry (scopes, tools, Settings row) next to `backend/connections/google.py`, its tools in `backend/tools/`, hints and triggers in `backend/tools/registry.py`,
selection phrases in `eval/tool_selection_check.py`.
