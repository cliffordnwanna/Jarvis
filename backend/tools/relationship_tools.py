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


# The people table accepts only these five types (live check constraint). Everything else people say is mapped, and the exact word is kept
# in a note. A word outside the map used to reach the insert, which the constraint refused with no reason (voice, 2026-12-14: "my wife").
RELATIONSHIP_TYPES = ("friend", "family", "colleague", "mentor", "acquaintance")
RELATIONSHIP_WORDS = {
    "family": ("wife", "husband", "spouse", "partner", "fiance", "fiancee", "fiancé", "fiancée", "girlfriend", "boyfriend", "mum", "mom", "mother",
               "dad", "father", "parent", "son", "daughter", "child", "kid", "sister", "brother", "sibling", "cousin", "uncle", "aunt", "auntie",
               "niece", "nephew", "grandma", "grandmother", "grandpa", "grandfather", "grandparent", "in-law", "mother-in-law", "father-in-law",
               "sister-in-law", "brother-in-law", "stepmother", "stepfather", "stepsister", "stepbrother", "twin", "relative", "family"),
    "colleague": ("boss", "manager", "coworker", "co-worker", "colleague", "teammate", "team mate", "employee", "report", "direct report",
                  "supervisor", "client", "customer", "business partner", "cofounder", "co-founder", "work friend", "intern", "contractor"),
    "mentor": ("mentor", "coach", "teacher", "tutor", "lecturer", "professor", "pastor", "adviser", "advisor"),
    "friend": ("friend", "best friend", "bestie", "buddy", "classmate", "coursemate", "roommate", "flatmate", "neighbour", "neighbor"),
    "acquaintance": ("acquaintance", "contact", "plumber", "electrician", "mechanic", "doctor", "dentist", "landlord", "tailor", "driver", "barber"),
}
SPOUSE_WORDS = ("wife", "husband", "spouse", "partner", "fiance", "fiancee", "fiancé", "fiancée", "girlfriend", "boyfriend")


def normalise_relationship(value: str | None) -> tuple[str | None, str | None]:
    """(allowed type, the exact word if it was mapped) or (None, word) when it cannot be mapped."""
    word = re.sub(r"^(?:my|the|a|an)\s+", "", (value or "friend").strip().lower())
    if word in RELATIONSHIP_TYPES:
        return word, None
    for kind, words in RELATIONSHIP_WORDS.items():
        if word in words:
            return kind, word
    return None, word


def _norm_name(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", "", (text or "").lower())).strip()


def same_person_name(a: str, b: str) -> bool:
    """'Nnenna' and 'Nnenna Okafor' and 'nnenna' are the same saved person; 'Ann' and 'Anna' are not."""
    x, y = _norm_name(a), _norm_name(b)
    if not x or not y:
        return False
    if x == y:
        return True
    xs, ys = x.split(), y.split()
    return (len(xs[0]) >= 3 and xs[0] == ys[0]) or (len(x) >= 4 and f" {x} " in f" {y} ") or (len(y) >= 4 and f" {y} " in f" {x} ")


async def _known_by_relationship(user_id: str, word: str, people: list[dict]) -> list[dict]:
    """Saved people already recorded with this relationship (a note, or a stored memory naming them with the word): 'my wife' when a spouse is
    already known. Read-only; any failure means 'none found' (the name check above still runs)."""
    if word not in SPOUSE_WORDS:
        return []
    found: dict[str, dict] = {}
    spouse = re.compile(r"\b(" + "|".join(map(re.escape, SPOUSE_WORDS)) + r")\b", re.I)
    try:
        rows = get_supabase().table("relationship_notes").select("person_id, content").eq("user_id", user_id).execute().data or []
        ids = {r["person_id"] for r in rows if r.get("person_id") and spouse.search(r.get("content") or "")}
        for p in people:
            if p["id"] in ids:
                found[p["id"]] = p
    except Exception as exc:
        logger.warning("[add_person] note lookup failed (%s)", type(exc).__name__)
    try:
        from backend.memory.mem0_client import search_deduped
        hits = await asyncio.to_thread(lambda: search_deduped(f"my {word}", user_id, 5).get("results", []))
        for h in hits:
            text = (h.get("memory") or "").lower()
            if not spouse.search(text):
                continue
            for p in people:
                first = _norm_name(p.get("name", "")).split(" ")[0]
                if first and len(first) >= 3 and re.search(rf"\b{re.escape(first)}\b", text):
                    found[p["id"]] = p
    except Exception as exc:
        logger.warning("[add_person] memory lookup failed (%s)", type(exc).__name__)
    return list(found.values())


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

    relationship_type: the word the user used (wife, sister, boss, friend, mentor, ...); it is stored as friend, family, colleague, mentor or
    acquaintance and the exact word is kept in a note.
    notes: any details about them (role, context, how you know them)
    birthday: ISO format YYYY-MM-DD if mentioned
    job: their profession or role

    After adding, immediately call add_note_for_person if any details were shared.
    """
    db = get_supabase()
    name = (name or "").strip()
    kind, word = normalise_relationship(relationship_type)
    if not name:
        return {"status": "refused", "reason": "no_name", "detail": "No name was given. Ask the user for the person's name."}
    if normalise_relationship(name)[0]:                # "wife", "my sister", "friend": a relationship word, not a name
        return {"status": "refused", "reason": "name_is_a_relationship",
                "detail": f"'{name}' is a relationship, not a name. Search the people store and memory for it; if nobody is found, ask for the real name."}
    if kind is None:
        return {"status": "refused", "reason": "unknown_relationship",
                "detail": f"'{word}' is not a relationship JARVIS can store. Use one of: {', '.join(RELATIONSHIP_TYPES)}, or a word like wife, boss, cousin."}
    try:
        people = db.table("people").select("id, name, relationship_type").eq("user_id", user_id).execute().data or []
        same = [p for p in people if same_person_name(p.get("name", ""), name)]
        if same:
            p = same[0]
            out = {"status": "already_exists", "person_id": p["id"], "name": p["name"],
                   "detail": f"{p['name']} is already saved. Do not add them again; use add_note_for_person for new details."}
            if word:
                out["detail"] += f" If they are the user's {word}, add that as a note."
            return out
        if word:
            known = await _known_by_relationship(user_id, word, people)
            if known:
                names = ", ".join(p["name"] for p in known)
                return {"status": "possible_duplicate", "reason": "relationship_already_recorded", "existing": [p["name"] for p in known],
                        "detail": f"Your memory already has {names} as the user's {word}. Ask whether '{name}' is the same person "
                                  f"(then add_note_for_person on {known[0]['name']}) or someone else, before adding anyone."}

        person_data = {
            "user_id": user_id,
            "name": name,
            "relationship_type": kind,
            "circle": "inner" if kind in ["family", "friend"] else "community",
            "tags": [job] if job else [],
        }
        if birthday:
            person_data["birthday"] = birthday

        res = db.table("people").insert(person_data).execute()
        if not res.data:
            return {"status": "error", "reason": "insert_returned_nothing", "detail": "The person was not confirmed saved. Say so."}

        person = res.data[0]
        person_id = person["id"]

        exact = f"{name} is the user's {word}." if word else ""
        if notes or job or exact:
            note_content = " ".join(x for x in (exact, notes or (f"{name} works as {job}." if job else "")) if x)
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

        logger.info("[add_person] added (type=%s, word=%s)", kind, word or "-")
        return {"status": "added", "person_id": person_id, "name": name, "relationship_type": kind, **({"relationship_word": word} if word else {})}
    except Exception as e:
        logger.error("Person write failed (%s)", type(e).__name__)
        return {"status": "error", "reason": f"storage_failed:{type(e).__name__}",
                "detail": "The person was NOT saved (the database refused the write). Say so plainly; do not claim it was saved."}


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


def _human_texts(messages: list, n: int) -> list[str]:
    out = []
    for m in reversed(messages or []):
        if m.__class__.__name__ == "HumanMessage" or getattr(m, "type", "") == "human":
            c = getattr(m, "content", "")
            out.append(c if isinstance(c, str) else " ".join(p.get("text", "") for p in c if isinstance(p, dict)))
            if len(out) == n:
                break
    return out


# The user asked to be reminded (now, or in the message before: "set a reminder" ... "at 5pm"). A stated routine ("my gym time on Saturdays
# is 7am", 2026-12-14) is a fact for memory, not a reminder.
REMINDER_INTENT = re.compile(
    r"\b(?:remind(?:er|ers)?|don'?t\s+let\s+me\s+forget|alert\s+me|notify\s+me|ping\s+me|nudge\s+me|wake\s+me|alarm|"
    r"tell\s+me\s+(?:at|when|on|in)|schedule\s+(?:a|an|the)?\s*(?:call|reminder|task|follow[- ]?up)|follow\s+up\s+with)\b", re.I)


def reminder_requested(messages: Optional[list]) -> bool:
    """True when the owner's latest message, or the one before it, asks for a reminder. None (voice, direct calls): not checked here."""
    if messages is None:
        return True
    return any(REMINDER_INTENT.search(t or "") for t in _human_texts(messages, 2))


NOT_ASKED = ("Reminder was not created: the user did not ask to be reminded. A stated routine or habit (\"my gym time is 7am on Saturdays\") is a "
             "fact: save it to memory instead, and offer a reminder; create one only if they ask.")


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
    if not reminder_requested(messages):
        logger.info("[create_reminder] refused: no reminder asked (a stated routine is a memory fact)")
        return {"status": "not_created", "reason": "no_reminder_asked", "detail": NOT_ASKED}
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
