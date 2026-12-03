# Live voice (orb screen)

Status key: **verified** (run, tested, or read from vendor docs/source), **unverified** (needs a real device).

## What changed
- Tapping Live opens a full-screen orb at once (`frontend/components/VoiceOverlay.tsx`). Controls: mute and end. No "Talk to JARVIS" button, no transcript list (the last line shows as a caption; turns are still saved to the thread by the worker as before).
- **Instant connect (verified in LiveKit docs, livekit-client 2.20.0 types, livekit-agents source):** the page calls `setMicrophoneEnabled(true, undefined, { preConnectBuffer: true })` while the token is fetched and the room connects; the agent side has `pre_connect_audio=True` by default with a **3 s** timeout (`pre_connect_audio_timeout`), so speech said while the agent is still joining is sent once it joins. If a cold worker takes longer than 3 s to start, the buffered speech is discarded (scale-to-zero cold starts can exceed this: unverified).
- **Prewarm without paying (verified: `Room.prepareConnection(url, token)` exists in 2.20.0; it warms DNS/TLS and picks the edge, it does not join):** on pointer-down of the Live button the page fetches the token, loads the client and calls `prepareConnection`. The room is joined only on the tap completing. Joining is what starts agent minutes.
- **Hands-free** is the default (the worker already ran Silero VAD with barge-in; echo cancellation, noise suppression and gain control are requested from the browser). **Push-to-talk was removed (2026-12-03)**: the screen has only mute and end, the token carries no mode, the worker has no push-to-talk path. If the agent has not reported "listening" 8 s after the room connects, the screen says "Waking up…" (a Build-plan worker that scaled to zero needs 10-20 s); at 25 s it says "Couldn't start voice. Tap to retry" and logs the reason (`agent_never_joined` or `agent_not_listening`) to the browser console; a retry always starts from a fresh token. The cause of one unexplained hang on 2026-12-03 (worker asleep for 2+ minutes, dispatch created with no job) is NOT known; the logs below exist to diagnose the next one: the API logs `[voice] token minted room=...`, the worker logs `[voice-boot]` lines with phase timings, and the SDK itself logs "registered worker". `backend/tests/test_worker_startup.py` starts the worker with only its deployed secrets in CI.
- **The orb follows the agent's published state** (`lk.agent.state`): "Speaking" only while the agent says it is speaking; its size follows the real audio level.
- **60 s idle disconnect** is unchanged (the screen then offers "tap the orb to talk again").
- **Daily voice-minute cap (new, no schema change):** the worker stamps each saved voice turn with its session id and elapsed seconds (`messages.meta.voice`); `/voice/token` answers 429 with the reason once today's (UTC) minutes reach `VOICE_DAILY_MINUTES` (default 30; 0 = voice off). Limits: a session with no saved turn and the time after the last turn are not counted; a database error fails open.

## Timings
`window.__voiceTimings` (ms from the tap, or from the pointer-down when prewarmed): `tap`, `orbVisible`, `warmRoomReused`/`coldRoom`, `micOn`, `token`, `roomConnected`, `agentJoined`, `agentSpeaking`. Targets: orb < 100 ms, mic live < 1 s warm / < 2 s cold, end of speech to first audio < 1.5 s on simple turns. **No numbers yet**: they need a real phone session; paste `__voiceTimings` after one.

## Unverified / to test on the phone
- Mic permission may prompt each session in the installed iPhone app.
- Whether Deepgram bills streaming connection time during silence (the 60 s idle disconnect bounds it).
- Echo cancellation quality on speaker.
- Cold-start joins longer than the 3 s pre-connect window.

## Tools
Voice offers the same 26 tools as text (`get_voice_tools` wraps `ALL_TOOLS`); the tool registry is not used in voice.
