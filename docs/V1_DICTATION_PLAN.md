# V1 plan: record-and-transcribe in the composer + read-aloud (PLAN ONLY, no code until the owner says go)

Principle: voice input becomes another way to fill the text composer. Text chat is the path that scored 100% on the frozen eval, so
dictation inherits that accuracy and adds NO new retrieval path. The voice worker is not touched.

## User flow
1. Tap the mic in the composer, speak, tap again (or auto-stop at the max length). Nothing is recorded unless tapped; the page shows a red
   "recording" state and a timer.
2. The browser uploads the clip to `POST /transcribe`; the returned text lands in the composer, editable. Setting "Send immediately"
   (off by default, stored in the browser) sends it straight away instead.
3. Each assistant message gets a speaker button. Tap = `POST /speak` for that message, played once; tap again = stop. No auto-play.

## Files touched
Backend (new unless noted)
- `backend/routers/transcribe.py`: `POST /transcribe`, `POST /speak`.
- `backend/voice/stt_prerecorded.py`: one HTTP call to Deepgram prerecorded (`/v1/listen`, model nova-3, `language=en`, `smart_format=true`).
- `backend/voice/keyterms.py`: builds the keyterm list (below). `backend/voice/tts_rest.py`: Deepgram speak (`/v1/speak`, reuses `VOICE_TTS_DEEPGRAM_MODEL`).
- `backend/main.py` (edit): register the router. `backend/middleware/request_safety.py` (edit): per-path body limit table
  (`/transcribe` up to 2 MB; everything else stays 256 KB). `backend/middleware/rate_limit.py` (edit): `/transcribe` and `/speak` 20/min.
- Tests: `backend/tests/test_transcribe.py` (Deepgram mocked).
Frontend
- `frontend/lib/dictation.ts` (pure state machine + mime selection, node-tested), `frontend/components/DictationButton.tsx`,
  `frontend/components/ReadAloudButton.tsx`, `frontend/app/page.tsx` (edit: composer button, per-message speaker), `frontend/tests/dictation.test.mjs`.

## Endpoints and limits (all env-tunable)
| | `POST /transcribe` | `POST /speak` |
|---|---|---|
| Auth | Supabase JWT (`get_current_user`), same as `/agent` | same |
| Body | raw audio (`Content-Type: audio/webm\|audio/mp4\|audio/ogg\|audio/wav`), no multipart dependency | JSON `{"text": "..."}` |
| Max | 90 s and 2 MB (`TRANSCRIBE_MAX_SECONDS`, `TRANSCRIBE_MAX_BYTES`); 413/422 beyond | 1,500 characters (`SPEAK_MAX_CHARS`) |
| Returns | `{text, duration_s, language}`; nothing else | `audio/mpeg` stream |
| Per-day cap | `TRANSCRIBE_MAX_PER_DAY` (default 300) | `SPEAK_MAX_CHARS_PER_DAY` (default 30,000) |
| Kill switch | `ENABLE_TRANSCRIBE=0` -> 404 | `ENABLE_SPEAK=0` -> 404 |
Opus at about 24-32 kbps is roughly 3-4 KB per second, so 90 s is about 0.35 MB: well under the Vercel 4.5 MB body limit and the 2 MB cap.

## Names (keyterm prompting)
Nova-3 accepts `keyterm` on prerecorded audio (repeated query parameter; multi-word phrases joined). Documented reports put the cap around
100 terms / 500 tokens; the exact prerecorded cap must be confirmed in Deepgram's API reference before I rely on it.
The list is DERIVED, never hardcoded: the user's display name, `people.name` (first and last tokens), and proper nouns mined from stored
memory text (Mem0 + memory files), ranked by frequency and recency, cached 10 minutes, capped at `TRANSCRIBE_MAX_KEYTERMS` (default 60).
The people table alone is not enough: today it holds 2 people, while family names live in Mem0 and memory files.

## Privacy
- Audio is never stored: it is read into memory, sent to Deepgram, and dropped. Not written to disk, DB or logs.
- Logs record numbers only (duration, bytes, ms, status), never the transcript or audio.
- The transcript only reaches chat history if the user sends it. Nothing records unless the user taps; the mic stream is stopped on stop,
  on tab hidden, and on unmount.
- UNSURE: whether Deepgram retains prerecorded audio / uses it for model improvement on pay-as-you-go by default. I will check their
  docs and set the opt-out parameter if it exists, then report what it says. This must be verified before go-live.

## Cost per clip (third-party figures; confirm on deepgram.com/pricing)
- Nova-3 prerecorded about $0.0043 per minute: a 30 s clip is about **$0.002** (a fifth of a cent).
- Aura-2 TTS $0.030 per 1,000 characters: a 200-character reply is about **$0.006**, a 400-character reply about $0.012. Paid only when the
  speaker button is tapped.
- No LiveKit minutes, no worker cold start, no hot mic.

## Flags and rollbacks
- API: `ENABLE_TRANSCRIBE`, `ENABLE_SPEAK` (default on once tested; `=0` is the rollback).
- Frontend: `NEXT_PUBLIC_DICTATION`, `NEXT_PUBLIC_READ_ALOUD` (off unless `=1`); remove and redeploy to roll back.
- The live-voice button and the worker stay as they are.

## Tests
Backend: auth required; kill switches; size/duration limits; unsupported types; Deepgram error -> clean 502 with no leaked body; keyterm
builder (derivation, cap, dedupe, no hardcoded names); per-day cap; no audio or text in logs. Frontend (node): record/stop/auto-stop/cancel
state machine, mime selection (webm vs mp4), tab-hidden stops the mic. Browser: Playwright with Chromium's fake media device for a real
MediaRecorder round trip against a mocked `/transcribe`.

## Unsure / to verify before building
1. Deepgram prerecorded keyterm cap and the exact opt-out parameter for data retention.
2. iOS Safari: MediaRecorder produces `audio/mp4`; Deepgram should accept it, but it must be tested on a real iPhone (PWA mic permission too).
3. Per-day cap storage: the live `api_usage` table has only `(user_id, date, tomtom_calls)`. A per-day cap needs two new columns
   (`transcribe_calls`, `speak_chars`): an additive migration, which needs approval and a backup. Without it the cap can only be
   per-process (weak on serverless). Proposal: ship V1 with the per-request limits and the rate limit, and add the daily cap with the
   migration only if the owner wants it.
4. Vercel function region/latency for the upload (the API has had 10 s cold starts); expect 1-3 s round trip warm, unmeasured.
5. Whether to keep the existing live-voice mic icon: both icons side by side would confuse. Proposal: dictation owns the composer mic;
   live voice moves behind a labelled button.
