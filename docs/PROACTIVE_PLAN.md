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
- **Channel: Telegram.** Short alerts only. Anything about other people or money is a one-line pointer with a link into the app, never the
  detail itself (bot messages pass through Telegram's servers and are not end-to-end encrypted).
- **Quiet hours 22:00-06:30 Lagos; at most 8 proactive messages a day.** Only reminders the owner set himself and system-failure alerts bypass
  both. Everything else waits for the morning or is dropped.
- **Traces: Langfuse Cloud, EU region.** Message text masked by default; tool names, timings, cost and errors unmasked. An env flag unmasks
  text for one debugging session, then goes back off.
- **No server yet.** Stages 1-5 need none. A small server is reconsidered only when a specific sensor needs one (Stage 6).

## Stage 0: clear what is broken (in progress)
1. Voice Google: a wrong server-side Google client no longer clears the owner's token (only `invalid_grant` does). The worker gets the API's
   client pair through `deploy/livekit/sync-google-secrets.ps1` (asks for the values; Vercel cannot return Sensitive variables). Owner runs it.
2. CI back on push and pull request to `main` (public repo: standard runners are free).
3. Push the local `voice-wip*` tags (rollback points for the worker).
4. Docs: `MILESTONES.md`, `EVAL_FREEZE.md`, migration 008/009 headers.
5. Voice noise spike: `VOICE_NOISE_MODE = off | nc | isolation`, default off, per-session solo/shared choice. Built and tested offline, not deployed.
6. Speaker enrollment: design only (`docs/SPEAKER_ENROLLMENT.md`).

## Stage 1: JARVIS reaches the owner (Telegram, outbound)
- **Linking:** Settings shows a one-time code (10 minutes, single use); the owner sends it to the bot; the bot stores his `chat_id`. Only that
  chat is ever answered or written to. Unlink in Settings.
- **One send path:** `notify(user, kind, subject, text, urgency)` writes the nudge AND a delivery row; a job sends pending deliveries to
  Telegram (retry with backoff, give up after 3, record the error code only). The app bell keeps working from the same rows.
- **Dedupe key in the migration:** unique `(user_id, nudge_type, subject_key, local_date)` where `subject_key` is the person, event or goal id
  (or a hash of the message for one-offs) and `local_date` is the owner's local date. **The double birthday nudge is fixed first, in code,
  before any Telegram delivery exists:** both birthday paths call `notify`, and the key makes the second insert a no-op.
- **Quiet hours and the daily cap** are enforced in `notify`, not in each job. Bypass only for `kind in (owner_reminder, system_failure)`.
- **Morning briefing at the owner's local time** (default 06:30, from user settings; time zone from `users.timezone`, already present).
  pg_cron calls a `briefings_due` job every 15 minutes; the job sends to each user whose local time has passed his briefing time and who
  has no briefing for that local date. No time zone is hardcoded in cron. The 02:00 UTC schedule is removed in the same change.
- **Watchdog:** a scheduled GitHub Actions job checks `GET /health` every 15 minutes and messages the owner through the same bot on failure
  (bot token as an Actions secret; no message content beyond "API down since HH:MM").
- **Migration (needs approval + verified backup):** `telegram_links` (user, chat_id, linked_at), `notification_deliveries` (nudge id, channel,
  status, attempts, last_error_code, sent_at), `nudge_history.subject_key` + `local_date` + the unique index, `users.briefing_time`.
  RLS on and grants revoked from anon/authenticated on every new table (CLAUDE.md).
- **Verify:** offline tests for linking, dedupe, quiet hours, cap and bypass; one real message to the owner's chat; the bell and Telegram
  show the same nudges; no duplicate birthday over 3 days.

## Stage 2: the owner talks to JARVIS (Telegram, inbound)
- **Webhook = durable inbox.** `POST /telegram/webhook` checks Telegram's secret-token header and the linked `chat_id`, inserts the raw
  update into `telegram_inbox` (unique on `update_id`, so Telegram's retries are no-ops) and returns 200 immediately. Nothing else happens in
  that request: **work is never relied on to continue after the response on Vercel Python.**
- **Processing:** the insert triggers `pg_net` -> `POST /internal/jobs/telegram` (CRON_SECRET), which claims unprocessed rows, runs each
  through the SAME agent as chat (same tools, memory, honesty rules, tool selection, Deep-research router) and replies. A pg_cron sweep every
  minute picks up anything the trigger missed. Each row records processed_at and an error code; a row is never processed twice.
- **Voice notes** are transcribed with the existing Deepgram path, then handled as text.
- **History:** each exchange is saved to the owner's conversation, so the app shows it. Replies follow the Stage 1 privacy rule.
- **Verify:** duplicate `update_id` ignored; unknown chat ignored; the frozen eval still applies because the agent is the same; a real
  round trip under 10 s.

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

## After Telegram (lower priority, tracked)
- **No TTS backup after 2027-01-06.** Not urgent: `/speak` uses Deepgram (`backend/routers/transcribe.py:88`) and voice defaults to Deepgram
  Aura (`backend/voice/tts.py`); OpenAI TTS is only the `VOICE_TTS_PROVIDER=openai` rollback, which stops working after that date. A second
  TTS provider is needed only as a backup.
- **STT backup shutdown date: unverified.** The voice speech-to-text backup is `gpt-4o-mini-transcribe` (`backend/voice/providers.py:38`).
  OpenAI's deprecations page (platform.openai.com/docs/deprecations, now redirecting to developers.openai.com/api/docs/deprecations) could not
  be read on 2026-12-13 (DNS failure from this machine). Check it by hand before relying on the backup.
