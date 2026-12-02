from backend.models import CHAT_MODEL, out_limit
import asyncio
import os
import re
import json
import logging
from typing import Annotated, Optional
from openai import AsyncOpenAI
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from backend.db.postgres import get_supabase
from backend.ownership import require_owned_notes, require_owned_record, written_row
from fastapi import HTTPException

client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))
logger = logging.getLogger(__name__)


async def embed_text(text: str) -> list[float] | None:
    """Generate OpenAI embedding for a text string."""
    from backend.utils import timing
    try:
        with timing.span("retr_notes_embed"):
            res = await client.embeddings.create(
                model="text-embedding-3-small",
                input=text[:8000],
            )
        return res.data[0].embedding
    except Exception as e:
        print(f"Embedding error: {e}")
        return None


async def extract_facts_from_note(content: str, person_id: str) -> list[dict]:
    """Use GPT-4o-mini to extract structured facts from a freeform note."""
    try:
        res = await client.chat.completions.create(
            model=CHAT_MODEL,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        'Extract structured facts from the note about a person. '
                        'Return JSON: {"facts": [{"type": string, "value": string, "date": string|null}]}. '
                        'Types: job_change, location, health, relationship, interest, preference, milestone, other.'
                    ),
                },
                {"role": "user", "content": content},
            ],
            **out_limit(CHAT_MODEL, 500),
        )
        data = json.loads(res.choices[0].message.content)
        return data.get("facts", [])
    except Exception as e:
        print(f"Fact extraction error: {e}")
        return []


async def generate_message_suggestion(person_id: str, user_id: str) -> str:
    """Generate a contextually appropriate first message to send to a person."""
    db = get_supabase()

    person = require_owned_record("people", person_id, user_id, db=db)

    notes_res = db.table("relationship_notes") \
        .select("content, extracted_facts, created_at") \
        .eq("person_id", person_id) \
        .eq("user_id", user_id) \
        .order("created_at", desc=True) \
        .limit(5) \
        .execute()
    notes = notes_res.data or []

    events_res = db.table("relationship_events") \
        .select("*") \
        .eq("person_id", person_id) \
        .eq("user_id", user_id) \
        .is_("completed_at", "null") \
        .order("scheduled_at") \
        .limit(3) \
        .execute()
    events = events_res.data or []

    context = f"""Person: {person['name']} ({person['relationship_type']}, {person['circle']} circle)
Last contacted: {person.get('last_contacted_at', 'unknown')}
Strength signal: {person['strength_signal']}

Recent notes:
{chr(10).join([f'- {n["content"]}' for n in notes]) or 'None'}

Upcoming events:
{chr(10).join([f'- {e["event_type"]}: {e["title"]}' for e in events]) or 'None'}"""

    try:
        res = await client.chat.completions.create(
            model=CHAT_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": "Generate a short, warm, natural first message to send to this person. Use context from the notes. Sound like a real friend, not a template. 1-3 sentences max.",
                },
                {"role": "user", "content": context},
            ],
            **out_limit(CHAT_MODEL, 150),
        )
        return res.choices[0].message.content.strip()
    except Exception:
        return f"Hey {person['name']}, just thinking of you. How have you been?"


import re as _re
_UUID_RE = _re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', _re.I)


def _owned_notes(rows: list[dict], user_id: str, db) -> list[dict]:
    # Same check as before (every note and its person must belong to this user, and the note's person must match), but in 2 queries
    # for the whole result set instead of 2 per note.
    return require_owned_notes(rows, user_id, db=db)


async def hybrid_search_notes(query: str, user_id: str, person_id: str = None) -> list[dict]:
    """Hybrid search: semantic vector + keyword ranking combined (Vellum-style).

    STRICT ISOLATION: if a person is identified in the query, ONLY their data
    is returned — never another person's notes as a fallback.
    """
    if not _UUID_RE.match(str(user_id)):
        print(f"[search] Invalid user_id: {user_id}")
        return []

    from backend.utils import timing
    db = get_supabase()
    resolved_person_id = person_id
    resolved_person_name = None
    if person_id:
        try:
            await asyncio.to_thread(require_owned_record, "people", person_id, user_id, db=db)
        except HTTPException as exc:
            return [{"type": "error", "content": "Record not found" if exc.status_code in (404, 422) else "Storage unavailable"}]

    # Stage 1: Score-based person resolution from query text
    if not resolved_person_id:
        try:
            with timing.span("retr_notes_people"):
                people = await asyncio.to_thread(lambda: db.table("people").select("id, name").eq("user_id", user_id).execute())
            query_lower = query.lower()
            best_match = None
            best_score = 0
            for person in (people.data or []):
                name_lower = person["name"].lower()
                name_parts = name_lower.split()
                if name_lower in query_lower:
                    score = 100
                elif name_parts[0] in query_lower:
                    score = 80
                elif len(name_parts) > 1 and name_parts[-1] in query_lower:
                    score = 70
                else:
                    score = 0
                if score > best_score:
                    best_score = score
                    best_match = person
            if best_match and best_score > 0:
                resolved_person_id = best_match["id"]
                resolved_person_name = best_match["name"]
                print(f"[search] Resolved: {resolved_person_name} (score={best_score})")
        except Exception as e:
            print(f"[search] Person resolution error: {e}")

    # Stage 2: Specific person identified — return ONLY their data, never fall through
    if resolved_person_id:
        results = []

        # Always fetch their profile
        try:
            profile_res = await asyncio.to_thread(lambda: db.table("people")
                .select("*").eq("id", resolved_person_id).eq("user_id", user_id).single().execute())
            if profile_res.data:
                p = profile_res.data
                parts = [f"{p['name']} is your {p['relationship_type']}"]
                if p.get("birthday"):
                    parts.append(f"birthday {p['birthday']}")
                if p.get("last_contacted_at"):
                    parts.append(f"last contacted {p['last_contacted_at'][:10]}")
                parts.append(f"relationship strength: {p.get('strength_signal', 'unknown')}")
                results.append({
                    "content": ". ".join(parts) + ".",
                    "person_id": resolved_person_id,
                    "score": 1.0,
                    "created_at": None,
                    "type": "profile",
                })
        except Exception as e:
            print(f"[search] Profile fetch error: {e}")

        # Search their notes (person-scoped — never bleeds into other people)
        try:
            embedding = await embed_text(query)
            if embedding:
                params = {
                    "query_text": query,
                    "query_embedding": "[" + ",".join(f"{x:.8f}" for x in embedding) + "]",
                    "match_user_id": user_id,
                    "match_person_id": resolved_person_id,
                    "semantic_weight": 0.7,
                    "keyword_weight": 0.3,
                    "match_count": 5,
                }
                with timing.span("retr_notes_rpc"):
                    res = await asyncio.to_thread(lambda: db.rpc("hybrid_search_notes", params).execute())
                notes = await asyncio.to_thread(_owned_notes, res.data or [], user_id, db)
                results.extend(notes)
                print(f"[search] {resolved_person_name}: {len(notes)} notes")
        except Exception as e:
            print(f"[search] Notes search error: {e}")

        # CRITICAL: always return here — never fall through to general search
        if not results:
            return [{
                "content": "No information found for this person.",
                "person_id": resolved_person_id,
                "score": 0.0,
                "created_at": None,
                "type": "empty",
            }]
        return results

    # Stage 3: No specific person identified — general search across all notes
    try:
        embedding = await embed_text(query)
        if not embedding:
            return []
        params = {
            "query_text": query,
            "query_embedding": "[" + ",".join(f"{x:.8f}" for x in embedding) + "]",
            "match_user_id": user_id,
            "semantic_weight": 0.7,
            "keyword_weight": 0.3,
            "match_count": 8,
        }
        with timing.span("retr_notes_rpc"):
            res = await asyncio.to_thread(lambda: db.rpc("hybrid_search_notes", params).execute())
        results = await asyncio.to_thread(_owned_notes, res.data or [], user_id, db)
        print(f"[search] General search: {len(results)} results for '{query[:50]}'")
        return results
    except Exception as e:
        print(f"[search] General search error: {e}")
        return []


@tool
async def add_person(
    user_id: Annotated[str, InjectedState("user_id")],
    name: str,
    relationship_type: str = "friend",
    notes: str = None,
    birthday: str = None,
    job: str = None,
) -> dict:
    """
    Add a new person to the user's relationship memory.

    CALL THIS when the user:
    - "Add X to my people"
    - "Remember my friend/colleague/sister X"
    - Mentions someone new they want JARVIS to remember
    - Introduces a person: "This is X, she is my..."

    relationship_type: friend, family, colleague, mentor, acquaintance
    notes: any details about them (role, context, how you know them)
    birthday: ISO format YYYY-MM-DD if mentioned
    job: their profession or role

    After adding, immediately call add_note_for_person if any details were shared.
    """
    db = get_supabase()
    try:
        existing = db.table("people").select("id, name").eq("user_id", user_id).ilike("name", name).limit(1).execute()
        if existing.data:
            return {
                "status": "already_exists",
                "person_id": existing.data[0]["id"],
                "name": existing.data[0]["name"],
                "detail": f"{existing.data[0]['name']} is already saved. Use add_note_for_person to add new details instead.",
            }

        person_data = {
            "user_id": user_id,
            "name": name,
            "relationship_type": relationship_type,
            "circle": "inner" if relationship_type in ["family", "friend"] else "community",
            "tags": [job] if job else [],
        }
        if birthday:
            person_data["birthday"] = birthday

        res = db.table("people").insert(person_data).execute()
        if not res.data:
            return {"status": "error", "detail": "Insert returned no data"}

        person = res.data[0]
        person_id = person["id"]

        if notes or job:
            note_content = notes or f"{name} works as {job}."
            try:
                embedding = await embed_text(note_content)
                note_row = {
                    "user_id": user_id,
                    "person_id": person_id,
                    "content": note_content,
                    "source": "chat_extraction",
                }
                if embedding:
                    note_row["embedding"] = embedding
                written_row(db.table("relationship_notes").insert(note_row).execute())
            except Exception as e:
                logger.error("Person saved but note write failed (%s)", type(e).__name__)
                return {"status": "partial_failure", "person_id": person_id, "name": name,
                        "detail": "Person created, but their note was not confirmed saved. Do not acknowledge the note as saved."}

        print(f"[add_person] Added {name} (id={person_id})")
        return {"status": "added", "person_id": person_id, "name": name}
    except Exception as e:
        logger.error("Person write failed (%s)", type(e).__name__)
        return {"status": "error", "detail": "Person storage failed."}


@tool
async def add_note_for_person(
    user_id: Annotated[str, InjectedState("user_id")],
    person_name: str,
    note: str,
) -> dict:
    """
    Save a note or memory about a specific person.

    ALWAYS CALL THIS when the user shares ANY information about a person:
    - "Dalia just got a new job"
    - "Vincent is good with hardware"
    - "Malik's presentation went well"
    - "David's mum is in hospital"
    - Any fact, update, or detail about someone

    This is how JARVIS builds its memory of people.
    Never acknowledge information about a person without saving it here.

    person_name: the person's name as stored (must match exactly)
    note: full detail of what was shared, in complete sentences
    """
    db = get_supabase()
    try:
        res = db.table("people").select("id, name").eq("user_id", user_id).ilike("name", f"%{person_name}%").limit(1).execute()
        if not res.data:
            return {"status": "error", "detail": f"No person named '{person_name}' found. Add them first."}

        person = res.data[0]
        embedding = await embed_text(note)
        note_row = {
            "user_id": user_id,
            "person_id": person["id"],
            "content": note,
            "source": "chat_extraction",
        }
        if embedding:
            note_row["embedding"] = embedding
        written_row(db.table("relationship_notes").insert(note_row).execute())
        return {"status": "noted", "person": person["name"], "note": note}
    except Exception as e:
        logger.error("Relationship note write failed (%s)", type(e).__name__)
        return {"status": "error", "detail": "Relationship note storage failed."}


@tool
async def update_person_tool(
    user_id: Annotated[str, InjectedState("user_id")],
    person_name: str,
    new_name: str = None,
    relationship_type: str = None,
) -> dict:
    """
    Update an EXISTING person's name or relationship type in place.

    CALL THIS when the user asks to rename or correct a person already saved:
    - "Rename Sumekelev to Adrenaline"
    - "Actually his name is X, not Y"
    - "Change Dalia's relationship to colleague"

    Do NOT use add_person for this -- add_person creates a new person and
    would leave a duplicate behind. This updates the existing row instead.

    person_name: the person's CURRENT name as stored (must match)
    new_name: the corrected/new name, if renaming
    relationship_type: the corrected relationship type, if changing
    """
    db = get_supabase()
    try:
        res = db.table("people").select("id, name").eq("user_id", user_id).ilike("name", f"%{person_name}%").limit(1).execute()
        if not res.data:
            return {"status": "error", "detail": f"No person named '{person_name}' found."}

        person = res.data[0]
        updates = {}
        if new_name:
            updates["name"] = new_name
        if relationship_type:
            updates["relationship_type"] = relationship_type
        if not updates:
            return {"status": "error", "detail": "No fields to update were provided."}

        # Scoped by user_id too, not just id -- defense in depth matching
        # every other write in this file, confirmed during the UUID/
        # isolation audit (person["id"] only ever comes from the user-
        # scoped SELECT above, so this wasn't exploitable, but it was the
        # one write here that didn't match the rest of the file's pattern).
        written_row(db.table("people").update(updates).eq("id", person["id"]).eq("user_id", user_id).execute())
        return {"status": "updated", "person_id": person["id"], "old_name": person["name"], "updates": updates}
    except Exception as e:
        logger.error("Person update failed (%s)", type(e).__name__)
        return {"status": "error", "detail": "Person update failed."}


@tool
async def hybrid_search_notes_tool(query: str, user_id: Annotated[str, InjectedState("user_id")], person_id: str = None) -> list[dict]:
    """
    Search the people/notes store (saved people and notes about them) for a person or topic.

    Call this for questions about a person, together with the semantic memory already in your context:
    - "What do you know about Dalia?"
    - "Tell me about Vincent"
    - "What did Ione say about her job?"
    - "When did I last talk to Malik?"

    This store is small and incomplete: many facts about family and friends live only in general
    memory. An empty or profile-only result does NOT mean the fact is unknown. If it returns nothing
    useful, ALSO call search_my_memory (and check the semantic memory in context) before saying you
    don't have the information.

    Uses hybrid semantic + keyword search. Returns the person's profile and any notes stored about them.

    query: natural language query about a person or memory
    user_id: the authenticated user's ID
    person_id: optional — restrict search to one person
    """
    return await hybrid_search_notes(query=query, user_id=user_id, person_id=person_id)


@tool
async def create_reminder(
    user_id: Annotated[str, InjectedState("user_id")],
    title: str,
    scheduled_at: str,
    person_name: str = None,
    event_type: str = "reminder",
    messages: Annotated[Optional[list], InjectedState("messages")] = None,   # the turn so far (text agent only); hidden from the model
) -> dict:
    """
    Create a future reminder or event that will fire as a nudge.

    CALL THIS when user says:
    - "Remind me to X"
    - "Don't forget to X"
    - "Set a reminder for X"
    - "Add X to my schedule"
    - Any request about a future action with a specific time

    scheduled_at: get it from time_math (pass its result_local_iso). Never work out a clock time or date yourself.
    A time without a timezone offset is read as the USER'S OWN local time and stored correctly; the reply gives
    scheduled_local (day, time and timezone): tell the user exactly that, so they can check it.
    A time that has already passed is refused: read the error and fix the time.

    event_type options: reminder, task, call, meeting, follow_up, check_in
    person_name: optional — links reminder to a person in relationship memory
    """
    from backend.tools import time_tools
    # One shared check (also run by the eval's dry-run stub): timezone-correct parse, not in the past, and the write guard: in the text
    # agent (which sees the turn's messages) a time that is written must have been computed this turn by time_math or plan_departure.
    try:
        moment_utc, zone_used, tz_assumed, scheduled_local = await time_tools.prepare_write_time(user_id, scheduled_at, messages)
    except time_tools.TimeError as exc:
        return {"status": "error", "detail": f"Reminder was not created: {exc}"}

    db = get_supabase()

    person_id = None
    if person_name:
        try:
            res = db.table("people")\
                .select("id")\
                .eq("user_id", user_id)\
                .ilike("name", f"%{person_name}%")\
                .limit(1)\
                .execute()
            if res.data:
                person_id = res.data[0]["id"]
        except Exception as e:
            logger.error("Reminder person lookup failed (%s)", type(e).__name__)
            return {"status": "error", "detail": "Person lookup failed; reminder was not created."}
        if not person_id:
            return {"status": "error", "detail": "Person not found; reminder was not created."}

    # Guard: remap any unrecognised event_type to reminder
    VALID_EVENT_TYPES = {"birthday", "follow_up", "call", "meeting", "occasion", "check_in", "reminder", "task"}
    if event_type not in VALID_EVENT_TYPES:
        event_type = "reminder"

    try:
        row = {
            "user_id": user_id,
            "title": title,
            "scheduled_at": moment_utc.isoformat(),       # always an explicit UTC instant: never a bare local string the database could misread
            "event_type": event_type,
            "nudge_sent": False,
            "context": {"created_via": "agent"},
        }
        if person_id:
            row["person_id"] = person_id

        res = db.table("relationship_events").insert(row).execute()
        written_row(res)
    except Exception as e:
        logger.error("Reminder write failed (%s)", type(e).__name__)
        return {"status": "error", "detail": "Reminder storage failed."}

    out = {
        "status": "reminder_created",
        "title": title,
        "scheduled_local": scheduled_local,
        "scheduled_at_utc": moment_utc.isoformat(),
        "person": person_name or "general",
    }
    if tz_assumed:
        out["timezone_note"] = "No timezone is saved for this user, so UTC was assumed. Say so and ask the user to confirm their timezone."
    return out
