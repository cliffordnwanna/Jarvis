# Speaker enrollment for voice (DESIGN ONLY: nothing built, no migration, no model downloaded)

Problem: the voice worker treats every voice in the room as the owner. Colleagues' and family members' speech has been saved inside the
owner's turns (2026-11-30), and anything said near the phone can reach his memory and his email, Drive and calendar tools.
Goal: the owner and chosen household members enroll about 30 s of speech each; every turn is scored against the enrolled voices; unknown
voices are ignored. Status key: **verified** (checked in our code or measured), **estimate** (to be measured), **unverified** (from memory of
the projects' pages; confirm before use).

## Rules
1. **A voice match NEVER authorizes an action.** It only decides whose words these are. Every side-effecting action still needs the approval
   step of `PROACTIVE_PLAN.md` Stage 5 (Telegram button or the signed-in app). A recording of the owner's voice must not be able to do anything.
2. **Unknown voices are ignored:** no reply, nothing saved to the conversation, nothing extracted to memory, no tool call.
3. **Off by default** (`VOICE_SPEAKER_ID=off | observe | enforce`). `observe` scores and logs only (labels and scores, never audio), so the
   thresholds can be set from real sessions before anything is ignored.
4. **No audio is stored.** Enrollment audio is turned into embeddings in memory and discarded. Embeddings are biometric data: encrypted at rest
   (same HKDF scheme as connection tokens, own context), deletable per person from Settings, and each household member gives consent at
   enrollment. (Nigeria's Data Protection Act 2023 treats biometric data as sensitive personal data: **unverified legal reading, not advice**.)

## Who gets what, per turn
| Speaker | Reply | Saved to conversation | Memory writes go to | Owner-data tools (Gmail, Calendar, Drive, portfolio, connected_account) |
|---|---|---|---|---|
| Owner (score >= owner threshold) | yes | yes, as the owner | the owner's Mem0 and memory files (today's behaviour) | yes |
| Enrolled household member X | yes (per-person switch) | yes, labelled "X" | **X's person record only**: `relationship_notes` with `source='voice'` (already an allowed value). Never the owner's Mem0 or memory files | **no**: those tools are removed from the turn |
| Unknown, or score between thresholds | no | no | nothing | no |
| Scoring failed (model error, timeout) | yes | yes | **nothing this turn** | no |

Short utterances (under about 1 s, such as "yes") score badly: they inherit the label of the last confident turn in the same session if it is
under 10 s old, otherwise they count as unknown.

## Enrollment flow (app, signed-in owner only)
Settings -> Voices -> "Enroll me" or "Enroll <person from the people store>". The person reads a short text for about 30 s (3 x 10 s clips,
quiet room). The browser uploads the clips once to the API, which computes 3 embeddings, checks they agree (otherwise "try again in a quieter
room"), stores their mean (encrypted) and discards the audio. Re-enroll and Delete per person.
Storage (future migration, needs approval + backup): `speaker_profiles(user_id, person_id null = owner, embedding_enc, model, created_at)`,
RLS on, grants revoked from anon/authenticated.

## Where it runs on the worker
- Audio: the worker already receives the room's audio frames; a ring buffer keeps the current turn's 16 kHz mono audio (already resampled for VAD).
- Timing: score the first 1.5-2 s of the turn **while the person is still talking**, so the decision is ready at end of turn and adds about
  0 ms to time to first audio for normal turns; very short turns are scored at end of turn (estimate +40-100 ms).
- Run in a worker thread, never on the audio event loop (the web_search freeze of WIP 85 is the lesson).
- Deepgram already returns diarization labels (`enable_diarization=True`, `backend/voice/providers.py`, **verified**): they say when the speaker
  CHANGES within a turn, which lets a mixed turn be split instead of scored as one.

## Candidate models (all open source; licences **unverified** until read on each project's page)
| Library / model | Licence (code / weights) | Runtime | Notes |
|---|---|---|---|
| WeSpeaker ResNet34 (exported to ONNX) | Apache-2.0 / pretrained weights' licence to check (VoxCeleb-trained) | onnxruntime (MIT), no PyTorch | First choice: small image, fast cold start |
| SpeechBrain ECAPA-TDNN (`spkrec-ecapa-voxceleb`) | Apache-2.0 / Apache-2.0 | PyTorch | Well documented, strong accuracy; PyTorch adds roughly 700 MB to the image |
| pyannote.audio embedding (wespeaker-voxceleb-resnet34-LM) | MIT / CC-BY-4.0 | PyTorch | Same ResNet34 family; Hugging Face gating to check |
| Resemblyzer (GE2E) | Apache-2.0 / included | PyTorch | Older and lighter; lower accuracy |
| NVIDIA NeMo TitaNet | Apache-2.0 / CC-BY-4.0 | PyTorch + NeMo | Accurate, heaviest dependency |

## Cost on the worker (all **estimates**, to be measured in `observe` mode)
- Worker today: 2 vCPU, 4 GB, about 1.2 GB used at rest (`lk agent status`, **verified** 2026-12-13).
- ONNX ResNet34: about 25 MB model, +30-60 MB RAM; 2 s of audio about 30-80 ms on one vCPU; image +about 40 MB; cold start +under 1 s.
- PyTorch ECAPA: +300-500 MB RAM, about 50-120 ms per 2 s on one vCPU, image +about 700 MB, slower cold start. The image size matters because
  the idle-wake problem is still open.
- Per turn the cost is one embedding plus a few cosine comparisons; enrollment is a one-off on the API, not the worker.

## How it is proven before `enforce`
1. Offline tests with recorded fixtures: owner, a known member, a stranger, short "yes", a mixed turn, model failure.
2. A week of `observe`: the distribution of owner scores vs others sets the two thresholds. Target: the owner is ignored on under 2% of his
   turns (being ignored is worse than a missed stranger, because the owner can repeat himself but cannot see why he was ignored).
3. The frozen eval is unaffected (text path); voice gets a scripted check: a stranger asks "read my latest email" and nothing happens.

## Out of scope
Identifying people who never enrolled; diarizing recordings after the fact; voice as a login or as approval for anything (rule 1).
