from datetime import datetime, timezone, timedelta
from backend import notify
from backend.db.postgres import get_supabase
from backend.ownership import written_row
import logging

logger = logging.getLogger(__name__)


async def evaluate_nudges(world_state: dict, user_id: str) -> list[dict]:
    """Evaluate all nudge conditions and persist any that fire."""
    db = get_supabase()
    nudges = []
    now = datetime.now(timezone.utc)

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

    # --- GOALS ---
    goals = world_state.get("goals", {}).get("active_goals", [])
    for goal in goals:
        last_touched = goal.get("last_touched_at")
        if last_touched:
            try:
                last_dt = datetime.fromisoformat(last_touched.replace("Z", "+00:00"))
                days_stale = (now - last_dt).days
                if days_stale >= 7 and goal.get("id"):          # keyed by goal id; a goal without one cannot be deduped, so it is skipped
                    nudges.append({
                        "user_id": user_id,
                        "goal_id": goal["id"],
                        "nudge_type": "goal",
                        "message": f"You haven't made progress on '{goal.get('title', 'a goal')}' in {days_stale} days. Want to pick it up?",
                        "priority": "low" if days_stale < 14 else "medium",
                    })
            except Exception:
                pass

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
