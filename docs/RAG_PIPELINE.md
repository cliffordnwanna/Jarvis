# JARVIS retrieval pipeline: verified from the code, measured on the live API

Written 2026-12-01 after Run 8 (`03cdb87`, slim prompt). Read-only analysis: no code changed, nothing deployed. Numbers marked
**measured** come from the saved eval results (`Backups\jarvis\eval\results`, runs `run7-pass1`, `run8-pass1`, `cacheA`, `cacheB`);
numbers marked **estimate** are arithmetic on those and are not verified by a run. Token counts: tiktoken `o200k_base`.

## 1. Stages (file / function / model / parameters)

| # | Stage | Where | Model / params | Embeddings, keywords or neither |
|---|---|---|---|---|
| 1 | Write path: fact extraction | `backend/memory/mem0_client.py` (Mem0 `add`) | `JARVIS_MEMORY_MODEL` (defaults to the chat model) extracts facts; `text-embedding-3-small`, 1536 dims, stored in pgvector table `jarvis_memories` | embeddings |
| 2 | Write path: structured | `tools/relationship_tools.py` (`add_person`, `add_note_for_person`), `memory/memory_files.py` | notes embedded with `text-embedding-3-small` | embeddings (notes), none (memory files) |
| 3 | Query | `main.build_turn_system_prompt` | the raw user turn, no rewriting, no history used | none |
| 4 | Trigger for people lookup | `memory/preretrieve.py` `relations_in` (hardcoded `RELATION_WORDS`) or `_names_mentioned` (database name match) | none | keywords / string match |
| 5 | Mem0 search | `mem0_client.search_deduped` via `preretrieve._mem0` | query embedded with `text-embedding-3-small`, pgvector similarity (metric is Mem0's default, not set in this repo), fetches `top_k*3 = 24`, de-duplicates by normalised text, keeps **8**. **No score threshold, no reranker** | embeddings |
| 6 | People / notes search | `relationship_tools.hybrid_search_notes` -> Supabase RPC | query embedded (`text-embedding-3-small`), RPC combines **semantic 0.7 + keyword 0.3**, `match_count` 5 (8 in pre-retrieval). Person resolved first by string score (exact 100 / 80 / 70). **No threshold, no reranker, no RRF** | embeddings + keywords |
| 7 | Formatting | `preretrieve.format_block` | facts labelled by relationship, other people's facts fenced under "OTHER PEOPLE" | neither |
| 8 | Context assembly | `context/builder.build_context`, budget 6,000 tokens | layers in order: instructions (`BASE_SYSTEM_PROMPT`, required), profile, world state, goals, memory (stage 7), memory index, summary, recent turns | neither |
| 9 | Tool selection | `agent.build_graph` -> `create_react_agent(tools=ALL_TOOLS)` | **all 24 tool schemas are sent on every model call** (eval endpoint: 13, writes excluded). The model chooses; no retrieval over tools | neither (the LLM reads every schema) |
| 10 | Generation | `agent.py`, `ChatOpenAI(model=CHAT_MODEL, streaming=True, max_tokens=2048)` | `gpt-5.4-mini` | n/a |
| 11 | History | LangGraph checkpointer replays the **entire thread** from Postgres (`main.py` comment); `prepare_messages()` summarisation exists but is **unused** by `/agent` | none | **no history budget** |
| 12 | Abstention | prompt rule only ("not recorded" after both sources empty) | no code-level check | neither |

## 2. Measured token ledger

Per model call, production (24 tools): base prompt **1,809** + other context layers about **965** (profile, world, goals, memory block, index; the
eval average context is 2,774 in total) + tool schemas **5,162** = about **7,900 input tokens per call before history**. The eval path offers
13 tools (**2,643** tokens), so **the eval under-reports production input by about 2.5k tokens per call**. Production schema weight is the largest
single item, ahead of the prompt.

Run 8 by number of tool rounds (**measured**, 40 questions; the eval has no history):

| Tool calls in the question | Questions | Mean input tokens | Cached | Context (system prompt) | Output | Median latency |
|---|---|---|---|---|---|---|
| 0 | 14 | 4,971 | 0 | 2,870 | 18 | 1,356 ms |
| 1 | 16 | 9,823 | 4,712 | 2,690 | 49 | 2,319 ms |
| 2+ | 10 | 13,079 | 7,245 | 2,778 | 81 | 3,110 ms |

Reading it: **every tool round costs one full prompt (about 5k in the eval, about 8k in production) and about 1 second.** 26 of 40 questions made at
least one tool call; of the 26 calls' tool names, `search_my_memory` 16, `read_memory_file_tool` 12, `hybrid_search_notes_tool` 8 (a question can use
more than one). Most rounds are lookups that pre-retrieval was meant to make unnecessary, or memory-file reads the prompt requires for current-state
questions. Run 7 -> Run 8: the 1,936-token prompt cut is paid once per call (0-tool questions dropped exactly 1,936; tool questions dropped 4,783).

## 3. Cache analysis (measured)

Test: the same 10 questions (ids 1-10) twice, back to back, labels `cacheA` / `cacheB`.

| Pass | Input / question | Cached / question | Hit rate | Median latency |
|---|---|---|---|---|
| A | 5,550 | 461 | 8% | 1,497 ms |
| B (identical requests) | 6,062 | 3,878 | 64% | 1,304 ms |

Per question, pass B: ids 5-9 (no tool calls) cached 4,864 of about 5,000 tokens, i.e. **an identical request is about 97% cached**, so the
prefix is stable and the cache works. But ids 1-3 were **not** cached in pass B even though they had just run, and in pass A **no first call hit the
cache on the static prefix** (tools ~2.6k + base 1.8k = ~4.4k tokens, above the 1,024 minimum) although the base prompt is first in the system message.
So cross-question prefix reuse was not observed. Only the second and later calls inside one question (which share everything) hit reliably
(e.g. id 4: 3 calls, 4,608 cached).

**What this does and does not show.** The cache is not broken, and a cold cache explains part of the Run 8 drop (Run 8 ran after a deploy;
cached/question fell 7,574 -> 3,696). It does not prove the static prefix is being shared across questions: that is **unresolved**, with two candidates
(requests routed to different cache hosts, or something dynamic ahead of the cacheable block). Cheapest next test: send the same question with only the
user turn changed, twice, 10 s apart, and read `cached`.

Where dynamic text sits today: tools (static) -> system message = base (static) + profile + **world state with the clock to the minute** + goals +
**retrieved facts** + memory index -> checkpointed history -> new user turn. Consequence in production: because the dynamic system message comes
**before** history, the minute-level clock and the retrieved facts change the prefix every turn, so **none of the history is ever cacheable**.
Recommended order: tools, base prompt (one static system message), then history, then **one late context message** (time, world, retrieved facts) just
before the user turn. That keeps tools + prompt + history cacheable. Cost note: cached input is $0.075 per million against $0.75 (a tenth), so up to
about 7k static tokens per call is worth about $0.005 per call if reliably cached (estimate).

### 3a. Follow-up measurements (2026-12-01, measured)

**Cross-question cache test** (4 no-tool questions, original then the same question with only the user turn changed, 10 s later, live API):
cached tokens on the first call 0, 0, 0, 0; on the second call 0, 0, **4,864 of 5,011**, 0. One hit in four. The hit proves the prefix is stable
(base prompt, world state and tools unchanged, only the user turn differs), so a mis-ordered static prefix is **not** why hits are rare: the cache is best-effort
and sparse traffic (a few requests per minute) rarely lands on the same cache host. Consequence: **reordering the prefix is not worth doing for the
single-turn path**; it only matters for making history cacheable. Untested cheap lever: OpenAI's `prompt_cache_key` request parameter (routes requests
with the same key to the same cache). Expect the real bill to track uncached tokens, so token cuts are worth more than cache tuning.

**Real thread length** (read-only, 43 threads, 442 messages; no content read). Stored messages: median thread 65 tokens, p90 1,325, max 3,345; mean
31 tokens per message. The checkpointer also holds tool outputs, so the latest checkpoint per thread is larger (40 threads, estimated from stored bytes at
3.5 bytes per token, so rough): median about 850 tokens, p90 about 3,250, **one thread about 26,500**, 5 threads over 3k, 1 over 10k, none over 30k.
**History is small for nearly every real thread today**, so a history budget saves little on average and is insurance against the one long
thread. This lowers its priority below the tool-registry fix.

**Correction and breakdown of the replayed history** (read-only; the latest checkpoint of each of the 40 threads decoded and counted by message type;
no content printed). The byte-based estimate above overstated it. Measured: **median 142 tokens per thread, maximum 9,065, 31,563 tokens in all**.
By type: **tool outputs 21,967 (70%)**, assistant text 7,792 (25%), user text 1,804 (6%), plus 9,748 tokens of tool-call arguments on assistant
messages. So the replayed bulk is old tool results (memory-file dumps, note searches), as suspected, but in absolute terms it is small today:
a typical thread replays about 150 tokens, one replays about 9k. Fix 4 (stub old tool outputs) is correct in direction and low in payoff right now.
**Duplication check:** the "recent turns" context layer is not a second copy of the text history. `ownership.voice_turns_missing_from_text` returns
only voice-origin turns after the last text assistant turn, i.e. exactly what the text checkpoint lacks. No duplication on text-only threads.

**Production-shaped ledger (measured 2026-12-01 on `3c7ccce`, live API, `--shape production`: all 24 tool schemas, writes stubbed).**
Full 40-question pass: visible 25/25, abstention 10/10 (the write stubs and the extra tools did not change accuracy). Mean input **11,716** tokens
per question (13-tool eval: 8,938), median latency **2,626 ms** (2,319), 0.85 tool calls per question, estimated cost $0.235 (0.177).
By tool rounds: 0 tools 6,758 input / 1,720 ms (17 questions); 1 tool 13,339 / 2,878 ms (14); 2+ tools 18,560 / 3,895 ms (9).
**Correction to section 2:** the 24 tool schemas cost about **3,900 tokens** as the API actually counts them (6,758 minus the 2,775 context
minus about 80 for the message), not 5,162; the 5,162 was a JSON-dump count that overstates it by about a third. The 13-tool set costs about 2,100.
So a top-k registry saves about **2.5-3k per call** (not 4k): still the biggest single item after avoiding tool rounds.
**History fixtures** (the same question, 0 / 6 / 14 / 24 generic filler turns before it; the model made 0 or 1 tool calls, so only the two no-tool
runs compare cleanly): 0 turns 6,811 input, 24 turns 7,261, i.e. about **19 tokens per plain turn**. Plain conversation turns are cheap; replayed history
only gets expensive when it carries tool outputs (section 3a: 70% of replayed text). Accuracy was unchanged (4/4 correct). Cache hits on these runs
were high (6.7k-13.7k cached), consistent with the same prefix being reused when requests arrive close together.

**Production-shaped eval mode (built and deployed in `3c7ccce`).** `POST /internal/eval/ask` accepts `"shape": "production"`: all 24 tool schemas with
the same names, descriptions and argument schemas the model sees in production (test proves the JSON is identical), and the 11 write tools replaced by
stubs that return a fixed "dry run" string, so nothing is written. History fixtures: up to 30 turns in the request. Use `eval/run_eval.py --shape production`.
It needs the API to be deployed from `main` to be usable (the endpoint is secret-guarded and off unless EVAL_SECRET is set).
**Gold labels:** candidate list for hand labelling is at `Backups\jarvis\eval\gold_candidates.md` (not in the repo: personal data). Labelling is the owner's;
nothing is auto-matched.

## 4. Retrieval eval design (replaces the keyword proxy)

Current proxy (**measured**, 25 visible questions, Run 8): Mem0's top 8 contains an answer keyword for 23 (92%), MRR 0.81, context precision 0.67.
It is a keyword match, not a relevance judgement, and it only looks at Mem0 (not notes or memory files).

Design:
1. Add `gold` to each visible question in the frozen set: ids of the Mem0 memories, note ids and memory-file lines that support the answer (labelled by
   hand once; hold-out questions get gold too).
2. Log, per question, the ids and scores of everything injected (Mem0 8, notes, memory index entry) and everything the model fetched by tool.
3. Metrics: recall@k for k = 3, 5, 8 against `gold`; MRR; context precision = injected gold / injected; **tool-redundancy rate** = tool calls whose result
   was already in the injected block; abstention questions measured separately (gold = empty; injected facts must all be flagged non-answering).
4. Run it offline from saved results: no model calls, zero cost. Gate any retrieval change on recall@8 not falling and precision rising.

## 5. Ranked fix list (all estimates; nothing here has been built)

| Rank | Fix | Estimated saving | Risk |
|---|---|---|---|
| 1 | **Remove avoidable tool rounds**: answer from the injected block when it settles the question; read the right memory file in pre-retrieval for current-state questions (the old "false authority" failure was labelling a wrongly chosen file AUTHORITATIVE, so choose by embedding, not word overlap, and label it as a candidate) | one full prompt (~8k tokens in production) and **about 1 s** per avoided round; 26/40 questions currently make one | accuracy: needs the gold eval |
| 2 | **Tool registry, top-k**: send only the 4-6 relevant schemas (retrieve by embedding over tool descriptions, always include the memory tools) | ~3.5-4k of the 5.2k tool tokens per call, about 6k per question; small latency gain (input processing) | tool missed: keep a fallback "all tools" retry |
| 3 | **Prefix order + one late context message** (section 3) and the same-question-twice test | up to ~90% off ~7k+ static tokens per call, plus cacheable history; about $0.008 per question at best | needs the cross-question cache test first |
| 4 | **History budget**: cap replayed turns (last N plus the existing summary); today unbounded, so long threads grow every call | unmeasured in the eval (no history); in production grows linearly with thread length, so likely the largest cost on old threads | losing context: keep the summary |
| 5 | **Threshold + rerank** (Mem0 score floor, optional cheap rerank of the 8 + notes) | precision 0.67 -> ~0.8: trims a third of ~300-400 fact tokens; small tokens, helps abstention safety | recall: gate on recall@8 |
| 6 | **Hybrid with RRF** instead of the fixed 0.7/0.3 weights, applied to Mem0 + notes together | accuracy only (2 of 25 answers rely on non-Mem0 sources today) | low |
| 7 | **Query rewriting for follow-ups** (nano model, only when the turn has pronouns or is short) | recall on follow-ups; +150-300 ms only on those turns | extra model call |
| 8 | Trim tool descriptions (largest: `update_memory_file_tool` 310, `find_nearby_places` 300, `create_reminder` 295) | ~600-800 tokens per call; moot if rank 2 ships | low |

Latency note: trimming tokens saved money, not time (median 2.37 s -> 2.32 s). Only **fewer model rounds** (rank 1) moves latency.

## 6. Caveats

- One pass per run; criteria 1 and 6 of the freeze remain misses for the known reasons (single pass; Q28/Q29 legacy).
- The cache test used 10 questions and one back-to-back repeat; the 8% and 64% figures carry that noise. Check the OpenAI usage page for the real bill.
- Production history and the full 24-tool set are not exercised by the eval; fixes 2 and 4 must be measured in a production-shaped run (a thread with
  history, all tools) before deciding.
