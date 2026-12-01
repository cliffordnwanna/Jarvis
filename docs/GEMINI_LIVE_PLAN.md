# Gemini for JARVIS voice: verified facts, options, plan (PLAN ONLY, no code, nothing deployed)

Sources: Google AI Studio docs (aistudio.google.com/docs/pricing, /live-api, /live-api/capabilities, /live-api/session-management, /terms,
/live-api/ephemeral-tokens) and LiveKit docs/PyPI/pricing, read 2026-12-01. "Not found" means the page did not say, not that the answer is no.

## What the pasted brief got right and wrong
| Claim | Verified? |
|---|---|
| A model called "Gemini 3.8 Live" exists | YES: `gemini-3.8-live` (also `gemini-3.8-live-extended-thinking`, `gemini-3.1-flash-live-preview`, `gemini-2.5-flash-native-audio-preview-12-2025`) |
| Prices $0.005/min audio in, $0.018/min audio out, text $0.75 / $4.50 per 1M | YES, paid tier, verbatim from Google's table. LiveKit's own page lists the model at $0.0182/min |
| Free tier content may be used to improve products; paid tier is not | YES. Free: used, human reviewers "may read, annotate, and process your API input and output". Paid: "doesn't use your prompts ... or responses to improve our products". PAID TIER ONLY for JARVIS |
| LiveKit has a plugin that supports Gemini Live | YES: `livekit-plugins-google` (latest 1.9.0, 2026-11-25), class `google.realtime.RealtimeModel`; our worker pins livekit-agents 1.8.5 so we would pin the plugin to 1.8.5 (docs: Gemini 3.8 needs plugin 1.8.5 or later) |
| "We have a VPS, keep the worker there" | WRONG: the worker is on LiveKit Cloud. LiveKit session minutes still count whichever model is used |
| "Current stack is GPT-4o mini + OpenAI TTS" | WRONG: gpt-5.4-mini + Deepgram Aura-2 (Orion) |
| 10 min audio in + 5 min out is about $0.14 | Arithmetic is right ($0.05 + $0.09). How a LONG session is billed (is earlier context re-billed every turn?) was NOT FOUND in Google's pages: must be measured on a real bill |

## Facts that decide the design
- **Session limits:** audio-only session 15 min; the connection lasts about 10 min before a GoAway message; context window compression
  ("sliding window") and session resumption (tokens valid 2 h) extend this. A worker needs reconnect logic for any conversation over 10 min.
- **Function calling:** Google supports it, including non-blocking. LiveKit's Gemini page says "Asynchronous function calling is not supported. The model
  pauses and waits for your tool response." So during a tool call the voice is silent.
- **Push-to-talk:** Google's API can disable automatic voice detection (`realtimeInputConfig.automaticActivityDetection.disabled`) and take
  `activityStart`/`activityEnd` from the client. BUT LiveKit's turns page says models that keep their own turn-taking, "such as the Gemini Live API,
  don't support client-side turn-taking". Whether our `turn_detection="manual"` push-to-talk works with Gemini is UNVERIFIED: first spike item.
- **Our voice (Orion) and name pronunciation:** Gemini 3.8 Live speaks with its own voices (default "Puck"). A separate TTS with a realtime model
  (`modalities=["TEXT"]`) is documented but LiveKit warns it "only works with non-native-audio models". So Option A very likely means giving up
  Orion and our pronunciation filter. Gemini does support `custom_vocabulary` (up to 1,000 terms) for what it hears, not for how it speaks.
- **Our own agent is slow right now:** measured today through the eval endpoint, the context step alone is 3.8-7.3 s warm (median 4.7 s) and a whole
  answer 5.6-8.1 s (median 7.1 s). An `ask_jarvis` tool call would cost about that much of silence, not the 1.5-3 s estimated. This must be fixed or
  explained first, for V2 and for any Gemini design.
- **Keys:** the Google key stays in the LiveKit Cloud worker secrets (server side). Ephemeral browser tokens exist (preview) but are not needed.

## Options
- **A. Gemini Live as the voice brain, with ONE tool `ask_jarvis`** (the advisor's design). Gemini does audio, interruptions, small talk. Anything about the
  user, memory or tools goes to our existing agent. Drops Deepgram STT, our TTS, our voice LLM. Risks: silence during `ask_jarvis` (about 6-8 s today);
  Gemini answering personal facts on its own (the hallucination risk the eval protects against); no Orion or name pronunciation control;
  push-to-talk unproven; 10-min connection handling; long-session billing unknown.
- **B. Gemini as the LLM only, inside the pipeline we already have** (`livekit.plugins.google.LLM`, text model; Deepgram STT and Orion TTS stay).
  Keeps push-to-talk, the pronunciation filter, our tool adapter, our context and retrieval. Gains: a possibly faster and cheaper model. Risk: the
  model change must be re-scored on the frozen eval, and I have NOT verified Gemini text-model names, prices or latency (not in this research round).
- **C. Do nothing on voice models; first cut our own latency** (the 4.7 s context step), which every option depends on.

## Recommendation
1. C first (small, measurable): break down `context_ms` and remove the avoidable parts. No behaviour change to answers; re-run the eval to prove it.
2. Run a read-only SPIKE of A on a branch, outside production, using Google's SDK directly (no LiveKit needed): 40 frozen questions as TEXT into a Live
   session with `ask_jarvis` mapped to the eval endpoint. Measures: does it call the tool for every personal question; accuracy vs Run 4; cost;
   time to first audio with and without a tool call. Paid tier key only. Cap: `--max-usd 1.00`.
3. In parallel, price/verify B (Gemini text model docs) and decide A vs B on data.
Go / no-go gates: A proceeds only if tool-call compliance on personal questions is 100% and frozen-eval accuracy is no worse than Run 4, AND push-to-talk works.

## Integration design for A (if the spike passes). Nothing hardcoded, one brain
- `VOICE_ENGINE=pipeline|gemini` (default pipeline). `pipeline` is today's code untouched = instant rollback.
- New `backend/voice/gemini_engine.py`: builds `google.realtime.RealtimeModel(model=GEMINI_LIVE_MODEL, voice=..., instructions=...)`; instructions are the
  voice style block plus a hard rule: never state a fact about the user without calling `ask_jarvis`.
- New `ask_jarvis` function tool: the worker closure injects the verified `user_id` (the model never supplies it, same as the current tool adapter).
  It POSTs to a new service route `POST /internal/voice/ask`, authenticated by a worker-only secret (like `CRON_SECRET`), which runs the SAME
  agent path as `/agent` (shared prompt builder, RETRIEVED FACTS, same tools, same ownership checks) and returns the final text.
- Persistence: the worker saves the spoken transcripts through the existing queue (`messages.meta.source="voice"`); the internal route does not
  double-save.
- Transcripts need input/output audio transcription turned on; the plugin parameter names are not in LiveKit's docs: confirm in the installed plugin.
- Files likely to change: `backend/requirements.txt` (+ `livekit-plugins-google==1.8.5`), `backend/livekit_agent.py` (engine branch),
  `backend/voice/gemini_engine.py` (new), `backend/voice/ask_jarvis.py` (new), `backend/routers/internal.py` (+route), tests, `eval/gemini_live_eval.py`
  (spike harness, new), deploy docs. Worker secrets: `GOOGLE_API_KEY` (paid project), `VOICE_SERVICE_SECRET`.
- Tests (all mandatory per the brief): natural back-and-forth; interrupt while speaking; a personal-memory question; a real authorized tool call
  and its spoken result; transcripts persisted; session isolation and auth (wrong user cannot call the route); first-audio latency; cost per session.

## Costs (estimates; paid tier)
- Gemini audio: $0.005/min in + $0.018/min out. With push-to-talk, input is billed only while the button is held (unverified: whether silence is billed).
  A 10-minute chat with about 5 minutes of the assistant talking is about $0.14. Unknown: long-session context re-billing.
- LiveKit: unchanged; the 1,000 free agent minutes per month apply whichever model runs. Overage on Build plan not shown on the pricing page.
- Today's pipeline for comparison: Deepgram streaming STT about $0.0077/min (third-party figure), Aura-2 $0.030 per 1,000 characters (confirmed),
  plus the chat model tokens per turn (about 13k input tokens).

## Risks
Hallucinated personal answers; silent gaps during `ask_jarvis`; loss of Orion and pronunciation control; push-to-talk unsupported; 10-min connection
limit; long-session billing unknown; free-tier use must be avoided; a preview model name can change; more moving parts at the bank-privacy edge
(audio now goes to Google as well as Deepgram: paid tier terms only).

## Rollback
`VOICE_ENGINE=pipeline` (worker secret) or redeploy the previous worker version `cVgbK3KgVyBX`.
