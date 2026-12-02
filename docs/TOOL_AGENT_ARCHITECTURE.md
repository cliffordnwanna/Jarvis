# Making the agent achieve goals with tools: architecture

Trigger: a real task ("be at work by 8:30 tomorrow, check the drive from home, tell me when to leave with a 10-minute buffer, set a reminder") was answered confidently and wrongly. Status key: **verified** (trace, code, live call or test), **measured**, **unverified**.

## What actually went wrong (verified from the saved trace, the code and the database)

The chat called the route tool once, then `create_reminder` with `2026-12-03T07:38:00`, and said "leave at 7:38 AM, I set a reminder for that time".

1. **Arithmetic in free text.** 8:30 minus 52 minutes is 7:38; the 10-minute buffer was dropped. `calculate` was never called. A model should not do clock arithmetic.
2. **The wrong question was answered.** The route tool could only say "how long from where you are, in traffic right now". It had no origin (the task said "from home") and no way to ask about tomorrow morning. A live call to TomTom shows what tomorrow looks like: about 59-64 minutes for an 08:30 arrival, not the 52 minutes of this evening. Even with perfect arithmetic the answer would have put the owner about 10 minutes late.
3. **The reminder tool was timezone-blind.** It took a bare local string with no offset. The database column is `timestamptz` with a UTC session, so `07:38` was stored as 07:38 UTC, which is 08:38 in Lagos. Every reminder created by the text agent has been an hour late for a Lagos user. (Verified: the stored row is `2026-12-03 07:38+00`, and the scheduler compares in UTC.)
4. **The agent's own wrong answer became "memory".** Mem0 extraction runs on every turn on the user's and the assistant's text. It stored "User should leave at 7:38 AM, and a reminder was set for that time" and "the drive usually takes about 52 minutes". In a later test run the model retrieved that fact and tried to create a second reminder at 07:38. This is the same defect the extraction replay measured (most facts come from assistant text, and from questions).
5. **No test could have caught any of this.** The frozen eval is memory-only.

The tool-using loop itself (call a tool, read the result, call another) works. A second run showed the real remaining gap: with correct primitives, the model still mis-sequenced once in two runs (it took the buffer off the **arrival** time, 08:20, instead of the **departure** time, 07:20).

## Principles

1. **Models decide; code computes.** The model chooses the goal and the facts. Anything with one right answer (time arithmetic, timezones, currency maths) is done by a tool.
2. **Tools are typed contracts.** Inputs are validated, naive or ambiguous values are rejected with an error the model can act on, and every result says what it is based on (live vs predicted) and states times in the user's timezone.
3. **Fixed multi-step sequences live in code.** If a goal is always route, then departure, then buffer, that sequence is a tested task tool, not something the model re-derives each time.
4. **A written value must have been computed.** State-changing tools check where their arguments came from. The model cannot write a time it did not obtain from the clock tools.
5. **Memory is written from what the user said, not from the agent's reasoning, and not from transient task output.**
6. **Behaviour is measured on tasks, mechanically.** A tool-task eval scores tool calls, arguments and numbers, not prose.

## Layers

| Layer | What | Status |
|---|---|---|
| Primitives | `time_math` (day + time + signed minute offsets, summed by code, DST-correct, result in the user's zone); route tool gains `origin` (current/home/work), `depart_at_local`, `arrive_by_local`, and returns `basis`, `departure_local`, `arrival_local`; `create_reminder` parses through the clock helpers, stores an explicit UTC instant, refuses past times, and confirms the exact local time and timezone | built, tested |
| Task tools | `plan_departure(destination, arrive_by day/time, buffer, origin)`: route for that arrival time, departure, buffer off the departure, a `say_this` sentence and `leave_by_local_iso` for the reminder | built, tested |
| Write guard | `create_reminder` (text agent) refuses a time that did not come from `time_math` / `plan_departure` in the same turn; the voice path has no turn state and is not guarded | built, tested |
| Tool-task eval | `eval/run_tool_tasks.py`: six tasks scored from the tool log (arrive-by with buffer, reminder in 90 minutes, reminder tomorrow at 9, arithmetic, timer, currency), `--repeat N`, `--local` or against the deployed endpoint | built |
| Memory write policy | part 1: user-only extraction with the previous assistant message as context and rules that ignore questions, one-off tasks and restatements | built, tested, replayed (see below); part 2, the skip-gate, held |

## Evidence so far (local runs, real model and real read tools, write tools stubbed, 2026-12-02)

- Before: the original chat gave 7:38 and an hour-late reminder (trace).
- With primitives only: arrive-by task right in 1 of 2 runs (the failure took the buffer off the arrival time).
- With `plan_departure` and the write guard: arrive-by task 4 of 4 correct (leave 07:20 for a 59-minute predicted drive; exact time and timezone stated), reminder-in-90-minutes 4 of 4, reminder-tomorrow-9am 4 of 4; the rest of the set passes in the runs made (arithmetic, timer, currency).
- One earlier failure (3 of 5) was caused by the poisoned memory above, not by the tools. It is not fixed until the memory policy changes and the four bad memories are removed.
- Latency in these local runs was 9-35 seconds per task. That includes this machine's round trips to the database and TomTom, so it is not the production figure; production latency for tool tasks is **unmeasured**.
- Unit tests: 248 backend tests pass (27 new for the clock, reminder contract, route parameters, plan, write guard).

## What is not done, in order

1. **Memory write policy, part 2 (the skip-gate): held.** Part 1 is built (below). The gate that skips whole turns is not built: it has not been checked by hand against the turns where it would skip an extraction, and the owner asked to hold it until the 20 samples are hand-checked.

### Done since: deletion, memory write policy part 1, timezone source, latency budgets (2026-12-02)

- **Deleted, with the owner's approval, exactly 5 rows** (count confirmed as 4 + 1 before deleting; backed up outside the repo first, then verified gone): the four poisoned memories (ids start 3daac90f, 4bb15764, 5e237f17, 3017a430) and the test reminder "Leave for work".
- **Memory write policy part 1 (`backend/memory/write_policy.py`, wired in `main.py`).** Extraction no longer sees this turn's assistant reply. A short user reply (60 characters or fewer) also gets the assistant's *previous* message as context, so "the Lekki one" still makes sense. Mem0's custom instructions tell the extractor to record only what the user said or confirmed, never what the assistant said or computed, never one-off task requests or questions, and nothing already stored. Voice does not run extraction today, so it is unchanged. **Rollback: set `JARVIS_MEMORY_POLICY=legacy` on the API project and redeploy** (restores the old extraction of this turn's user and assistant text with no rules; unset it to return to the new policy).
- **Replay evidence (94 real turns, chat model, about $0.35 for the first pass and $0.14 for the second; contents in `Backups\jarvis\eval\extraction_replay\policy-*.json`, outside the repo):**
  - The 7:38 case replayed as a synthetic turn: 0 facts (it produced 2 before). Four other synthetic cases behave as expected (a confirmation reply yields the fact, a stated fact is kept, a question and "ok thanks" yield nothing).
  - First wording (user-only plus "ignore task requests"): facts 107 to 91, but still 69 of 94 turns produced a "fact", mostly "User asked ..." logs and restatements of stored facts.
  - Final wording (adds "a question is not a fact" and "only new information"): facts 107 to 62; turns with a fact 69 to 48; cost per turn $0.00192 to $0.00139 (about 28% lower). 19 question-like turns still produce something, mostly restating a stored fact.
  - **Replay bias, stated plainly:** the replay compares against the memory store as it is now, which already contains facts from those same turns, so "only new information" makes the policy look like it loses facts it would have kept in production. Of the 7 non-question-looking turns where today's pipeline stored something and the policy stored nothing, two were genuine user statements (a correction of parents' names, a meeting) and both extract correctly when the store is empty; the other five were requests ("nearest petrol station", "list everything you know about me", "help me plan ...") and are correctly dropped.
  - **Not proven:** this is 94 turns of one user; near-duplicate restatements (not exact text) can still be stored, because Mem0 only de-duplicates exact text. That is what the held gate is for.
- **Timezone source.** The reminder tool's zone is now the device-reported zone in the world state (the one the prompt and the screen use; the frontend sends the browser's zone with every context update), then the saved profile timezone (a stored default of Africa/Lagos) as the fallback, then UTC with an explicit note. Before, the stored default won, which would have kept Lagos after a move. No other tool takes a naive date or time: goal and nudge writes stamp UTC server-side, and the scheduler converts per user. Searched: every `datetime`/`scheduled_at`/`timezone` use under `backend/`.
- **Latency budgets in the tool-task eval.** Each task has a provisional budget (6-15 s), enforced by default against the deployed API (a slow-but-correct run fails as "correct but slow") and not enforced for `--local`. The summary prints median and worst time. The budgets are set from the owner's expectation and must be replaced by measured numbers after the first deployed run.
2. **Existing reminders.** Past reminders created by the text agent were stored an hour late for Lagos. Only future, unsent rows matter; there is one (the test reminder). No backfill is proposed.
3. **Gate before merge.** The prompt and tool descriptions changed, so the frozen memory eval must be re-run before this reaches `main` (CLAUDE.md rule), together with the tool-task eval against the deployed endpoint. The deployed API was unreachable from this machine at the time of writing.
4. **More task tools and a general verifier.** `plan_departure` is the first task tool. Candidates from the same pattern: "remind me about X when I get to Y", recurring reminders, multi-leg trips. A general plan-then-verify step for write tools beyond reminders is the next design question; it should be driven by tool-task eval failures, not built speculatively.
5. **Voice.** The voice model gets the same tools (the tool list is shared) but not the write guard. Voice latency with extra tool rounds is unmeasured.

## Unverified

- TomTom's predicted times for future departures are from typical traffic patterns; their accuracy for Lagos is not measured. The tool says "predicted, not live" every time.
- `arriveAt` returned a departure time one minute off a round number (07:30:09) in a live call; the tool keeps that exact value.
- Token cost of the new tools on every call. Measured by JSON dump: `time_math` 415 + `plan_departure` 448 = 863 tokens, and the route and reminder schemas grew too (route 498, reminder 293). OpenAI's own count is about 25% lower than a JSON dump (earlier measurement), so roughly 650 more tokens per call for the two new tools with the registry off (26 tools). The registry's triggers offer them only for time and travel messages. The cost per question against the $0.0059 baseline is not yet re-measured.
