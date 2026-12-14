from datetime import datetime, timezone, timedelta
from backend import notify
from backend.db.postgres import get_supabase
from backend.ownership import written_row
import logging

logger = logging.getLogger(__name__)

GOAL_EVERY_DAYS = 7          # one nudge per goal at most this often
GOAL_STALE_DAYS = 7          # a goal untouched this long is stale
_URGENCY = {"high": 0, "medium": 1, "low": 2}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _goal_nudges_since(db, user_id: str, since: datetime) -> list[dict]:
    try:
        return db.table("nudge_history").select("subject_key, message, delivered_at").eq("user_id", user_id).eq("nudge_type", "goal") \
            .gte("delivered_at", since.isoformat()).execute().data or []
    except Exception as exc:
        logger.warning("[nudges] goal history unavailable (%s)", type(exc).__name__)
        return []


def _pick_stale_goal(db, user_id: str, goals: list[dict], now: datetime) -> tuple[dict, int] | None:
    """The ONE stale goal to nudge about now, or None (2026-12-14: 19 goal nudges in 7 days). Rules:
    no goal nudge yet in the last 24 hours; the goal itself not nudged in the last GOAL_EVERY_DAYS days (by subject key, or by its title in
    older rows written before subject keys); among the rest, the most urgent, then the longest untouched."""
    recent = _goal_nudges_since(db, user_id, now - timedelta(days=GOAL_EVERY_DAYS))
    if any(datetime.fromisoformat(str(r["delivered_at"]).replace("Z", "+00:00")) > now - timedelta(hours=24) for r in recent if r.get("delivered_at")):
        return None
    candidates = []
    for g in goals:
        try:
            days = (now - datetime.fromisoformat(str(g.get("last_touched_at")).replace("Z", "+00:00"))).days
        except Exception:
            continue
        if days < GOAL_STALE_DAYS or not g.get("id"):            # keyed by goal id; a goal without one cannot be deduped, so it is skipped
            continue
        title = (g.get("title") or "").strip()
        if any(r.get("subject_key") == f"goal:{g['id']}" or (title and f"'{title}'" in (r.get("message") or "")) for r in recent):
            continue
        candidates.append((_URGENCY.get(g.get("urgency"), 1), -days, g))
    if not candidates:
        return None
    _, neg_days, g = sorted(candidates, key=lambda c: (c[0], c[1]))[0]
    return g, -neg_days


async def evaluate_nudges(world_state: dict, user_id: str) -> list[dict]:
    """Evaluate all nudge conditions and persist any that fire."""
    db = get_supabase()
    nudges = []
    now = _now()

    # --- WEATHER ---
    weather = world_state.get("environment", {}).get("weather", {})
    rain_prob_1h = weather.get("forecast_1h_rain_prob", 0) or 0
    rain_prob_3h = weather.get("forecast_3h_rain_prob", 0) or 0
    if max(rain_prob_1h, rain_prob_3h) > 0.6:
        pct = int(max(rain_prob_1h, rain_prob_3h) * 100)
        nudges.append({
            "user_id": user_id,
            "nudge_type": "weather",
            "message": f"Rain likely in the next few hours ({pct}% chance). Take an umbrella.",
            "priority": "high",
        })

    # --- GOALS: at most one a day, the most important stale goal, each goal at most weekly ---
    picked = _pick_stale_goal(db, user_id, world_state.get("goals", {}).get("active_goals", []) or [], now)
    if picked:
        goal, days_stale = picked
        nudges.append({
            "user_id": user_id,
            "goal_id": goal["id"],
            "nudge_type": "goal",
            "message": f"You haven't made progress on '{goal.get('title', 'a goal')}' in {days_stale} days. Want to pick it up?",
            "priority": "low" if days_stale < 14 else "medium",
        })

    # --- RELATIONSHIP: BIRTHDAYS ---
    try:
        people_res = db.table("people") \
            .select("id, name, birthday, last_contacted_at, strength_signal, contact_frequency_days") \
            .eq("user_id", user_id) \
            .not_.is_("birthday", "null") \
            .execute()

        for person in (people_res.data or []):
            if not person.get("birthday"):
                continue
            try:
                bday = datetime.strptime(person["birthday"], "%Y-%m-%d")
                now_naive = now.replace(tzinfo=None)
                this_year_bday = bday.replace(year=now.year)
                if this_year_bday < now_naive:
                    this_year_bday = this_year_bday.replace(year=now.year + 1)
                days_until = (this_year_bday - now_naive).days
                if days_until in [7, 2, 1, 0]:
                    label = "today" if days_until == 0 else f"in {days_until} day{'s' if days_until > 1 else ''}"
                    nudges.append({
                        "user_id": user_id,
                        "nudge_type": "relationship_birthday",
                        "person_id": person["id"],
                        "message": f"{person['name']}'s birthday is {label}. Send them a message.",
                        "priority": "high" if days_until <= 1 else "medium",
                    })
            except Exception:
                pass

        # "relationship_cooling" nudges are no longer generated: one row per cooling contact every day buried the bell
        # (326 undismissed rows). The strength signal itself is still kept and shown elsewhere (people list, briefing).
    except Exception:
        pass

    # Birthdays go through notify() with subject person:<id>, the same subject scheduler.check_birthdays uses, so the two paths write one
    # nudge per person per local day (their wording differs, which is why the message-based check below never caught the double).
    # Stale goals go through notify() with subject goal:<id> (kind 'goal', counts toward the daily cap).
    # Weather nudges keep the 24h same-message check.
    inserted = []
    for nudge in nudges:
        if nudge["nudge_type"] in ("relationship_birthday", "goal"):
            if nudge["nudge_type"] == "goal":
                goal_id = nudge.pop("goal_id")
                result = notify.notify(user_id, "goal", f"goal:{goal_id}", nudge["message"], nudge["priority"], db=db, now=now)
            else:
                result = notify.notify(user_id, "relationship_birthday", f"person:{nudge['person_id']}", nudge["message"], nudge["priority"],
                                       person_id=nudge["person_id"], db=db, now=now)
            if result.status == "created":
                inserted.append(nudge)
            continue
        try:
            recent = db.table("nudge_history") \
                .select("id") \
                .eq("user_id", user_id) \
                .eq("nudge_type", nudge["nudge_type"]) \
                .eq("message", nudge["message"]) \
                .gte("delivered_at", (now - timedelta(hours=24)).isoformat()) \
                .limit(1) \
                .execute()
            if not recent.data:
                written_row(db.table("nudge_history").insert({
                    **nudge,
                    "delivered_at": now.isoformat(),
                }).execute())
                inserted.append(nudge)
        except Exception as exc:
            logger.error("Nudge persistence failed (%s)", type(exc).__name__)

    return inserted
