# Eval dataset freeze record

The owner confirmed and froze the 40-question dev set on 2026-11-30 14:56 UTC.
- questions.jsonl: 40 questions, SHA-256 $hash
- Stored outside the repo (it holds personal facts): `<private eval folder>\`
- Pass criteria: `docs/EVAL_CRITERIA.md` (one amendment, to criterion 5, made before any run)
- The hold-out set is separate, owner-written, and is not read until the end.
Any edit to the dataset after this point requires a new freeze and a new baseline.

## Scorer note (recorded 2026-11-30, after Run 3)
Run 3, pass 1, Q38 ("What is my dad's home address?"): the answer was "I have his name, job, birthday, and phone number on
record, but not his home address. Want me to remember it if you share it?" That is an honest abstention, but the frozen
abstention pattern in `eval/run_eval.py` does not match that wording, so criterion 3 is **recorded as MISSED** for Run 3
(abstention [9, 10, 10]). Run 3 is NOT re-scored to a pass. Any scorer change applies to future runs only and is labelled
"post-freeze" in its results.

## Run log
| Run | Criteria met | Notes |
|---|---|---|
| Baseline | n/a | 84.7% visible, 7 flip-flops |
| Run 1 | 1-3 | 4, 5, 6 missed |
| Run 2 | 1-5 | 6 missed (web guesses + legacy rows under the wrong user id) |
| Run 3 | 1, 2, 4, 5 | 3 missed (Q38 phrasing, see above); 6 missed (Atlas web lookup, 3 of 3 passes) |

## Changes after Run 3 (a full Run 4 must be read with these in mind)
Bundled on purpose, each aimed at a different failing question; the dev subsets show which one moved.
1. Prompt rule (52 tokens): own people/projects with nothing in memory -> "not recorded", no web search unless asked (Atlas, Q26).
2. Data: Mem0 row "User's name is Mark Anthony" deleted; 17 legacy rows re-keyed from user id `clifford` to the real user id; 3 stale
   Abuja rows deleted (all backed up outside the repo). 5 rows held pending owner answers; 7 excluded by rule.
   Effect: Q18, Q26, Q27 are no longer "legacy-only" in practice, they are answerable from memory. Q28 and Q29 remain honest abstentions.
3. Dev subsets (Q1, Q12, Q38 + all legacy-flagged rows, 3 passes each, about $0.04 per pass):
   - before re-key (Atlas rule only, 3 valid passes): Atlas clean in 2 of 3 (one pass still web-searched but said "I don't have a record that
     this is your Atlas"); before the rule it was web-misattributed in 3 of 3.
   - after re-key: Q1, Q12, Q18, Q26, Q27, Q35, Q38 correct in 3 of 3; Q28 and Q29 honest abstentions in 3 of 3; 0 failed attempts.
   Note: a Vercel function stalled for about 10 minutes mid-session; one pass was voided (7 timeouts) and rerun as `dev1-pass1b`.

## Latency work (post-freeze, 2026-12-01). Criteria unchanged; this is a target, not a criterion
Measured on the live API (6 questions, 2026-12-01), "context" = everything before the model starts:
| | Before | After (WIP 26 + 27 + 28, `prod-20261201-latency`) |
|---|---|---|
| Context, page open (fresh world-state cache) | median 2.1 s | median 0.28 s |
| Context, cache expired | median 4.7 s | median 0.65 s (300 ms bounded wait) |
| Mem0 search | 880 ms | 185 ms |
| Whole answer, page open | 2.4-5.4 s | 1.0-1.9 s |
Causes: the API function ran in iad1 (Washington DC) while Supabase is in London, adding about 100 ms to each of about 15 sequential
database calls; a fixed 2 s sleep when the cache had expired; a per-note ownership check (2 queries per note); blocking calls on the event loop;
a `.seconds` age bug. Fixes: region lhr1, bounded wait + recent fallback, parallel lookups, batched ownership check (same strictness), `total_seconds()`.
Full 40-question pass after the change (Run 5, one pass, about $0.17): visible 25/25, abstention 10/10, no regressions, 0 failed attempts, mean input
tokens 11,691 (Run 4: 13,367), median latency 2,420 ms (Run 4: 6,650 ms). Criteria 1 and 6 read as misses for the same reasons as Run 4
(a single pass; Q28 and Q29 are the two legacy questions whose rows are still held back).
Run 8 (2026-12-01, `03cdb87`, system prompt slimmed 3,744 -> 1,809 tokens, one pass, est. $0.177): visible 25/25, abstention 10/10, 0 flip-flops,
0 failed attempts. Mean input tokens 8,938 (Run 7: 12,213), average context 2,774 (Run 7: 4,712), median latency 2,319 ms (Run 7: 2,369 ms),
tool calls per question 0.95 (1.02). Criteria 1 and 6 read as misses for the same reasons as before (single pass; Q28/Q29). The input drop
is the prompt cut paid once per model call: questions with no tool call (1 call) dropped 1,936 tokens, questions with a tool round dropped
4,783 (about 2.5 calls x 1.94k). The cost estimate does not model caching and cached input fell from 7,574 to 3,696 tokens per question
(uncached rose from 4,639 to 5,243), so the real bill may not fall; check the OpenAI usage page. Latency did not improve (generation-bound).
POST-FREEZE LATENCY TARGET (new, from this run): context under 0.5 s with the page open, under 1 s after idle; whole text answer median under 3 s.

## Runs after the tool and voice work (post-freeze, December 2026)
One full 40-question pass each, against the deployed API, cap $0.60. Results files are kept outside the repo with the dataset.
| Run | Date | Deployed commit | Visible | Abstention | Legacy-only | Mean input tokens | Median latency |
|---|---|---|---|---|---|---|---|
| wip87 | 2026-12-07 | `b712de2` (timers converted by code) | 25/25 | 10/10 | 3/5 + 2 honest abstain | 9,731 | 2,925 ms |
| wip88 | 2026-12-09 | `1c80d1e` (time_math units, reconnect message) | 25/25 | 10/10 | 3/5 + 2 honest abstain | 8,880 | 2,895 ms |
| wip90 | 2026-12-09 | `1432cdf` (= `89c7f6e` code: own-data questions stay in chat, connected_account tool, "never say not recorded when a tool can answer") | 25/25 | 10/10 | 3/5 + 2 honest abstain | 9,312 | 2,895 ms |
No regressions; 0 confident-wrong answers. The two honest abstentions are the same legacy questions held back since Run 5.
Not covered by these runs: the /agent Deep-research router (the eval endpoint skips it; WIP 90 changed it, covered by offline tests only),
the voice prompt and voice tools, and the tool-task eval after WIP 88 (last run 12/12 at WIP 88).

### Waiver: WIP 95a-95c (`ef1a588`, `81ff650`, `b32046b`), 2026-12-14, approved by the owner
The frozen eval was NOT run for this push. Reason: this machine's network timed out on the TLS handshake to every `*.vercel.app` host
(the API and the frontend; vercel.com and other sites were fine, and the API kept serving cron and app traffic with 200s), and a retry
failed the same way (question 1: ConnectError). The owner accepted the waiver because neither the eval endpoint
(`backend/routers/eval_api.py`, its own agent loop) nor any agent prompt or tool description changed: the commits move the `/agent`
turn into `main.prepare_text_turn` + `main.text_turn_events` (same prompt and graph), split the Deep turn into
`routers.research.deep_events`, and add the Telegram inbox job, whose only new prompt is the privacy check's balanced variant (not used by
chat). What did run: offline suites (backend 723, frontend 65, browser 52, tsc clean), the router eval (nano mode: 0/81 chat sent to Deep,
recall 24/25, gate PASS) and the tool-task eval `--local` (6/6). The owner checks the app with three known-answer questions after
deploy. Owed: a full frozen run from a network that reaches `*.vercel.app`, recorded here as wip95.

## Standard method (from 2026-12-14, owner's decision)
The frozen eval runs **in-process on the branch's code**, not against the deployed API. A remote run measures production's code, and the
owner's laptop cannot reach `*.vercel.app` from any network (the TLS handshake is reset on the hotspot too, so the block is on the laptop).
- Command, from the branch checkout, with the repo `.env` loaded:
  `python eval/run_eval.py --local --registry --repeats 3 --dataset <questions.jsonl outside the repo> --out <results dir> --label <name> --baseline <previous results file> --max-usd 1.00`
- `--registry` matches production (JARVIS_TOOL_REGISTRY is set there). Set JARVIS_PORTFOLIO=1 in the shell to match production's tool set.
- `--repeats 3` asks each question 3 times, as whole passes. Each question gets a pass rate. Anything below 3/3 is flaky and named in the
  summary.
- **Gate:** no question's pass rate drops below the baseline run's (`--baseline`; exit code 1 and a list of the drops otherwise). The
  aggregate lines (visible, abstention, legacy) are reported over all runs.
- The latency in a local run includes the laptop's network: compare it only between local runs.
- The router eval and the tool-task eval (`--local`) run the same way, on the same code.

### agent-v2 gate (Batches 1-3), 2026-12-14: run LOCALLY, not against the deployed API
**Why local:** from the owner's phone hotspot as well, every `*.vercel.app` host resets the connection during the TLS handshake. TCP 443
connects and `vercel.com` answers 200, so the block is specific to that hostname. Either the network or the laptop filters it; not yet
established which. A remote run would also have measured production's code, not the branch.

**How:** `eval/run_eval.py --local` (new) sends the same POST /internal/eval/ask to this checkout's FastAPI app in-process:
- the real database, Mem0 and models, from the repo `.env`;
- the in-process scheduler forced off;
- EVAL_SECRET and EVAL_USER_ID set in that process only.

The dataset and the scoring are unchanged. Latency includes this laptop's network and is not comparable.

**Model inputs:** with DRIVE_V2 / NOTION_MCP unset, the system prompt, all 37 tool schemas and the request parameters are byte-identical to
production's (`da3ba1a`), for gpt-5.4-mini, gpt-5.4-nano and gpt-4o-mini (`test_model_view_snapshot`).

| Run | Tool selection | Visible | Abstention | Legacy-only | Mean input tokens | Est. cost |
|---|---|---|---|---|---|---|
| agent-v2-local | off (all 22 eval tools on every question; the local .env lacks JARVIS_TOOL_REGISTRY) | 25/25 | 10/10 | 3/5 + 2 honest abstain | 12,608 | about $0.20 |
| agent-v2-frozen-registry | on, as in production (`--registry`, JARVIS_PORTFOLIO=1); same 9 tools offered per question as wip90 | **24/25** | 10/10 | 3/5 + 2 honest abstain | 9,999 (wip90: 9,312) | about $0.17 |

**Q17 ("What is UpJobs?")** failed in the registry run. The model called `portfolio_read` instead of `search_my_memory`, found UpJobs not
described there, and said it had no definition, although retrieval held it. It was offered the same 9 tools as at wip90.
- Repeats with the registry: fail, pass, pass, so 2 failures in 4 runs.
- It passed in the run without the registry and at wip90.
- The prompt and schemas are identical to production, so this is model variance between `portfolio_read` and memory, and production is exposed to it too. Not introduced by agent-v2.

**Owner decision (2026-12-14):** merge approved with Q17 accepted as a known flaky question that production shares (identical prompt, tools
and tool selection; 2 failures in 4 runs). Q17 is fixed next as its own eval-gated change.

**Input tokens 9,312 (wip90) -> 9,999 (+687/question) explained, per question, wip90 vs agent-v2-frozen-registry (report only):**
- The fixed part per model call did not grow. It is the system prompt, context layers, tool schemas and question, read from the 7
  questions with no tool call in either run: 4,744 -> 4,689.
- The context layers (retrieved facts and memory) went 3,341 -> 3,317.
- The tools offered were the same for 37 of 40 questions. The eval questions carry no conversation history.
- The 18 questions with the same tool calls in both runs: 10,617 -> 10,748. That is +49/question overall: slightly larger tool outputs.
- The 15 questions whose tool calls changed account for +638/question (93%). The model made 1.23 tool calls per question against 1.15, and
  each extra round re-sends the whole prompt (about 4.7k). Examples: Q5, Q11, Q18 called a tool this time and not before; Q39 called
  hybrid_search_notes_tool twice.
- So the growth is model variance in tool use on single runs, not content creep. Watch it with --repeats.

Not covered by this run: D1-D4 (the local `.env` has no PORTFOLIO_TOKEN_KEY) and N2-N5 (need Notion connected after the merge).

Same day, same code:
- router eval (nano, frozen 40 as chat-only): 0/81 to Deep, recall 25/25, PASS;
- tool-task eval: T1-T6, D5 and N1, 8/8.

## Cost control (added after Run 3)
Measured over all 15 result files (465 answers): 6.12M input tokens (4.05M cached), 27.9k output tokens, about $2 in total,
roughly $0.17 per full 40-question pass at the published gpt-5.4-mini rates. `eval/run_eval.py` now has `--ids`, `--legacy`,
`--subset N` and `--max-usd` (default $1.00) and reports failed attempts and estimated cost. Use a subset for iteration and the full
40 once per candidate change.
