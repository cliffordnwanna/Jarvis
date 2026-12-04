# JARVIS: a plain-English map

This note describes the code in this repository. A live answer can differ if a connector is not set up or has expired.

## 1. Chat and voice

```text
CHAT
You type → Next.js page → FastAPI checks your Supabase sign-in
          → context and memory search → LangGraph asks the model
          → shared tool list reads or changes data → answer streams to the page

VOICE
You speak → browser audio → LiveKit room → worker turns speech into text
          → context and memory search → same tool list, wrapped for LiveKit
          → model answer → speech output → browser audio
```

| Part | What it does |
|---|---|
| Next.js | Shows chat, Settings, and the voice controls. |
| FastAPI | Checks the user's login, builds chat context, and runs chat tools. |
| LangGraph | Runs the chat model and its tools. |
| LiveKit | Carries voice audio between the browser and the worker. |
| Voice worker | Uses Deepgram for speech recognition and the configured text-to-speech provider for replies. |
| Shared tool list | Defines the tools in `backend/agent.py`; voice wraps those same tools. |
| Supabase | Stores user records, conversations, encrypted connector tokens, and memory data. |

Voice does not expose three screen-only or calendar-write tools: `gmail_compose_link`, `calendar_create_event`, and `calendar_update_event`. It also refuses goal deletion. Other write tools are currently callable in voice after a user asks; they do not have a general second spoken-confirmation step.

## 2. Memory and search

**RAG** means finding saved information before asking the model to answer. An **embedding** is a number list used to compare meaning, not just matching words. **pgvector** lets Postgres store and compare those lists.

### What JARVIS saves

- **Chat memory:** After a successful chat answer, JARVIS asks Mem0 to save durable facts from the user's words. Questions, one-off tasks, and facts said only by the assistant are excluded by the current write rules.
- **Voice memory:** Voice saves the spoken conversation turns. It does not automatically run Mem0 fact extraction. The voice agent can save a fact when it calls a memory-write tool.
- **People:** Named people and their notes use the `people` and `relationship_notes` tables. These are written by their tools.
- **Current-state files:** Employer, projects, goals, and similar lasting details can be written to `memory_files` by explicit tools.
- **Reminders:** These are stored separately and are not long-term memory.
- **Portfolio:** A sync makes a PII-stripped snapshot and search chunks in separate portfolio tables. It does not write portfolio data into Mem0.
- **Google:** Gmail, Calendar, and Drive are queried live. Their content is not saved as JARVIS memory.

### Where it lives

| Data | Storage |
|---|---|
| Mem0 facts | Supabase Postgres table `jarvis_memories`, searched with pgvector. |
| People and notes | Supabase tables `people` and `relationship_notes`. |
| Structured memory files | Supabase table `memory_files`. |
| Portfolio copy used for search | `portfolio_snapshots`, `portfolio_chunks`, and `portfolio_sync_state`. |
| Chat and voice history | `conversations` and `messages`; chat also uses a Postgres checkpoint for the running agent state. |

Use the Supabase dashboard's table view to inspect stored rows. Do not copy token columns or service-role credentials into a chat or a document.

### How a question finds memory

- Chat normally searches Mem0 for up to 24 candidates, removes duplicate text, and keeps up to **8**. The code does not set a score cutoff or add a second ranking model. Mem0's configured Postgres vector search ranks the candidates.
- A question about a person also searches notes when a relationship word or a known person's name is found. The notes query keeps up to **5** results and scores them with 70% meaning similarity and 30% word match.
- A career question searches the synced portfolio and adds up to **4** chunks. Those are ranked with 70% meaning similarity and 30% word match.
- Chat adds these results to its system context, alongside the instructions, profile, world state, goals, and memory-file index. The context builder has a 6,000-token budget for ordinary context layers; required instructions are not dropped to fit that budget.
- Voice uses the same retrieval builder after each spoken turn. It skips very short turns and gives retrieval 300 ms by default. If retrieval times out, the answer continues without those facts; the memory tools remain available. Voice history is limited to 12 turns and about 1,500 estimated tokens.
- The model sees the included context, the current user turn, relevant conversation history, and the tool descriptions selected for that turn. If it calls a tool, it sees that tool's result too.

### Five example questions and the evidence limit

These are real question forms named in the requested checks, not captured production traces:

| Question | What the code can add before the model answers | What was actually retrieved for a live turn |
|---|---|---|
| “Where do I work now?” | Up to 8 Mem0 results, the memory-file index, and up to 4 portfolio chunks if the portfolio is enabled and synced. | Not captured in this review. |
| “What projects do I have?” | The same sources; a career question can add portfolio chunks. | Not captured in this review. |
| “List my skills.” | The same sources; a career question can add portfolio chunks. | Not captured in this review. |
| “Find a file in my Drive.” | Usually a Drive search tool call, if Google tools are registered and Drive is connected. | Not called in this review. |
| “What is on my calendar tomorrow?” | Usually a Calendar read tool call, if Google tools are registered and Calendar is connected. | Not called in this review. |

The app does not keep a separate, complete “retrieved facts shown to the model” trace for each request. Replaying a real question would make embedding and model calls, which this review did not make. So this note does not invent the user's returned facts.

### Where search can fail

- A stale or empty memory can return no useful facts. Mem0 facts can also coexist when a fact changes; automatic removal of old facts is disabled to avoid accidental data loss.
- Voice retrieval can time out at its 300 ms limit.
- Portfolio search needs a successful sync and stored chunks. A failed sync leaves an error in Settings.
- The model can choose the wrong available tool. Tool selection has a “show all tools” recovery tool in chat.
- The context budget can leave out lower-priority context. The required base instructions remain included.

## 3. Tools

“Both” means registered in chat and voice. Optional portfolio and Google tools appear only when their server configuration is present. `request_more_tools` is chat-only. **Write** means the tool can change stored state or start an action.

- `get_world_state` — Both; reads current time, weather, and location.
- `send_nudge` — Both; **write**; adds an immediate nudge.
- `get_goals` — Both; reads goals.
- `manage_goal` — Both; **write**; adds, updates, completes, or deletes a goal. Voice blocks delete only.
- `web_search` — Both; searches the web.
- `get_exchange_rate` — Both; reads currency rates.
- `calculate` — Both; calculates a value.
- `time_math` — Both; calculates a date or time.
- `plan_departure` — Both; estimates when to leave for a requested arrival time.
- `create_timer` — Both; starts a client-side countdown.
- `hybrid_search_notes_tool` — Both; searches people and their notes.
- `add_person` — Both; **write**; adds a person.
- `add_note_for_person` — Both; **write**; adds a person's note.
- `update_person_tool` — Both; **write**; changes a person's name or relationship.
- `find_nearby_places` — Both; searches nearby places.
- `get_route_and_traffic` — Both; reads a route and traffic estimate.
- `check_traffic_to_saved_location` — Both; reads traffic to a saved place.
- `search_place_by_name` — Both; looks up a named place.
- `set_named_location` — Both; **write**; saves a named place such as home or work.
- `create_reminder` — Both; **write**; saves a reminder.
- `search_my_memory` — Both; searches Mem0 facts.
- `save_to_memory` — Both; **write**; saves a durable fact or preference.
- `read_memory_file_tool` — Both; reads a structured memory file.
- `update_memory_file_tool` — Both; **write**; updates an existing memory file.
- `append_to_memory_file_tool` — Both; **write**; adds information to a memory file.
- `create_memory_file_tool` — Both; **write**; creates a memory file.
- `request_more_tools` — Chat only; makes the full chat tool set available for the current turn.
- `portfolio_read` — Both, when configured; reads the user's portfolio.
- `gmail_search` — Both, when configured; searches Gmail.
- `gmail_read` — Both, when configured; reads one email.
- `gmail_compose_link` — Chat only, when configured; builds a draft link. JARVIS cannot send email.
- `calendar_list` — Both, when configured; reads Calendar events.
- `calendar_create_event` — Chat only, when configured; **write**; adds a Calendar event.
- `calendar_update_event` — Chat only, when configured; **write**; changes a Calendar event.
- `drive_search` — Both, when configured; searches Drive.
- `drive_read` — Both, when configured; reads supported Drive files.

## 4. Connections and tokens

**OAuth** is the sign-in flow that lets JARVIS access a provider without storing the user's password. An **access token** makes a short-lived API call. A **refresh token** can request a new access token.

| Connection | Sign-in and stored credentials | Refresh |
|---|---|---|
| Supabase login | The browser stores a Supabase session and auto-refreshes it. It sends the access token to FastAPI; FastAPI checks it before using the user ID. | Supabase client refreshes the browser session. |
| Gmail | Separate Google OAuth consent with PKCE and `gmail.readonly`. The refresh token is encrypted in `connections`; access tokens are held in process memory. | JARVIS refreshes when needed. A Google 400/401 clears the token and marks the row `needs_reconnect`. |
| Google Calendar | Separate consent with PKCE and `calendar.events`, which allows read and write. Voice currently does not register Calendar write tools. | Same Google refresh handling. |
| Google Drive | Separate consent with PKCE and `drive.readonly`. | Same Google refresh handling. |
| LivePortfolio | Public OAuth client registration plus PKCE. The refresh token is encrypted in `portfolio_oauth`; access tokens are held in process memory. | JARVIS refreshes as needed. A revoked or expired token clears the connection and Settings offers reconnect. |
| LiveKit worker | LiveKit Cloud injects configured environment secrets into the worker. These are service credentials, not each user's Google or portfolio token. | No OAuth refresh. Update a secret in LiveKit Cloud when it changes. |
| OpenAI, Deepgram, TomTom, Tavily | Server-side API keys; they are not user OAuth logins. | No OAuth refresh. |

Google requests one scope per service. The code stores the requested scope, but it does not save or show the exact scope returned by Google's token exchange. The actual granted scopes therefore need a Google-side check.

In Google's OAuth **Testing** mode, refresh tokens expire after 7 days. On the next refresh failure, JARVIS marks the service `needs_reconnect`; Settings labels it “Needs to be reconnected” and offers a Reconnect button. The code has an offline test for that failure path, but no real expired production token was tested here.

Email, Calendar, Drive, and portfolio text are treated as untrusted data. The tools quote the text, neutralize its closing markers, and tell the model not to follow instructions in it. Tests cover email and Drive prompt-injection examples.
