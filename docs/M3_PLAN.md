# M3 plan (one page): voice speed, control and shared context. APPROVED with changes; not yet built.

Design rule from the owner: nothing task-specific is hardcoded; the agent must cope with real-life phrasing. Concretely:
tool sets come from measured usage and config (not a fixed count or a list buried in code); retrieval labels come from the
data where possible; every list that does live in code is a default that an environment variable overrides.

Order (changed): 0 baseline -> 1 shared context -> 2 usage-based tool set -> 3 push-to-talk + idle -> 4 pronunciation -> 5 preemptive spike (open-mic only).

| # | Step | Change | Verify | Rollback |
|---|------|--------|--------|----------|
| 0 | Voice baseline (no code change) | Read the worker logs of the owner's baseline session (Orion, English STT, first-audio metric): time-to-first-audio, tool ms, STT confidence. Nothing is changed until this exists. | Numbers recorded in this file. | n/a |
| 1 | Shared context for voice | Move the world-state/profile/summary assembly out of `main.build_turn_system_prompt` into `backend/context/turn_prompt.py` (no FastAPI import). `main.py` calls it unchanged. Voice calls it, then appends the voice style block. Voice then knows name, location, time, weather and gets the same RETRIEVED FACTS block. | Text prompt byte-identical before/after (snapshot test); voice prompt has name + location; **frozen eval re-run before the worker deploys**. | `VOICE_SHARED_CONTEXT=0` |
| 1b | Per-turn retrieval in voice (part of step 1) | The voice prompt is built at session start with no user message, so retrieval cannot live there. Override `Agent.on_user_turn_completed(turn_ctx, new_message)` (exists in SDK 1.8.5: runs after the user's turn ends, before the model answers): call `preretrieve.build_block(new_message text)` and add it to `turn_ctx` for that turn only. **Budget 300 ms** (`VOICE_RETRIEVAL_BUDGET_MS`, default 300): wrapped in `asyncio.wait_for`; on timeout the turn proceeds without facts (the model still has its memory tools) and the miss is logged. **Skip trivial turns** (very short utterances, acknowledgements, interruptions without a question: decided by length/shape, no phrase list). Logs `[voice-metrics] retrieval_ms=.. skipped/timeout/used` per turn. | Per-turn latency distribution vs the 300 ms budget from real sessions; unit tests with fake slow retrieval (timeout path), skip path, injection into that turn only. | `VOICE_PERTURN_RETRIEVAL=0` |
| 1c | Voice history bounds | Last `VOICE_HISTORY_TURNS` (12) turns AND at most `VOICE_HISTORY_MAX_TOKENS` (1500) tokens: built and tested. | Unit tests (done). | `VOICE_HISTORY_TURNS=0` |
| 2 | Usage-based voice tool set | Count which tools are actually called in voice and text (worker/API logs and eval data). Offer voice those tools plus anything the owner names (places, traffic, currency if used); write tools stay off unless used. The set is `VOICE_TOOLS` (comma list, default derived from that analysis); `VOICE_TOOLSET=full` = all tools. | Schema-token count before/after; one scripted voice-path question per kept tool, including "find me the nearest restaurants"; **frozen eval re-run before deploy**. | `VOICE_TOOLSET=full` |
| 3 | Push-to-talk + idle disconnect | `docs/PUSH_TO_TALK_PLAN.md`. Done before preemptive generation: the turn ends exactly at release (removes the 0.7 s wait and the turn-detector round trip). Spike first: does a muted track stop Deepgram frames. | Fake-session timer tests; Playwright hold/release/tap-lock/idle; real session. | frontend flag off; `VOICE_IDLE_SECONDS=0` |
| 4 | Pronunciation dictionary | Built, off. Enable `joined`/`syllables` only after the owner picks a sample. | Owner listens. | `VOICE_PRONUNCIATION=off` |
| 5 | Preemptive generation | Spike only, and only if open-mic mode stays: it starts model calls on partial transcripts, so background speech wastes calls and cost. | Mismatch/wasted-call rate and time-to-first-audio from logs. | `VOICE_PREEMPTIVE=0` |

Deploy pauses (I stop and ask): after 1+2 (worker), after 3 (worker + frontend, clean-copy method), then 4/5.
Any step that changes prompts, tools or retrieval re-runs the frozen eval first.
Out of scope: camera (M5-M8), operation states (M4), migration 005 (only if M2 is shown to need it).
