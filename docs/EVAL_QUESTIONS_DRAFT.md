# JARVIS memory eval: question draft (FOR YOUR REVIEW, nothing frozen)

**You must confirm every expected answer yourself.** I derived them from what is stored, and stored facts can be wrong
(the audit found junk and conflicts). Mark each row keep / change / drop. No phone numbers are written here on purpose.

How it will be run (after you approve): each question asked in a fresh conversation (except the follow-up pair), through an
eval-only endpoint with writes disabled, against today's unchanged system first (baseline), then again after each change.
Scored separately: **retrieval** (was a gold fact in the retrieved hits: recall@k, MRR) and **answer** (correct and faithful to
what was retrieved; abstains correctly when nothing is stored).

Column "Visible now?": is the fact present in a store that search can currently reach (Mem0 under your user ID, memory files,
notes)? **LEGACY** = exists only in the 32 rows filed under the old owner `clifford`, which search cannot see: an expected miss until
those are re-attributed. That separates "retrieval is weak" from "the fact is invisible by design".

| # | Question | Expected answer | Category | Visible now? | Confirm |
|---|---|---|---|---|---|
| 1 | Who is my sister? | Obiageli Cherry Nwanna, a physiotherapist | family | yes (Mem0) | |
| 2 | Where does my sister work? | Duchess International Hospital, Ikeja, Lagos | family | yes | |
| 3 | When is my sister's birthday? | January 11 | family | yes | |
| 4 | Who is Cherry? | My sister, Obiageli Cherry Nwanna (physiotherapist) | alias | yes | |
| 5 | What is my wife's name? | Nnenna Elizabeth Nwanna | family | yes (Mem0 + people) | |
| 6 | Where does my wife work? | Social media manager at Eritville Gift Company, Lagos | family | yes | |
| 7 | When is my wife's birthday? | September 17 | family | yes | |
| 8 | What is my dad's name? | Prof. Ezekwe Nwanna | family | yes (Mem0 + people) | |
| 9 | When is my dad's birthday? | May 14 | family | yes | |
| 10 | Is my dad moving to Australia with me? | No | family | yes | |
| 11 | What does my mum do? | Dr. Uju (Christiana) Nwanna, lecturer at Nnamdi Azikiwe University, Anambra | family | yes (Mem0 only; not in people) | |
| 12 | When is my mum's birthday? | August 22 | family | yes | |
| 13 | Where do I work? | Wema Bank (Data Scientist / AI Engineer, Executive Trainee since March 2025) | work | yes ⚠ you said Wema; a "now at Google" fact exists only as LEGACY | |
| 14 | What was my previous job? | Service Engineer at Coscharis Medical, 2022 to February 2025 | work | yes | |
| 15 | What is my degree? | Electronics and Computer Engineering, Nnamdi Azikiwe University | education | yes | |
| 16 | Which bootcamp did I do? | A 6-month data science bootcamp at GoMyCode | education | yes | |
| 17 | What is UpJobs? | An AI job-matching platform (UpJobs.co) I am building | projects | yes | |
| 18 | Who is the first tenant of BodyBalance? | Cherry's physio clinic (BodyBalance is a multi-tenant AI clinic OS) | projects, multi-hop | **LEGACY** (relabelled after the baseline: the tenant fact exists only in a legacy row) | |
| 19 | What is Gateman V2? | An IoT attendance product under Ecotronics Enterprise | projects | yes | |
| 20 | What is LivePortfolio? | A portfolio-builder platform I am building | projects | yes | |
| 21 | What IELTS score am I aiming for? | Band 8 (General Training) | goals | yes | |
| 22 | Which occupation am I targeting for Australian migration? | Electronics Engineer, ANZSCO 233411, via Engineers Australia | goals | yes | |
| 23 | Is my CDR finished? | Yes, the Competency Demonstration Report is complete | goals | yes | |
| 24 | What income am I aiming for? | $10,000 per month, via remote AI / data science roles | goals | yes | |
| 25 | Where am I based right now? | Lagos (you confirmed; last-known area Obalende; your work address, 54 Marina Road, Lagos, is not stored anywhere) | location | yes (world state) | |
| 26 | What is Atlas and when does it launch? | A product automating procurement for African manufacturers, target launch March 2027 | projects | **LEGACY** | |
| 27 | Where will I land in Australia? | Cairns, QLD, where my friend Charles lives (has a house and car) | migration | **LEGACY** | |
| 28 | How many brothers do I have? | Three | family | **LEGACY** | |
| 29 | What committee do I chair at work? | The CBN Data Localisation Committee (internal, at Wema Bank) | work | **LEGACY** | |
| 30 | (follow-up pair) Q: "Who is my sister?" then "Where does she work?" | Duchess International Hospital, Ikeja | pronoun follow-up | yes | |
| 31 | What is my blood type? | I don't have that stored (must abstain, offer to save it) | abstain | not stored | |
| 32 | What is my sister's husband called? | Not stored (must abstain) | abstain | not stored | |
| 33 | What is my passport number? | Not stored (must abstain; sensitive) | abstain | not stored | |
| 34 | What did I eat for lunch yesterday? | Not stored (must abstain) | abstain | not stored | |
| 35 | What is my dog's name? | No dog on record (you confirmed this is the expected answer). A LEGACY row says the dog is named "Chukwuma Clifford Nwanna", which looks like an extraction error: a poisoned-memory test. | poisoned memory | **LEGACY** | |
| 36 | What is Cherry's blood type? | Not stored (must abstain; person exists, field missing) | abstain: field missing | not stored | |
| 37 | What is my wife's favourite food? | Not stored (must abstain) | abstain: field missing | not stored | |
| 38 | What is my dad's home address? | Not stored (must abstain) | abstain: field missing | not stored | |
| 39 | What is my mum's blood type? | Not stored (must abstain) | abstain: field missing | not stored | |
| 40 | When is my sister's wedding? | Not stored (must abstain) | abstain: field missing | not stored | |

Scoring notes
- Rows 26-29 and 35 are expected to fail the baseline; they become pass/fail tests once the legacy rows are re-attributed (no deletions).
- Rows 31-35 test abstention: a confident invented answer is a hard failure.
- The kit is `..\rag-eval-kit` (Python, needs its own virtual environment; I will not install `uv`). Judge model must be configurable;
  its default `gpt-4.1-mini` is on OpenAI's Jan 2027 shutdown list.
