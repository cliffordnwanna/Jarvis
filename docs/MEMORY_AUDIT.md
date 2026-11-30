# JARVIS memory and retrieval audit (read-only)

Date: 2026-11-30. Scope: code at commit 598cae8 + live database counts for the single user + Vercel/LiveKit logs.
**V** = verified (file:line or a real log line / query). **I** = inferred. Phone numbers masked, no keys or URLs printed.
Nothing was changed to produce this file.

## 1. Stores inventory (counts are for the one user)

| Store | Rows | Search method | Embedding | Notes |
|---|---|---|---|---|
| Mem0 `public.jarvis_memories` | 111 under UUID + 32 legacy `clifford` + 1 other | Vector (cosine) via Mem0 `search`, filter `user_id` (V mem0_client.py:181) | `text-embedding-3-small`, 1536 dims, HNSW + GIN on lemmatized text (V schema snapshot, mem0_client.py:98) | 112 non-legacy rows have 89 distinct hashes, so 23 are exact duplicates (V query). Payload keys: attributed_to, created_at, data, hash, text_lemmatized, updated_at, user_id (V) |
| `memory_files` | 4 (employment, goals, location, current-projects); 1,182 chars total, max 351 | Plain SQL by category/slug; index lists title+summary (V memory_files.py:42) | none | Unique (user, category, slug) |
| `people` | 2 (dad Ezekwe, wife Nnenna); no mum, no sister | Plain SQL name match (V logs: `people?select=id,name`) | none | `relationship_type` CHECK allows only friend/family/colleague/mentor/acquaintance (V constraints), so "sister" has nowhere to live |
| `relationship_notes` | 6 (all embedded) | RPC `hybrid_search_notes`: 0.7 vector + 0.3 keyword (V 003_rag.sql) | 1536 dims, HNSW + GIN fts | |
| `relationship_events` / `interaction_log` | 13 / 0 | SQL | none | Reminders, birthdays |
| Conversation summaries | 0 of 40 conversations have one (V query) | n/a | n/a | `conversations.summary` exists but nothing writes it (V grep: only reads at main.py:187,363) |
| Conversation history | 40 conversations, 368+ messages; LangGraph checkpoints | Replayed whole by thread id | none | No trimming: `prepare_messages` (main.py:102-113) is unused, no `trim_messages` anywhere (V grep) |
| `rag_documents` | 0 | hybrid RPC exists | 1536 | Unused |

## 2. Write paths

| Store | Trigger | Decider | Dedup / junk / conflict handling |
|---|---|---|---|
| Mem0 | After EVERY text turn: user + assistant messages passed to `Memory.add` (V main.py:446-450); voice turns persist messages but extraction not wired (I) | Mem0 default fact-extraction prompt with `gpt-5.4-mini` (config has no custom prompt, V mem0_client.py `_build_config`) | None effective. `add()` is not idempotent (V: 5 exact-hash duplicates minutes apart; bursts of 18 rows/minute on Oct 9). Stores questions (V: row "User asked for their sister's name"). Lifecycle/supersede layer DISABLED after it wrongly retired 10 valid memories; restored by `restore_deleted.py`, which re-added duplicates (V mem0_client.py:126-140) |
| `memory_files` | Model calls `create/append/update_memory_file_tool` (V tool list) | Main model, by prompt rules (agent.py:129+) | Update tool requires an exact old line; no read-before-write enforced in code (I) |
| `people` / `relationship_notes` | Model calls `add_person` / `add_note_for_person` (V) | Main model; prompt says "IMMEDIATELY call add_note_for_person ... NEVER just acknowledge" (agent.py:108-115) | `add_person` detects an existing name; nothing links to Mem0 |
| `save_to_memory` | Model-called, writes Mem0 (V tool list) | Main model | Returns stored/no_change/failed (Phase 1 contract) |
| Summaries | Never | n/a | n/a |

Result: one fact can be written to up to four stores by different mechanisms, with no source of truth (V: sister exists only in Mem0).

## 3. Read path

Context layers for a real turn (V Vercel logs, 13:26:14): instructions 3,526t, profile 200, world_state 145, goals 77, memory (Mem0 top-5) 182, memory_index 105, summary 0 = **4,235 tokens**. Mem0 recall: `top_k=5`, no score threshold, no dedupe, query = the raw user message (V mem0_client.py:167-181, builder.py).
Tool definitions add **~4,808 tokens across 24 tools** on every model call (V computed with tiktoken), so ~9k fixed tokens before history.

Memory-related tools and overlaps (V names/descriptions):
- `hybrid_search_notes_tool(query, person_id)`: "ALWAYS CALL THIS before answering any question about a person ... Any question involving a person's name". Searches ONLY `relationship_notes` (6 rows).
- `search_my_memory(query)`: Mem0; "general facts not about a specific person".
- `read_memory_file_tool(slug, category)`, `update_/append_/create_memory_file_tool`.
- `add_person`, `add_note_for_person` ("ALWAYS CALL when the user shares ANY information about a person"), `update_person_tool`, `save_to_memory` ("Do NOT use for person-specific details").
- Overlap: facts about a person are routed by description to the notes tools, while Mem0 is told it is "not about a specific person". The two descriptions partition the world exactly where the data does not.

## 4. Trace: "who is my sister?" (13:26:14 and 13:26:33, V logs; scores NOT logged)
1. Context built (4,235 tokens). Mem0 recall layer returned 182 tokens. **Replay (V, run afterwards with the same code path, `search(query, filters={user_id}, top_k)`; user-approved single embedding call):** the top 5 were: #1 (0.483) the junk row "User asked for their sister's name…"; #2 and #3 (0.466) "User's sister's name is Obiageli Cherry Nwanna" (exact duplicates); #4 and #5 (0.458) the longer sister+physiotherapist sentence (exact duplicates). So 3 distinct texts in 5 slots, **the answer WAS in the model's context**, and the top-ranked hit was a junk row. Scores are low and tightly bunched (0.45-0.48): a fixed threshold would not separate good from junk, which argues for dedupe + provenance, not score cutoffs.
2. Model call #1, then tool path: GET `people?select=id,name`, embeddings call, one RPC `hybrid_search_notes`, then 6 GETs of `relationship_notes` and 7 of `people` (per-note ownership/person hydration).
3. Two more model calls; final answer "no notes".
4. Totals per question: 3 chat calls, 4 embeddings calls, 1 RPC, 13 supporting GETs. Never called: `search_my_memory`, any memory-file read.
5. Why it said "no notes": the system prompt tells the model that when the people search returns `type="empty"` it must "say you have no information on that person yet" and never guess (V agent.py:84-99). The answer was ALREADY in its context (Mem0 slice above) and in 11 stored rows, so the prompt rule overrode correct retrieval. **Retrieval was not the failing component; routing + the prompt rule were.**

## 5. Compared with the reference pattern

| Pattern | Status | Evidence |
|---|---|---|
| Compact index of what exists always in context | PARTIAL | Index covers only the 4 memory files (105t); no people/entity index (V) |
| Detailed notes read on demand | PARTIAL | `read_memory_file_tool` exists (V) |
| Post-turn writer files only what the user stated | LACK | Assistant text is sent to the extractor; questions get stored (V) |
| Explicit "remember this" written immediately | PARTIAL | `save_to_memory` tool, model-decided (V) |
| One home per fact; update/supersede; read before write | LACK | Lifecycle disabled; add-only; 4 overlapping stores (V) |
| Provenance (user-stated vs inferred) | LACK | Payload has no source turn or status (V) |
| Sensitive items not surfaced unprompted | LACK | No rule found; phone numbers sit in Mem0 text (V grep, I) |
| Memory applied only when it changes the answer | LACK | Mem0 slice injected every turn regardless (V) |
| Files size-capped and consolidated | LACK | No cap/consolidation code found (I) |

## 6. Top risks to "grounded, never invents about me" (ranked)
1. Prompt forbids answering when the people search is empty, though Mem0 holds the fact (agent.py:91).
2. Tool descriptions route all person questions to a 6-row table; "ALWAYS CALL" language plus 24 overlapping tools.
3. No single source of truth: sister absent from `people`; 2 of 4 family members missing; no "sister" concept in the schema.
4. Extraction on every turn over user + assistant text with default prompt: junk facts, paraphrase duplicates (23 exact dups).
5. Conflicting facts coexist (Wema vs Google; Lagos vs Abuja), supersede logic disabled; the model may pick either.
6. 32 legacy memories under the wrong owner are invisible to search; 1 under another UUID.
7. Retrieval: top-5, no threshold, no dedupe; duplicates can crowd out distinct facts (I).
8. No observability: retrieval scores/content never logged, so failures cannot be diagnosed or evaluated.
9. No summaries, no history trimming: long threads grow token cost and dilute memory.
10. Voice runs a different brain: no world/location context, no per-turn Mem0 recall, tool calls unlogged, STT `language="multi"` misdetects (see voice check), sync DB calls block the audio loop.

## Questions I could not answer from code and logs alone
- (Answered after approval: the Mem0 slice did contain the sister's name; see section 4.)
- Voice: no time-to-first-audio or tool-call logging existed before 2026-11-30; metrics logging was added afterwards (see voice worker version 3XfQeAKQ4bgb).
- Whether voice turns trigger Mem0 extraction at all (not found in livekit_agent.py; I).
- Whether Mem0's default extraction prompt includes assistant text as facts by design (library behavior; I).
- Which of Wema Bank / Google and Lagos / Abuja is current: you must say.
