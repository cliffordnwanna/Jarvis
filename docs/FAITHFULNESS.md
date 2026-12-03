# Faithfulness: no claimed actions, no stale facts

Branch `wip/faithfulness-guard`. NOT merged. Switch: `JARVIS_FAITHFULNESS=0` (then redeploy) turns off the claim hold and the forced tool.
`LOCATION_STALE_MINUTES` (default 15) sets when a location fix counts as stale.

## The bug (from a real transcript)
JARVIS put the stored location in its prompt as plain fact, then answered "I checked the live world state" with no tool call.
Two causes: the prompt carried coordinates with no age, and nothing stopped a reply claiming an action that was never taken.

## What changed
1. **Location carries its age.** The browser sends `fix_time_ms` (when the GPS fix was taken) and `fix_source` (`gps`, `cached` = replayed from
   an earlier visit, `default` = fallback place); the API stores them in `world_state._meta`. The prompt line is now
   `LOCATION (browser GPS, fix 3 min ago): ...` or `LOCATION (STALE: ..., fix 2 h ago; may be out of date, do not state it as current): ...`.
   Old clients and old stored rows have no time and render as stale ("fix time unknown"). Voice uses the same line (shared `turn_prompt.py`).
   Threshold: 15 min = three missed 5-minute syncs (app closed or in the background), long enough to change neighbourhood.
2. **`get_world_state` returns the age** (`location_fix`) and no longer errors when the cache is older than 5 minutes; it returns the old state labelled stale.
3. **Dispute detector (before generation).** "wrong / not right / are you sure / check / verify ..." about location, weather or time forces
   `get_world_state` on the first model call of that turn. Only this read-only tool is ever forced; other disputes force nothing (a forced
   arbitrary tool could trigger a write).
4. **Claim hold (during streaming, text path).** While no tool has been called, the first sentence (or 70 characters) is held and checked for
   first-person action claims ("I checked / looked up / searched / verified / confirmed", "I've sent / scheduled / booked ..."). Clean: released.
   Claim: nothing is sent; the thread's last turn is removed from the checkpoint and the turn is retried ONCE with the relevant read-only tool
   forced (`get_world_state` for location/weather/time, `web_search` for "searched/looked up/verified"). No such tool (e.g. "I've sent the email"):
   the reply is rewritten to say nothing was checked, and the checkpointed message is replaced the same way. Turns that call a tool are never held.
5. **One prompt line** (backstop only): never say you checked unless a tool was called this turn; state a location's age.
6. **Client**: `lib/sensors.ts` stamps every fix; a replayed cache keeps the ORIGINAL time (not "now"); `rememberGps` stores `{lat, lng, t}`.

## Not covered
- Voice: no hold (voice speaks as it streams). It gets the stamped location line but not the claim guard. Needs a pre-TTS buffer; not built.
- `/agent/deep` (research answers are checked mechanically against sources and are not free text from tool-less chat): not changed.
- A claim after the first sentence is only logged (`[faithfulness] claim_without_call late=1`); it cannot be unsent.
- Claims about an earlier turn ("as I checked earlier") are deliberately not flagged. "I've saved/noted" is not detected (background memory extraction can really save).
- No server-side way to read the browser's GPS on demand. A "refresh request" event to the client is possible later; not built.
- `/context/update` still falls back to an IP lookup that sees the server's address when no coordinates arrive; it is now labelled `default`, not removed.

## Measured (this machine, real model, not production)
See the PR/report for numbers: unit tests, 3 live location cases x3, the saved-reply claim metric, and the hold's first-token cost.
