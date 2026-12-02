"""Task-level tools: whole goals whose STEPS are fixed, done in tested code instead of being re-composed by the model on every request.

Layering (see docs/TOOL_AGENT_ARCHITECTURE.md):
  primitives   route, clock, reminder          small, typed, each does one thing exactly
  task tools   plan_departure                  the sequence route -> departure -> buffer lives here, with the arithmetic and the timezone
  the model    chooses the goal, fills in the facts the user gave, explains the result, and takes the confirmed write

Why: given the primitives alone, the model got the sequence wrong in one of two runs (it subtracted the buffer from the ARRIVAL time, 08:20,
instead of from the route's departure time, 07:20), even though every individual tool was correct. Sequencing is the part a model should not
be re-deriving each time.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from backend.tools import time_tools


async def plan_departure_core(route_result: dict, arrive_by_local_iso: str, buffer_minutes: float, zone_name, now_utc, arrive_by_text: str) -> dict:
    """Pure part: from a route result (arrive_by was requested) work out the leave-by time. Separate from the tool so it is tested without a network."""
    if route_result.get("error"):
        return {"error": route_result["error"]}
    zone, _ = time_tools.get_zone(zone_name)
    drive = route_result.get("duration_minutes")
    dep_iso = route_result.get("departure_local_iso")
    if dep_iso:
        base_iso = dep_iso                                   # the route's own departure time for that arrival
    elif drive is not None:
        # No departure time in the response: arrival minus the predicted drive, still computed here, never by the model.
        arrive = time_tools.parse_when(arrive_by_local_iso, zone_name, now_utc)[0].astimezone(zone)
        base_iso = (arrive - timedelta(minutes=float(drive))).isoformat()
    else:
        return {"error": "The route had no travel time, so a leave-by time cannot be worked out."}
    base = time_tools.parse_when(base_iso, zone_name, now_utc, allow_past=True)[0].astimezone(zone)
    leave = base - timedelta(minutes=float(buffer_minutes))
    name = zone.key
    if leave < now_utc.astimezone(zone):
        return {"error": f"To arrive by {arrive_by_text} with a {buffer_minutes:g}-minute buffer you would have had to leave at {time_tools.describe(leave, name)}, which has already passed."}
    basis = route_result.get("basis", "")
    return {
        "arrive_by": arrive_by_text,
        "drive_minutes": drive,
        "drive_basis": basis,
        "departure_without_buffer": time_tools.describe(base, name),
        "departure_local_iso": base.isoformat(),
        "buffer_minutes": float(buffer_minutes),
        "leave_by": time_tools.describe(leave, name),
        "leave_by_local_iso": leave.isoformat(),
        "say_this": (f"The drive is about {drive} min ({basis}). To arrive by {arrive_by_text} with a {buffer_minutes:g}-minute buffer, "
                     f"leave by {time_tools.describe(leave, name)}."),
        "next_step": "If the user asked for a reminder, call create_reminder with scheduled_at = leave_by_local_iso, then tell them the exact time it returns.",
    }


@tool
async def plan_departure(
    user_id: Annotated[str, InjectedState("user_id")],
    destination_lat: float,
    destination_lng: float,
    arrive_by_time: str,
    arrive_by_day: str = "today",
    buffer_minutes: float = 10,
    destination_label: str = "destination",
    origin: str = "home",
    mode: str = "car",
) -> dict:
    """
    Work out WHEN TO LEAVE to arrive somewhere on time. Does the whole job: predicted drive time for that arrival time, the departure
    time, and the buffer. Use it for "be at work by 8:30", "what time should I leave", "I must arrive by 6pm".

    Do not combine get_route_and_traffic and time_math yourself for this: this tool already does it in the right order.
    The buffer is taken off the DEPARTURE time, not off the arrival time.

    arrive_by_time: "08:30", "8:30am", "18:00".   arrive_by_day: today | tomorrow | a weekday | YYYY-MM-DD.
    buffer_minutes: extra minutes the user wants in hand (default 10).
    destination_lat / destination_lng: the place's coordinates (the user's saved work/home coordinates are in the profile above;
    otherwise search_place_by_name first).   origin: "home" (default), "work" or "current".

    Returns `say_this` (quote it: it states the drive time, that it is a prediction when it is, and the exact leave-by time with its
    timezone) and `leave_by_local_iso` for create_reminder. If it returns an error, tell the user what it says; do not guess.
    """
    from backend.tools.maps_tools import get_route_and_traffic
    zone_name = await time_tools.user_timezone(user_id)
    now = time_tools.utc_now()
    try:
        arrive = time_tools.time_math_result(arrive_by_day, arrive_by_time, [], zone_name, now)
        if arrive["is_in_the_past"]:
            return {"error": f"{arrive['result']} has already passed. Ask the user which day they mean."}
        route = await get_route_and_traffic.coroutine(
            user_id=user_id, destination_lat=destination_lat, destination_lng=destination_lng, destination_label=destination_label,
            mode=mode, origin=origin, arrive_by_local=arrive["result_local_iso"],
        )
        return await plan_departure_core(route, arrive["result_local_iso"], buffer_minutes, zone_name, now, arrive["result"])
    except time_tools.TimeError as exc:
        return {"error": str(exc)}
