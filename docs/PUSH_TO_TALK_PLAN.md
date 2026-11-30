# Push-to-talk + idle disconnect: implementation plan (NOT built; awaiting approval)

## Why
- An open microphone streams every sound to speech-to-text all day, and colleagues' speech reaches the model (seen on 2026-11-30:
  background lines were saved inside the owner's turn). Speech-to-text and LiveKit agent minutes are billed per connected minute.
- The reply clock starts at the end of the user's turn. Today that is a 0.7 s silence wait plus a remote turn-detector round trip
  (one timeout was logged). A release event ends the turn immediately.

## What the installed SDK (livekit-agents 1.8.5) exposes (existence verified, behaviour NOT yet tested)
`AgentSession.commit_user_turn()`, `.clear_user_turn()`, `.interrupt()`, `.input.set_audio_enabled`, `.shutdown()`/`.aclose()`,
`TurnHandlingOptions.turn_detection`, `endpointing`, `preemptive_generation`, and an `AgentSession(user_away_timeout=...)` option.
Accepted values of `turn_detection` and what `commit_user_turn` does with an open STT stream must be confirmed by a spike before coding.

## Design
### Frontend (`VoiceMode.tsx`, its own deploy via the clean-copy method)
- After connecting, the mic is muted. States: `idle` (muted) -> `talking` (hold button / Space; or tap-to-lock for accessibility) ->
  `thinking` -> `speaking`. Pressing the button while the agent speaks interrupts it.
- On release: send a reliable data message `{"type":"ptt","state":"end"}` so the worker commits the turn now.
- Visible status always shows whether the mic is live. Keyboard and touch both supported; key-repeat and lost-pointer cases handled.
- Handles a worker message `{"type":"idle_disconnect"}` by disconnecting cleanly and showing "Voice ended after 60 s without activity".
- Feature flag `NEXT_PUBLIC_VOICE_PTT` (default off) so the old open-mic behaviour is one variable away.

### Worker
- On `ptt end`: `session.commit_user_turn()` (spike first), so there is no end-of-utterance wait.
- Idle auto-disconnect: timer reset by any user turn, agent speech or ptt press. After `VOICE_IDLE_SECONDS` (default 60; 0 disables):
  publish `idle_disconnect`, then `session.aclose()` and `ctx.shutdown()` so the agent leaves the room and agent minutes stop.
  It must be paired with the frontend handler above; the worker alone would leave a silent, still-"connected" page.
- Optional: turn diarization off (see below); keep `language="en"`.

### Verification before anything is called done
1. Spike: does a muted LiveKit track stop Deepgram billing (no audio frames) or does the pipeline send silence? Measure minutes.
2. Unit tests with a fake session for the timer (resets, fires once, disabled at 0, shutdown drained).
3. Playwright with a fake media stream: hold/release, tap-lock, release outside the button, idle message.
4. Real session: confirm time-to-first-audio drops and no background speech is transcribed while muted.
5. Rollback: flag off in the frontend; worker env `VOICE_IDLE_SECONDS=0`.

## Facts gathered for this plan
- Diarization is ON (`livekit_agent.py:122`). Speaker labels are only logged, never used for a decision, and they flipped between S0 and S2 for
  the same person in one session. Deepgram lists diarization as an add-on of roughly $0.002 per minute (third-party pages agree; verify on
  deepgram.com/pricing, which lists Nova-3 monolingual streaming at $0.0048/min). Turning it off loses nothing functional; the effect on cost
  and latency should be measured, not assumed.
- LiveKit minutes: only 2 sessions (about 5.4 minutes) are visible in the logs I could capture; that is a lower bound. The exact usage against the
  1,000-minute Build cap is on the LiveKit dashboard (the CLI does not expose it).

## Not in scope here
Voice-side shared context (name, location), preemptive generation tuning, and noise cancellation (BVC) come after this and after the memory eval.
