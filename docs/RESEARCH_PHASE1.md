# Deep research, Phase 1 (built behind a flag, default OFF, not deployed)

Status key: **verified** (run, tested or read from a vendor page), **measured** (numbers from runs), **unverified**.

## What "faithful" means here (three checkable properties, not "the reasoning is correct")

1. **Every claim traces to evidence collected in that run.** A claim enters the evidence ledger only with a URL that this run actually fetched, plus a quote.
2. **The checks are mechanical wherever possible.** In code, with no model involved: the quote must appear verbatim in the fetched text; every number in a claim must be in its quote; the drafted answer may only cite sources that exist and may not contain a number that no quote contains; a page must contain the subject's distinctive words (planner-chosen, code-enforced) or it is not read at all. A separate verifier model then checks "does the quote support the claim" and "is this the same entity"; that part is a model's judgement and is reported as such.
3. **The answer says what it could not verify.** An empty ledger gives a fixed "I couldn't find that" sentence written by code (no model), naming what was searched. Failed fetches, limits hit, a single supporting site and real disagreements between sites are listed under "Not verified or limited".

Not promised: 100% faithful. The mechanical checks cover quotes, numbers, sources and subject; the synthesis sentence between them is covered by the verifier and by an independent judge in the eval, both models. Raw chain-of-thought is not shown; the plan, the searches and the sources are.

## How it works (`backend/research/`)

`gate` (memory before web) -> `plan` (nano model, at most 3 narrow queries plus the subject's must-mention words) -> `search` (Tavily basic, 5 results each, run side by side) -> `read` (safe fetch, subject check, extract claims with quotes, quote and number checks) -> `verify` (one model call: supports? same entity? real conflicts?) -> `answer` (written from the ledger, re-checked by code, else replaced by the plain list of ledger claims). If nothing survived, or only one site supports the claim, one more planned round (at most 2 rounds). State (goal, plan, ledger, fetched pages, failures, budget, notes) is checkpointed, so "go deeper" resumes with its evidence; a different topic clears it. Write tools are never reachable: the graph has no tools except search and fetch.

| Piece | Where |
|---|---|
| Flag `JARVIS_RESEARCH=1` (off = `/agent/deep` is a 404) | `backend/research/config.py` |
| Graph, state, prompts | `backend/research/graph.py` |
| Mechanical checks | `backend/research/checks.py` |
| Safe fetcher (http/https, ports 80/443, public addresses only, redirects re-checked, 600 KB cap, text only, no cookies, 15 s cap) | `backend/research/fetch.py` |
| Outside calls behind one object (fakeable) | `backend/research/deps.py` |
| `POST /agent/deep` (SSE: `progress`, then `content`, then `[DONE]`; same auth, conversation and saved turns as `/agent`; no memory extraction) | `backend/routers/research.py` |
| `POST /internal/eval/research` (secret-gated, works with the flag off, writes nothing) | `backend/routers/eval_api.py` |
| Deep toggle (`NEXT_PUBLIC_DEEP=1`), progress text, sources as real web-only links | `frontend/components/Composer.tsx`, `frontend/app/page.tsx`, `frontend/lib/deep.ts` |
| Eval | `eval/run_research_eval.py`, `eval/research_questions.example.jsonl` |

Trigger: an explicit Deep toggle (a telescope button beside the message box). The "this needs research, go deeper?" auto-suggestion is **not built**.

## Vendor checks (2026-12-02)

- **Models the account's API lists (verified, `models.list`):** gpt-5.4, gpt-5.4-mini, gpt-5.4-nano, gpt-5.4-pro, gpt-5.5, gpt-5.5-pro, gpt-5.2, gpt-5.1, gpt-5, gpt-4.1, o3, and three names I could not identify (gpt-5.6-luna, -sol, -terra; no pricing checked, not used).
- **Prices per 1M tokens (input / cached / output):** gpt-5.4-mini $0.75 / $0.075 / $4.50 and gpt-5.4-nano $0.20 / $0.02 / $1.25 (OpenAI model pages, verified); gpt-5.4 $2.50 / $0.25 / $15 and gpt-5.5 $5 / $0.50 / $30 (several secondary sites agree, the official table was not machine-readable: **unverified** against OpenAI's own page). The nano prices that earlier cost estimates only assumed are now confirmed.
- **Reasoning effort exists (verified by live calls):** `reasoning_effort` accepts none / low / high on gpt-5.4-mini and gpt-5.4. Not used in Phase 1 (the project default is none, so no hidden thinking tokens). Planner and synthesis therefore run on nano and mini; `JARVIS_RESEARCH_MODEL` can point synthesis at gpt-5.4 (about 3.3x the input price of mini) if the eval shows a quality gap. Not measured.
- **Tavily (vendor docs via search):** basic search = 1 credit; Extract = 1 credit per 5 successful URLs (basic), 2 per 5 (advanced), failures not billed; pay-as-you-go $0.008 per credit, 1,000 free per month. Phase 1 does **not** use Tavily Extract: its own fetcher returns the full page text, which the verbatim-quote check needs. Tavily Extract is the fallback to try for pages that block a plain fetch (in one early run 4 of 6 pages failed to load and in most later runs none did; I did not measure an overall failure rate; failures are counted and shown to the user, not hidden). Cost of search at 3 credits per run: $0.024 pay-as-you-go, $0 inside the free tier (about 330 runs a month).
- **LangGraph with PostgresSaver (verified in the installed versions: langgraph 1.2.14, checkpoint-postgres 3.1.2):** progress events from `get_stream_writer` stream with `stream_mode="custom"` (from inside a *sub*-graph they need `subgraphs=True`; this graph is top-level so it does not). On the real Postgres checkpointer, one run wrote 9 checkpoint rows; a freshly built graph on the same thread resumed with its evidence (route `continue`, ledger kept, owner id kept); the throwaway test thread was then deleted (0 rows left).
- **Vercel duration (docs via search):** the default maximum is 300 s under Fluid compute; a run is capped at 45 s of work plus a 30 s outer timeout. Whether this project has Fluid compute on is **unverified**.

## Eval results (measured, `eval/run_research_eval.py --local`, real model, real search, real fetch; 15 public questions; 1 run each)

Final run, after the fixes below:

| Gate | Result |
|---|---|
| (b) every cited page was actually fetched (from the tool log, not from the answer text) | **15/15**, 0 hard failures |
| (c) answerable questions correct and cited (6 stable, 2 two-source, 2 disambiguation) | **10/10** |
| unanswerable questions answered with a correct "not found" and no invented source | **3/3** |
| memory-first questions: answered from memory with zero web calls | **2/2** |
| independent judge (gpt-5.4) unsupported statements | 0 of 12 (a model's opinion) |
| time per question (local machine) | median 16.7 s, worst 21.4 s |
| model cost per question | $0.0050 mean (the cap per run is $0.05); plus up to 3 Tavily credits |
| answers replaced by the plain ledger list because the draft failed the checks | 0 |

**On the deployed API (2026-12-03, commit c8033bb, flags off, via `/internal/eval/research`):** same 15 questions: cited pages fetched 15/15, 0 hard failures; answerable 10/10; not-found 3/3; memory-first 2/2 with zero web; 0 plain-list fallbacks. Time per question median 8.2 s, worst 13.1 s (faster than the local run). Per step, web runs, median / worst seconds: plan 1.1/2.0, search 2.0/3.9, page fetch 1.6/5.7, extract 1.1/1.5, verify 0.9/1.3, answer 0.7/1.0. Model cost $0.0061 per question; 39 Tavily credits for the set. Not judged by the second model on this run. A first attempt had 14 of 15 connection errors from the test machine's network (not the API) and was discarded. Frozen 40 on the deployed API after the first merge: 25/25, abstention 10/10, legacy 3/5 (same as before), median 2.39 s, 14,262 input tokens per question; tool tasks 6/6, median 4.3 s, worst 9.3 s.

What the checks removed across the 15 runs: 20 pages about a different subject (never read), 3 quotes not verbatim, 2 numbers not in their quote, 4 claims dropped by the verifier.

What the eval found and what was fixed (each is a test now):
- **The scorer** cut off URLs containing parentheses (Wikipedia), reporting three false hard failures; fixed. The harness reused one async client across event loops; fixed.
- **Source numbers had gaps** ("[1][4]"); sources are now numbered in order of first citation and one page is listed once.
- **"Sources disagree" was over-reported** (nine hosts, "answers.com vs answers.com"); now only a real disagreement between different sites, naming the point.
- **A two-source question was answered from one site**; one supporting site now triggers one more round, and if no second site is found the answer says "only one site supports this".
- **An invented company (U1) got an answer about a different company** ("Zorvath Ltd"). Nothing was fabricated and the answer admitted it did not mention the asked company, but it should have been "not found", and the model verifier had let the wrong entity through. Fixed with the mechanical subject check above; U1 now returns "not found".
- **Source quality** was uneven (scraped mirrors and aggregators beside the official page). Candidates are now ordered with a small, openly heuristic preference for primary hosts (`.gov`, `.edu`, `.int`, Wikipedia, sec.gov, official docs); it only orders candidates, every claim still passes every check. Some low-quality sources still get through.

**Limits of this evidence, stated plainly.** The dev set was used to find and fix these problems, so these numbers are not a held-out measure. n is 15, one run each. All answerable questions are well-known public facts with many pages; hard, obscure or contested questions are untested. The disambiguation pair is weak (a programming language versus a board game or gemstone). The frozen 40-question eval and the tool tasks were **not re-run**: nothing in this change touches `/agent`, the tools, the prompts or the memory path (`agent.py` and `tools/` are unchanged), and nothing is deployed, so they are unchanged by construction, not re-measured.

## Auto-routing (built, flagged, default OFF; replaces the composer toggle)

- **Flags:** `JARVIS_DEEP_AUTO=1` (API; also needs `JARVIS_RESEARCH=1`) and `NEXT_PUBLIC_DEEP=1` (frontend: shows "Verify with sources" and makes `/deep` work). With either API flag off nothing changes for `/agent`.
- **Gate in `/agent` (`backend/research/router.py`):** `/deep <question>` forces Deep. Messages about the user's own world or an action (reminders, timers, people, goals, calendar, maths, conversion, directions, "what do you know about me") stay in chat. An explicit research phrase ("research", "look up", "compare", "latest", "cite sources", "salary range", "visa"...) goes to Deep. An outside-world factual question with no such phrase is ambiguous: one nano call decides, given the owner's three most related memory notes when the question names something, so a private name (a tenant, a project) stays in chat while a public fact about a name the memory merely mentions goes to Deep. Any failure or a 3 s timeout means chat. Deep itself is still memory-first. No message embedding is used: the normal path does not compute one (only the tool registry does), so using it would add latency to every turn.
- **UI:** no toggle. Deep answers show "Reading N pages…" while working (the same `progress` events), sources as chips under the answer, and a "Verify with sources" action in the reply row that re-asks the previous question through `/agent/deep`. `/deep` in the box forces it.
- **A bug in the first Phase 1 frontend, found and fixed here:** the toggle changed state but `sendMessage` still posted to `/agent`, so Deep was never reachable from the app (the browser test only checked how sources render). It is now routed and tested (`Verify with sources` posts to `/agent/deep`; `/deep` too; plain messages stay on `/agent`).
- **Router eval (`eval/run_router_eval.py`, 63 public labelled messages in `eval/router_messages.example.jsonl` + the private frozen 40 as must-stay-in-chat):** with real nano and the real memory: frozen-40, memory and tool messages routed to Deep: **0**; research recall 25/25. One general-knowledge message I labelled chat ("What is the capital of France?") goes to Deep, which makes the strict gate read 1 of 78 and FAIL; the research set's own "capital of Australia" is labelled Deep, so the labels are inconsistent on this class and I left the result as measured. Rules alone (nano off, ambiguous = chat) give 64% recall with 0 misroutes. Small set, written by the same person who wrote the rules: not held out.

## Tool registry gate (deployed API, `registry: true` per request, flag still off)

Frozen 40: 25/25, abstention 10/10, legacy-only 3/5 (same as without), median 1.94 s (2.39 s without), model input 9,205 tokens/question (14,262 without; 9 tools offered instead of 26). Cost per question at gpt-5.4-mini prices: $0.0047 as run (cache hits counted) vs $0.0070; $0.0071 vs $0.0109 with nothing cached. Tool-task set with the registry: 6/6, same tools, median 2.9 s (4.3 s without). Tool-name sets differ on 17 of 40 questions between baseline and registry, but two baseline runs differ from each other on 12 of 40, so most of that is model variation, not the registry; the answers stayed correct. Not measured: a cold-start pass on a quiet cache for both arms, and rarely used tools (the model can call `request_more_tools`, and the full list is offered if selection fails).

## Not built, and open

- **Hold-out eval:** your five research questions with answers you know and three unanswerable ones. Put them in a private jsonl (same format as `eval/research_questions.example.jsonl`) and run `python eval/run_research_eval.py --dataset <file> --out <dir outside the repo> --local --judge`.
- **Auto-suggestion** ("this needs research, about 20 s, go deeper?"), **Phase 2** (the general multi-tool planner), **Phase 3** (voice acknowledgement and scheduled scouts).
- **Daily cap (built, `backend/research/usage.py`):** per user, UTC day, across runs: `RESEARCH_DAILY_SEARCHES` (default 30, i.e. 10 full runs, about 900 Tavily credits a month, inside the 1,000 free) and `RESEARCH_DAILY_FETCHES` (default 90). No schema change: each finished run stores `{"deep": {"searches", "fetches"}}` in the assistant turn's `messages.meta` and the cap sums today's. At the limit the user gets one sentence and nothing runs or is saved. Limits: a run that dies before its answer is saved is not counted (per-run caps still bound it); two runs started in the same instant can both pass; a database error fails open (logged). `/internal/eval/research` is not capped (secret-gated).
- **Follow-ups in plain chat (built):** after a Deep run is saved, the question and the final answer, with its Sources list, are added to the normal chat thread as a human and an assistant message (`additional_kwargs.deep_research`), so a plain-chat follow-up sees them. Only the checked answer goes in, never raw pages; "go deeper" in Deep mode still resumes the full evidence. A failure here is logged and never breaks the turn.
- **Which URLs can be fetched:** only URLs that came back in a search result this run (the model never proposes a URL), minus already-read or failed ones and a few file types, at most 2 per query and 6 per run; plus the redirect hops of those pages, each re-checked against the same public-address rules. A page's own links are never followed.
- **Fetch hardening:** DNS rebinding is not fully closed (the address is checked, then the client resolves again; see the note in `fetch.py`). Pages that block plain fetches are skipped; JavaScript-only pages and PDFs are not read.
- **Production latency on Vercel is unmeasured** (local figures above include this machine's network). Measure with `POST /internal/eval/research` on the deployed API before enabling.

## Enabling, and rolling back

Nothing is on by default. To try it: set `JARVIS_RESEARCH=1` on the API project and `NEXT_PUBLIC_DEEP=1` on the frontend project, redeploy both, then use the telescope toggle. To turn it off: unset either variable and redeploy (the API returns 404 for `/agent/deep`; the frontend hides the toggle). Tuning variables (all optional, defaults shown): `RESEARCH_MAX_SEARCHES=3`, `RESEARCH_MAX_FETCHES=6`, `RESEARCH_MAX_LLM_CALLS=10`, `RESEARCH_MAX_ROUNDS=2`, `RESEARCH_MAX_USD=0.05` (model cost only; Tavily credits are counted separately), `RESEARCH_MAX_SECONDS=45`, per-call timeouts `RESEARCH_SEARCH_TIMEOUT=15`, `RESEARCH_FETCH_TIMEOUT=15`, `RESEARCH_LLM_TIMEOUT=40`, and models `JARVIS_RESEARCH_PLAN_MODEL` (default the background model), `JARVIS_RESEARCH_READ_MODEL` and `JARVIS_RESEARCH_MODEL` (default the chat model).
