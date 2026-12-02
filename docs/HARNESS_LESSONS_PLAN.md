# Plan: lessons from the coding-agent harness video

Source: two video transcripts (a coding-agent harness walkthrough, a 2024 LangChain RAG tutorial), judged from transcripts only. The harness video's claims are not independently verified; each step below is decided by our own measurements. Status key: **verified** (checked against our code or docs), **measured** (our data), **unverified**.

## What applies and what does not

Applies (context engineering): old tool outputs stubbed, volatile context injected late, skills as progressive disclosure, sub-agent isolation, permission tiers backed by real enforcement. Does not apply: bash, file writes, OS sandbox profiles, rewriting the agent loop (LangGraph stays). The RAG tutorial adds two notes for later: start document chunking at about 1,000 characters with about 20% overlap when LivePortfolio/Drive/email content arrives, and similarity scores are relative, so any retrieval threshold must be calibrated on our own gold labels first.

## Order

| # | Step | Gate | Needs owner |
|---|---|---|---|
| 0 | Registry gate with a cold-cost figure; extraction replay in parallel | Pass criteria in the registry gate (25/25 visible, 10/10 abstention, same tool calls, cost and latency not worse); cold $/question reported beside cached | Flag flip after the report |
| 1 | History stubs | Frozen eval + follow-up fixtures; tail threads (max 9,065 replayed tokens) | Merge after eval |
| 2 | Late injection | Frozen eval; cached share; text and voice checked separately | Merge after eval |
| 3 | Research sub-graph with skills | 15-question research eval (smoke test, stable facts) | Builds on 0-2 |
| 4 | Google (read-only Gmail, compose links) and reminders/Telegram | per tool | Google Cloud steps |
| 5 | Gated, user-only extraction (and a model swap if the replay supports it) | Replay numbers, then a live eval | Queue/cron needs a migration approval |

Steps 1 and 2 each run the frozen eval alone, never bundled with the registry, so a regression has one cause.

## Step 0: cold cost

The eval fires questions back to back, so the provider cache stays warm. At about 30 questions a day spread out, many calls pay the uncached price. The registry also changes the tool subset per turn, and tools sit at the start of the request, so a different subset is a different prefix: it can lose cache discount while saving tokens. The gate therefore reports, per question, tokens and dollars **cached as measured** and **cold** (all input at the uncached price). Longer cache retention (`prompt_cache_retention`) for gpt-5.4-mini: **unverified**, check OpenAI's docs before relying on it.

TTFT (time to first token): the chat stream already logs `[timing] agent first_text_ms=... before_model_ms=...` (backend/main.py). It is not in the eval endpoint, which does not stream. Read it from the API logs for real chat requests; add it to the gate report from there.

## Step 1: history stubs

- In the prompt callable, not the checkpoint: the stored history is untouched, only what is sent changes.
- Stub only large outputs of tool results older than the current turn (over about 500 characters): `[tool output omitted: <tool>, <n> chars]`. Short results ("timer set for 5 min") stay, because a follow-up may refer to them.
- Test with follow-up fixtures ("what was the second one?"), plus the existing history fixtures.
- Expected benefit: small for the median thread (about 142 replayed tokens), real for the tail. Tool output was 70% of replayed text (measured).

## Step 2: late injection

Today the system message holds the base prompt, then the clock (to the minute), world state and retrieved facts, then the history follows. A changing clock inside the system message breaks the cache for everything after it. Plan: base prompt stays the first, stable message; the volatile layers move into a message after the history, before the new user turn.

Voice shares `backend/context/turn_prompt.py` (**verified**: `format_turn_texts` is imported by the voice context and the text path), so the same change reaches voice. Voice therefore needs its own check (a few recorded voice turns and the voice retrieval tests), not "untouched". Risk to measure: models can weigh late context differently; the eval decides.

## Step 3: research sub-graph and skills

Design is in MEMORY_AGENT_CORE_DESIGN.md section 10. From the harness lessons: the sub-agent gets its own context, depth 1, read-only tools, and returns only a final string, so raw pages never enter the main thread. Skills hold the research playbook, email-drafting rules and travel rules: the prompt carries a name and one line each; a `read_skill` tool loads the body. The memory and people rules stay in the base prompt (the eval depends on them). Also: mechanical citation check (the quoted passage must be an exact substring of the fetched page); `httpx` + `trafilatura`, Tavily extract as fallback.

## Step 4: permissions backed by enforcement

Tiers: read / confirm / never-auto. Gmail: request read-only scope only. `gmail.compose` includes sending and there is no drafts-only scope (confirmed by the owner's advisor; to be re-checked in Google's docs), so no send scope exists to leak. To send mail, JARVIS shows the text plus a prefilled compose link (`https://mail.google.com/mail/?view=cm&to=...&su=...&body=...`) that opens a draft in the owner's own Gmail; the owner taps Send. URL length limit for long bodies: **unverified**, test it. For the Google Cloud OAuth consent screen "Testing" status, refresh tokens expire after about 7 days (**unverified**); check before building.

## Step 5: extraction

Measured on 2026-12-02 by an extraction replay (script and results kept outside the repo: they hold personal data). 94 real turns, read-only on the store, the same Mem0 prompt and the same top-10 existing memories, four ways: A user+assistant on the chat model (today), B user-only on the chat model, C user-only on nano, D a nano yes/no gate. Total about $0.36 estimated. The nano prices are an assumption ($0.20 / $0.02 / $1.25 per 1M), not read from the price list: verify before relying on the C figures.

| | $/turn (mean) | input tokens | facts/turn | turns with a fact |
|---|---|---|---|---|
| A today | 0.00185 | 8,194 | 1.12 | 74/94 |
| B user only, chat model | 0.00147 | 8,118 | 1.03 | 75/94 |
| C user only, nano | 0.00047 | 8,118 | 0.99 | 69/94 |
| D gate (nano) | 0.00003 | | says "store" on 20/94 | |

What it shows:
- **The turn itself is the small part.** A call carries about 8.2k input tokens, almost all of it Mem0's extraction prompt plus the 10 existing memories. Dropping the assistant text saves about 20% (A to B); changing the model saves about 75% (A to C); skipping the call saves 100%.
- **Most extractions are on questions.** 52 of 94 user messages look like a question or command ("Where do I work?"); extraction produced something on 41 of them. The samples are restatements of what is already stored ("User works at ... as a Data Scientist") or logs of the exchange ("User asked where they live, and the assistant replied ..."). Mem0 dedupes only exact text, so rephrased restatements are added: this is a likely source of the near-duplicate memories seen earlier.
- **Facts built from the assistant's reply:** by a rough word-overlap check, about 78 of A's 105 facts share little with the user's own words. B removes most of that; the 10 turns where A found something and B nothing need a hand check.
- **The gate says "skip" on 74 turns where A still extracted on 58.** Samples of those are question-restatements, but the check that none is a genuinely new fact has not been done by hand: that is the owner's/next step before any gate ships.

Decision rule: ship a cheaper variant only if no new durable fact under A is lost, judged by hand on the saved output. A model from another provider is not tested: the memory facts are personal data.

## Later

Compaction for long voice sessions (threads are short today). Todo-style plans injected late for multi-step research.
