# JARVIS cost audit (read-only; no code changed)

Written 2026-12-02. **Measured** = from saved eval runs on the live API (`prodshape-pass1`, production shape: all 24 tools). **Verified** = a price read
from a vendor page or the LiveKit pricing tool in this session. **Unverified** = from a third-party page, from memory, or an assumption: check the vendor page
before budgeting. The OpenAI usage page is the only ground truth for the real bill (the eval's cost estimate ignores caching).

## 1. Inventory of metered calls

| # | Call | Where in code | Model / plan | Unit price | Calls per turn / use | Measured or assumed tokens |
|---|---|---|---|---|---|---|
| 1 | Chat model (answers, tool rounds) | `agent.py` `ChatOpenAI(CHAT_MODEL)` | gpt-5.4-mini | **verified** $0.75 in / $0.075 cached in / $4.50 out per 1M | 1 + tool rounds (0.85 tool calls per question measured) | **measured** 11,716 input (4,608 cached), 45 output per question -> **$0.0059 per question** |
| 2 | Mem0 fact extraction | `main.py:375` `mem0_remember([user, assistant])`, **awaited on every text turn** (and voice persistence); model `JARVIS_MEMORY_MODEL` = chat model | gpt-5.4-mini | as row 1 | 1 per turn | **not measured**. Assumed ~1.5-2.5k input, ~150 output -> **~$0.002-0.003 per turn (unverified)**, i.e. up to +40% on row 1. Also runs before `[DONE]`, so it adds to the time the page waits |
| 3 | Embeddings | `relationship_tools.embed_text`, Mem0 (query + each stored fact) | text-embedding-3-small | $0.02 per 1M tokens (**unverified**, from memory) | about 2 per turn (Mem0 query, notes query) plus 1 per stored fact | ~15-40 tokens each: negligible (< $0.00001 per turn) |
| 4 | Background LLM | `utils/titles.py` (first message), `memory/lifecycle.py` (disabled for writes), summaries | gpt-5.4-nano | **verified** $0.20 in / $0.02 cached / $1.25 out per 1M | titles: once per thread; summaries: past 20 messages | tiny: < $0.0003 per use |
| 5 | Briefing / nudges / scheduler LLM | `routers/briefing.py`, `scheduler.py:387` | gpt-5.4-mini | as row 1 | page-open briefing; 4 scheduled jobs (reminders every 5 min are database-only) | not measured; small |
| 6 | Web search | `tools/search_tools.py` `TavilyClient.search(depth basic, 5 results)`, DuckDuckGo fallback | Tavily free tier | **verified** 1,000 free credits per month, basic search 1 credit, then $0.008 per credit | only when asked (rule in the prompt) | none (result text is added to the next call: ~1-2k tokens) |
| 7 | Maps | `tools/maps_tools.py` TomTom poiSearch / search / routing; app cap 80 calls per user per day | TomTom free | **verified (page) but conflicting**: 2,500 free non-tile requests per day per the developer pricing page; docs site mentions monthly figures for some APIs | a few per travel question | none |
| 8 | Weather | `scheduler.py` Open-Meteo | free | free, no key (**unverified** terms) | one morning job | none |
| 9 | Dictation STT | `routers/transcribe.py` -> Deepgram REST `nova-3`, `mip_opt_out=true` | Deepgram | Nova-3 pre-recorded about $0.0043/min (**unverified**, third-party; LiveKit lists $0.0048/min through its gateway). The opt-out may carry a surcharge (**unverified**: check the Deepgram billing page) | per dictation tap, 5-30 s | none |
| 10 | Read-aloud TTS | `deepgram_rest.speak` `aura-2-orion-en` | Deepgram Aura-2 | **verified** $0.030 per 1,000 characters ($0.027 on Growth) | per tap, in pieces | mean eval answer is 90 characters; real chat answers are longer |
| 11 | Live voice | `livekit_agent.py`: Deepgram STT streaming nova-3, `CHAT_MODEL` LLM, Aura-2 TTS, Silero VAD, on LiveKit Cloud | LiveKit Build plan | **verified**: 1,000 agent session minutes included, 5 concurrent, then $0.01/min on Ship ($50/month); Deepgram streaming STT about $0.0077/min (**unverified**); Aura-2 $0.030 per 1,000 characters; LLM per call as row 1 | per minute of conversation | LiveKit's own calculator assumes 3,000 input / 175 output tokens and 600 TTS characters per minute |
| 12 | Hosting | Vercel (frontend + API, Git deploys, lhr1), Supabase Free (Postgres + pgvector), GitHub Actions | free tiers | **unverified**: Supabase Free pauses a project after a week of inactivity and has a 500 MB database; Vercel Hobby has function time and usage limits; Actions are free on a public repo | per push / per request | none |

## 2. Monthly estimate (30 days)

Text only, the two measured components: model **$0.0059** per question (row 1). Mem0 extraction (row 2) is an unmeasured estimate of **+$0.0025**.

| Usage | Chat model | + Mem0 extraction (est.) | Read-aloud, 30% of answers, 90 chars | Read-aloud, 30% of answers, 400 chars |
|---|---|---|---|---|
| 30 questions/day (900/month) | $5.3 | $7.5 | +$0.7 | +$3.2 |
| 100 questions/day (3,000/month) | $17.6 | $25.1 | +$2.4 | +$10.8 |

Read-aloud per reply: 90 chars = $0.0027, 400 chars = $0.012, 600 chars = $0.018: **at normal answer lengths speaking a reply costs 2-3x what writing it
cost.** Live voice per minute (estimate from LiveKit's assumptions plus Deepgram): STT ~$0.008 + TTS 600 chars $0.018 + LLM ~$0.01 + session $0.01 after the
1,000 free minutes = **roughly $0.04-0.05 per minute**; 30 minutes a month is inside the free plan except the Deepgram, TTS and LLM parts (about $1.2-1.5).
Web search (a few per week) and TomTom (the 80/day cap) stay inside free tiers. These are **estimates at stated usage**, not invoices.

## 3. Alternatives, risks and the evidence that proves no loss

| Item | Cheaper alternative | Accuracy risk | Evidence needed |
|---|---|---|---|
| Mem0 extraction (row 2) | (a) **Gate it**: skip turns with no durable fact (greetings, questions, tool-only answers); (b) run on gpt-5.4-nano; (c) do it **after** `[DONE]` (latency, not cost) | a missed fact is a silent memory loss; nano may extract worse | replay 100 real turns old way vs gated/nano; compare extracted facts by hand; seeded-memory recall unchanged on the frozen 40 |
| Read-aloud default (row 10) | browser speech synthesis as default, Aura-2 as an optional "better voice" | none to the text; voice quality and name pronunciation (the owner chose Orion by ear; PRONUNCIATION respelling only exists for Aura) | owner listens on iPhone Safari; pronunciation list spot check |
| Tool schemas (24 sent every call) | top-k tool registry, **measured saving about 2.5-3k tokens per call** (about $0.0015-0.0020 per call uncached) | wrong tool not offered | frozen 40 + production-shape pass at 25/25, 10/10; fallback with all tools |
| Tool rounds | answer from the injected block when it settles the question | the "false authority" failure | gold retrieval eval first; candidate labelling for any pre-read file |
| Prompt caching | `prompt_cache_key` (**unverified**: the search did not find the parameter in OpenAI's docs; the current guide describes `prompt_cache_options`), stable prefix, late context message | none | repeat the cross-question test (1 of 4 hits today) and compare uncached tokens |
| Background jobs (nightly consolidation, summaries) | **Flex processing**: Batch-API prices (OpenAI's guide: 50% off; caching still applies) at the cost of latency and timeouts; plain Batch does not give caching (community report, **unverified**) | none for non-interactive jobs | pilot one job, compare output |
| Chat model | stay on gpt-5.4-mini; nano for background only | quality | a nano trial is a separate eval and has not been run |
| Live voice minutes | push-to-talk and idle disconnect (already built); text for long answers | none | count minutes in the LiveKit dashboard |
| Hosting | none needed at this scale | n/a | n/a |

## 4. Ranking: saving per unit of risk

1. **Browser speech as the default read-aloud** (largest per-use cost, zero text risk).
2. **Tool registry top-k** (about 25% of every call's input, gated by an eval you already have).
3. **Mem0 extraction gated** (saves up to a quarter of per-turn cost, risk is silent memory loss: needs the replay test).
4. **Fewer tool rounds** (saves a full prompt plus about 1 s each; highest accuracy risk, so last).
5. `prompt_cache_key` / prefix order (could cut input cost on repeats; unproven, one cheap test).
6. Flex for background jobs (small today: only titles and summaries run).
7. Mem0 on nano (one switch, riskiest for the seeded memory).

Honest limit: "zero" cost is not reachable without losing accuracy or privacy (free tiers may train on data; local models without a GPU are weaker at tool
calling). Near-zero is: roughly $5-8 a month at 30 questions a day, more with heavy read-aloud or live voice.

## 5. Unverified items to check yourself

OpenAI usage page (real spend per day), Deepgram billing (opt-out surcharge, nova-3 rate), embedding price, Supabase and Vercel free-tier limits, TomTom daily
versus monthly quota, whether `prompt_cache_key` exists on the current API.
