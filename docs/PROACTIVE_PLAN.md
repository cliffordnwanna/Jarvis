# Proactive JARVIS: reach the owner, talk with him, act for him (APPROVED with changes 2026-12-13)

Goal: JARVIS stops waiting for the app to be opened. It tells the owner what matters (and only that), he can answer from anywhere, and it
does work on his behalf with his approval. Status key: **verified** (checked in code, logs, data or vendor docs), **unverified**.

Design rule: JARVIS stays the brain. Outside tools are sensors (they notice) and hands (they do); they report to JARVIS, which decides whether
it matters. No second workflow engine. Every stage ships behind a switch (off by default), with tests, exact results and a rollback.
Stop and ask before any deploy, migration or secret change (CLAUDE.md).

## Where we start (verified 2026-12-13)
- Nothing reaches the owner outside the open app. pg_cron -> `POST /internal/jobs/{name}` -> rows in `nudge_history`; the open app polls
  `GET /nudges` every 5 minutes. No push, email or messaging sender exists. The only browser notification is a client-side timer.
- The morning briefing job runs at 02:00 UTC = 03:00 Lagos (`scheduler.py`, `pg_cron_jobs.sql`), and uses no calendar or email.
- Birthdays can produce two nudges a day: `scheduler.check_birthdays` and `nudge_engine.evaluate_nudges` both write `relationship_birthday`
  rows with different wording, so the message-based dedupe never matches.
- Gmail, Calendar and Drive work in chat. Voice's Google calls are refused, and before the Stage 0 fix each refusal deleted the stored token.

## Decisions (owner, 2026-12-13)
- **Channel: Telegram.** **No privacy filtering (owner's decision, 2026-12-14; replaces the earlier "short alerts only / pointer" rule):**
  every Telegram message is sent in full, exactly as the app would show it: chat replies, reminders, proactive nudges and the whole
  morning briefing, including names, amounts and email subjects. The owner accepts that bot messages pass through Telegram's servers and
  are not end-to-end encrypted. Replies are converted to plain text only (app-only timer/map markers removed).
- **Quiet hours 22:00-06:30 Lagos; at most 8 proactive messages a day.** Only reminders the owner set himself and system-failure alerts bypass
  both. Everything else waits for the morning or is dropped.
- **Traces: Langfuse Cloud, EU region.** Message text masked by default; tool names, timings, cost and errors unmasked. An env flag unmasks
  text for one debugging session, then goes back off.
- **No server yet.** Stages 1-5 need none. A small server is reconsidered only when a specific sensor needs one (Stage 6).

## Stage 0: clear what is broken (shipped 2026-12-14 as 1964de0, CI green; worker deploy of `voice-wip92` waits for approval)
1. Voice Google: a wrong server-side Google client no longer clears the owner's token (only `invalid_grant` does). The worker gets the API's
   client pair through `deploy/livekit/sync-google-secrets.ps1` (asks for the values; Vercel cannot return Sensitive variables). Owner runs it.
2. CI back on push and pull request to `main` (public repo: standard runners are free).
3. Push the local `voice-wip*` tags (rollback points for the worker).
4. Docs: `MILESTONES.md`, `EVAL_FREEZE.md`, migration 008/009 headers.
5. Voice noise spike: `VOICE_NOISE_MODE = off | nc | isolation`, default off, per-session solo/shared choice. Built and tested offline, not deployed.
6. Speaker enrollment: design only (`docs/SPEAKER_ENROLLMENT.md`).

## Stage 1: JARVIS reaches the owner (Telegram, outbound)
- **Linking:** Settings shows a one-time code (10 minutes, single use); the owner sends it to the bot; the bot stores his `chat_id`. Only that
  chat is ever answered or written to. Unlink in Settings. Code attempts are rate-limited per user and per IP (a wrong code counts against
  both), and codes are compared in constant time (`hmac.compare_digest` on a hash; the plain code is never stored). Five wrong codes void the
  pending code in the database (`telegram_links.code_attempts`, capped at 5 by a CHECK), so the limit holds across Vercel instances.
- **One send path:** `notify(user, kind, subject_key, text, urgency)` writes the nudge AND a delivery row. The channel sits behind an
  interface (`send`, `receive`, `link_user`); Telegram is the first implementation and nothing outside it assumes Telegram.
  Two switches, both off by default: `NOTIFY_DB_KEYS` (set to 1 only after migration 010: write `subject_key`/`local_date`) and`n  `TELEGRAM_ENABLED` (a channel exists); delivery rows are written only when both are 1.
- **Delivery (same pattern as Stage 2):** a `pg_net` trigger on delivery insert calls `POST /internal/jobs/deliveries` (CRON_SECRET), and a
  pg_cron sweep every minute picks up anything the trigger missed. Owner reminders must arrive within about 1 minute of their time. Retry with
  backoff, give up after 3, record the error code only. The app bell keeps working from the same rows.
- **Dedupe key in the migration:** unique `(user_id, nudge_type, subject_key, local_date)` where `subject_key` is the person, event or goal id
  (or a hash of the message for one-offs) and `local_date` is the owner's local date. For owner reminders `subject_key` = reminder id +
  scheduled time, so a rescheduled reminder is never swallowed by the dedupe. **The double birthday nudge is fixed first, in code, before
  any Telegram delivery exists:** both birthday paths call `notify`, and until the migration exists `notify` dedupes in code on the same key.
- **Quiet hours and the daily cap** are enforced in `notify`, not in each job. Bypass only for `kind in (owner_reminder, system_failure)`.
- **Morning briefing at the owner's local time** (`users.morning_nudge_time`, reused; its default for new users becomes 06:30, the owner's
  current 08:00 is his to change in Settings; time zone from `users.timezone`, already present).
  pg_cron calls a `briefings_due` job every 15 minutes; the job sends to each user whose local time has passed his briefing time and who
  has no briefing for that local date. No time zone is hardcoded in cron. The 02:00 UTC schedule is removed in the same change.
- **Watchdog:** a scheduled GitHub Actions job checks `GET /health` every 15 minutes and messages the owner through the same bot on failure
  (bot token as an Actions secret; no message content beyond "API down since HH:MM"). GitHub disables scheduled workflows in public repos
  after 60 days with no repository activity, and scheduled runs can be delayed, so this is not the only signal: **no briefing delivered by
  07:00 local time = a `system_failure` alert** (checked by the briefing job itself and by the 1-minute sweep).
- **Migration 010 (needs approval + verified backup):** `telegram_links` (user, chat_id, code hash/expiry/attempts, linked_at),`n  `notification_deliveries` (nudge id, channel, kind, bypass, status, attempts, last_error_code, send_after, local_date, sent_at),`n  `nudge_history.subject_key` + `local_date` (both or neither) + the partial unique index, `users.morning_nudge_time` default 06:30.
  RLS on and grants revoked from anon/authenticated on every new table (CLAUDE.md).
- **Verify:** offline tests for linking, dedupe, quiet hours, cap and bypass; one real message to the owner's chat; the bell and Telegram
  show the same nudges; no duplicate birthday over 3 days.
- **Built (2026-12-14, not deployed, migration not applied):** `backend/notify.py`, `backend/channels/` (interface, Telegram, fake,
  linking), both birthday paths and due reminders call `notify`, `backend/db/migrations/010_notifications.sql` + `rollback/010_notifications.sql`.
  Still to build: the delivery job + its pg_net trigger and 1-minute sweep, the webhook route for linking, Settings UI, `briefings_due`.

### Before applying migration 010 (read-only check)
The unique index is partial (`WHERE subject_key IS NOT NULL`) and the migration does not backfill, so old rows cannot make it fail. This
query shows the old duplicates anyway (as `notify()` would have keyed them), so the double-birthday history is visible before anything changes.
It returns ids, types, dates and counts only, never message text.
```sql
with keyed as (
  select n.user_id, n.nudge_type, n.delivered_at,
         case when n.nudge_type = 'relationship_birthday' and n.person_id is not null then 'person:' || n.person_id
              else 'message:' || md5(n.message) end as subject_key,
         (n.delivered_at at time zone coalesce(u.timezone, 'Africa/Lagos'))::date as local_date
  from public.nudge_history n
  left join public.users u on u.id = n.user_id
)
select user_id, nudge_type, subject_key, local_date, count(*) as row_count, min(delivered_at) as first_at, max(delivered_at) as last_at
from keyed
group by user_id, nudge_type, subject_key, local_date
having count(*) > 1
order by local_date desc, row_count desc;
```
Also confirm the columns do not exist yet (drift): `select column_name from information_schema.columns where table_schema = 'public' and
table_name in ('nudge_history', 'users') and column_name in ('subject_key', 'local_date');` should return no rows (checked 2026-12-14: none;`nusers.id and nudge_history.id are uuid primary keys, nudge_history.user_id uuid NOT NULL).

### Applying migration 010 (only with the owner's approval)
```powershell
& .\venv\Scripts\python.exe deploy\db\migrate_010.py backup     # read-only; writes <home>\Backups\jarvis\before-010-<YYYYMMDD-HHMMSS>.json + .sha256
& .\venv\Scripts\python.exe deploy\db\migrate_010.py apply --backup <that file>   # refuses a backup over 1 hour old or with a wrong hash; runs verify
& .\venv\Scripts\python.exe deploy\db\migrate_010.py verify     # read-only; PASS/FAIL per check
# only then: NOTIFY_DB_KEYS=1 on the API (Vercel env) and redeploy. TELEGRAM_ENABLED stays 0 until the delivery job exists.
# rollback: NOTIFY_DB_KEYS=0 and TELEGRAM_ENABLED=0, redeploy, then
& .\venv\Scripts\python.exe deploy\db\migrate_010.py rollback   # refuses while a chat is linked or delivery rows exist
```

## Stage 2: the owner talks to JARVIS (Telegram, inbound)
- **Webhook = durable inbox.** `POST /telegram/webhook` checks Telegram's secret-token header and the linked `chat_id`, inserts the raw
  update into `telegram_inbox` (unique on `update_id`, so Telegram's retries are no-ops) and returns 200 immediately. Nothing else happens in
  that request: **work is never relied on to continue after the response on Vercel Python.**
- **Processing:** the insert triggers `pg_net` -> `POST /internal/jobs/telegram` (CRON_SECRET), which claims unprocessed rows, runs each
  through the SAME agent as chat (same tools, memory, honesty rules, tool selection, Deep-research router) and replies. A pg_cron sweep every
  minute picks up anything the trigger missed. Each row records processed_at and an error code; a row is never processed twice.
- **Voice notes** are transcribed with the existing Deepgram path, then handled as text.
- **History:** each exchange is saved to the owner's conversation, so the app shows it. Replies are sent in full (no privacy filtering).
- **Verify:** duplicate `update_id` ignored; unknown chat ignored; the frozen eval still applies because the agent is the same; a real
  round trip under 10 s.
- **Live (2026-12-14):** migrations 012 + 012b applied, `TELEGRAM_INBOUND=1`. The app's `/agent` turn moved into
  `main.prepare_text_turn` + `main.text_turn_events`, which `/agent` and `backend/telegram_inbox.py` both use (no prompt change). Webhook
  stores the linked chat's text messages (503 only when that insert fails, so Telegram retries); every drop logs a reason code. The job
  claims once (`attempts` capped at 1), shows "typing…", saves to "Telegram · <day>" (one conversation per local day), and replies with the
  agent's answer in full as plain text. (A `TELEGRAM_PRIVACY` strict/balanced pointer filter was built and removed the same day by the
  owner's decision above.) Each reply is recorded as `reply_kind` 'full' and the day's counts are logged (counts only). Turns go through the
  Deep-research auto-router exactly like `/agent` (same flags; the shared `routers.research.deep_events`). Stuck rows are failed
  `unknown_outcome` and the owner is asked to resend. A voice note or photo from the linked chat gets one reply, "I can't read voice notes or
  photos on Telegram yet; that's coming soon. Type it, or use the app." (nothing stored, the file never fetched). Not included yet:
  voice-note transcription, photo understanding, a conversation deep link in the app.
- **Proactive messages (Stage 1 delivery) follow the same decision:** reminders, nudges about people or money, and the morning briefing go
  out with their full text (the counts-only `briefing_summary` was removed).

## Stage 3: JARVIS decides what is worth saying
- **Morning briefing v2:** today's calendar, important unread email (sender in the people store, or interview/offer/payment), reminders due
  today, weather, the goal that matters most. Reads with the existing Google tools.
- **Before events:** for an event with a location, a "leave by" message from the existing departure planner, 30 minutes before.
- **Email watch:** every 15 minutes, new important mail gets one line. A nano model decides "tell now / put in briefing / ignore" inside the
  quiet hours and cap, and records the reason (no email text stored).
- **Evening check-in** (off by default): what got done, what slipped.
- **Feedback:** a 👍/👎 under every proactive message, stored; a fixed set of test days (fake calendars and inboxes) becomes this stage's eval.
- **Verify:** precision on the test days; fewer than 8 messages on a busy day; nothing during quiet hours except bypass kinds.

## Stage 4: the owner can trust it
- Langfuse Cloud EU per the decision above: every chat, voice and Telegram turn, tool call, cost and error; text masked unless the debug flag is on.
- Run the Cloudflare security-audit skill on the repo once.
- **Verify:** a sample trace shows tool names and timings with no message text; the debug flag turns text on for one session only.

## Stage 5: JARVIS acts for the owner (with approval) = slimmed M4
- Every action is a proposal with a stable operation id: proposed -> approved -> running -> completed / failed / unknown. Approve and
  Reject buttons on Telegram (or in the app). An unknown outcome is never retried automatically.
- First actions: create reminders and calendar events; LivePortfolio edits (its own approval step exists); Gmail drafts (needs the
  `gmail.compose` scope and a reconnect). Nothing is sent by email automatically.
- A voice match or a Telegram message alone never authorizes an action; the approval comes from the linked chat's button or the signed-in app.

## Stage 6: more sensors (only after Stages 1-3 work)
- Serverless page watch: a daily job fetches a short list of pages (OpenAI/Deepgram/LiveKit deprecation pages, chosen job and grant pages),
  hashes the readable text and hands changes to the Stage 3 decider.
- Later, each judged on its own: ActivityWatch daily totals; money from bank alert emails; Graphiti only if it beats Mem0 on the frozen eval.
  A small server only when one of these really needs it. Not doing: tools that copy the owner's browser sign-ins.

## Programme of 2026-12-14 (batches; status in `MILESTONES.md`)
- **Confirmed writes in code** (Batch 2, `backend/tools/confirm.py`): a write tool's first call returns a preview and a `draft_id` and writes
  nothing; the write runs only when that exact draft was shown in the previous assistant turn and the owner's next message is a plain yes.
  "No", "wait", "yes but ..." or any new request cancels it. The same rule serves voice read-back in Batch 6 and the Notion writes in Batch 3.
- **Drive v2** (`DRIVE_V2`, off): reads the whole Drive with `drive.readonly`; creates Docs and Sheets only with `drive.file`, in a "JARVIS"
  folder JARVIS makes itself; it can append only to Sheets it created. Not in voice for now.
- **Notes** (Batch 3, revised 2026-12-14): Notion through its hosted MCP server (`NOTION_MCP`), connected like LivePortfolio from
  Settings > Connections > Notion. There's no integration token.
  - The model sees five wrapper tools: notes_add, notes_find, notes_recent, notes_read and notes_append. Together they cost 620 tokens;
    Notion's own allowlisted tools would cost about 12k.
  - Notes go to "JARVIS Notes" under the page "JARVIS", with Name, Tags, Created time, Person, and Source (app/telegram/voice, set from
    the channel).
  - notes_find searches the notes database, then the whole workspace. notes_read reads any page.
  - The two writes are confirmed writes.
  - The MCP tools the wrappers call are pinned by a snapshot test. `NOTION_RAW_TOOLS` shows Notion's tools directly instead (off).
- **Briefing v2** (Batch 4): at `users.morning_nudge_time` in the owner's zone. Stage 3's email watch and event alerts come in Batch 7,
  after Briefing v2 has run live for 3 days.

## After Telegram (lower priority, tracked)
- **No TTS backup after 2027-01-06.** Not urgent: `/speak` uses Deepgram (`backend/routers/transcribe.py:88`) and voice defaults to Deepgram
  Aura (`backend/voice/tts.py`); OpenAI TTS is only the `VOICE_TTS_PROVIDER=openai` rollback, which stops working after that date. A second
  TTS provider is needed only as a backup.
- **STT backup shuts down 2027-02-26** (dates from OpenAI's deprecations page as given by the owner on 2026-12-14; not re-read from this machine): `gpt-4o-mini-transcribe` on 2027-02-26,
  its 2025-03-20 snapshot on 2027-01-20. The voice backup uses the undated alias `gpt-4o-mini-transcribe` (`backend/voice/providers.py:38`),
  so its date is 2027-02-26. OpenAI's replacements are `gpt-transcribe` / `gpt-live-transcribe`; switch (and test the realtime path) before
  then. Deepgram stays the primary.
