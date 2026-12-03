"""
JARVIS Maps Tools — powered by TomTom APIs (no billing required, real traffic data).
"""
import os
import math
from typing import Annotated
import httpx
from datetime import date as date_type, datetime
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from backend.db.cache import cache_get
from backend.db.postgres import get_supabase

TOMTOM_DAILY_LIMIT = 80  # calls per user per day


async def _check_and_increment_tomtom(user_id: str) -> bool:
    """
    Returns True if allowed, False if daily limit reached.
    Checks BEFORE incrementing to avoid race-condition off-by-one.
    Fails open on DB error.
    """
    db = get_supabase()
    today = date_type.today().isoformat()
    try:
        res = db.table("api_usage") \
            .select("tomtom_calls") \
            .eq("user_id", user_id) \
            .eq("date", today) \
            .maybe_single() \
            .execute()
        # maybe_single() returns None (not a response object with .data=None)
        # when zero rows match -- confirmed via direct testing against this
        # Supabase client version.
        current = res.data["tomtom_calls"] if res and res.data else 0
        if current >= TOMTOM_DAILY_LIMIT:
            print(f"[maps] Rate limit: {user_id} at {current}/{TOMTOM_DAILY_LIMIT} today")
            return False
        db.rpc("increment_tomtom_usage", {"p_user_id": user_id, "p_date": today}).execute()
        return True
    except Exception as e:
        print(f"[maps] Rate limit check error (allowing): {e}")
        return True


def _haversine(lat1, lng1, lat2, lng2) -> int:
    R = 6371000
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(dlng / 2) ** 2)
    return int(R * 2 * math.asin(math.sqrt(a)))


async def _get_user_location(user_id: str):
    ws = await cache_get(user_id)
    if not ws:
        return None, None
    loc = ws.get("location", {})
    lat = loc.get("lat") or ws.get("_meta", {}).get("lat")
    lng = loc.get("lng") or ws.get("_meta", {}).get("lng")
    return lat, lng


@tool
async def find_nearby_places(
    user_id: Annotated[str, InjectedState("user_id")],
    query: str,
    radius: int = 3000,
) -> list:
    """
    Find any nearby place using TomTom Places Search API.

    ALWAYS use this when user asks to find ANYTHING nearby.
    The query accepts natural language — restaurant, church, suya spot,
    mechanic, pharmacy, Shoprite, ATM, hotel, fuel station, etc.

    Examples:
    - "find a restaurant near me"   → query="restaurant"
    - "find a church near me"       → query="church"
    - "find a Shoprite nearby"      → query="Shoprite"
    - "find somewhere to buy suya"  → query="suya"
    - "find a mechanic"             → query="mechanic"
    - "find an ATM"                 → query="ATM"
    - "find a pharmacy"             → query="pharmacy"

    Args:
        user_id: The user's UUID
        query: Natural language description of what to find
        radius: Search radius in meters (default 3000 = 3km)
    """
    api_key = os.getenv("TOMTOM_API_KEY")
    if not api_key:
        return [{"error": "TomTom API key not configured"}]

    if not await _check_and_increment_tomtom(user_id):
        return [{"error": "You've used your daily map searches. Limit resets at midnight. Try asking me something else!"}]

    lat, lng = await _get_user_location(user_id)
    if not lat:
        return [{"error": "Location not available"}]

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            # POI search — best for typed places (restaurant, ATM, etc.)
            r = await client.get(
                f"https://api.tomtom.com/search/2/poiSearch/{query}.json",
                params={
                    "key": api_key,
                    "lat": lat,
                    "lon": lng,
                    "radius": radius,
                    "limit": 8,
                    "language": "en-GB",
                    "countrySet": "NG",
                },
            )
            data = r.json()
            raw = data.get("results", [])

            # Fallback: fuzzy search (handles brand names, custom queries)
            if not raw:
                r2 = await client.get(
                    f"https://api.tomtom.com/search/2/search/{query}.json",
                    params={
                        "key": api_key,
                        "lat": lat,
                        "lon": lng,
                        "radius": radius,
                        "limit": 8,
                        "language": "en-GB",
                        "countrySet": "NG",
                    },
                )
                raw = r2.json().get("results", [])

        results = []
        for item in raw:
            pos = item.get("position", {})
            p_lat = pos.get("lat")
            p_lng = pos.get("lon")
            if not p_lat or not p_lng:
                continue
            dist = item.get("dist") or _haversine(lat, lng, p_lat, p_lng)
            dist_str = f"{round(dist / 1000, 1)} km" if dist >= 1000 else f"{int(dist)} m"
            poi = item.get("poi", {})
            address = item.get("address", {})
            name = poi.get("name") or address.get("freeformAddress", "Unknown")
            results.append({
                "name": name,
                "lat": p_lat,
                "lng": p_lng,
                "distance_m": int(dist),
                "distance_str": dist_str,
                "address": address.get("freeformAddress", ""),
                "phone": poi.get("phone", ""),
                "category": (poi.get("categories") or [""])[0],
                "display": f"{name} — {dist_str}",
            })

        results.sort(key=lambda x: x["distance_m"])
        return results

    except Exception as e:
        print(f"[maps] find_nearby_places error: {e}")
        return [{"error": str(e)}]


async def _resolve_origin(user_id: str, origin: str):
    """(lat, lng, label) or (None, None, error message the model can read). 'current' = the last known location; 'home' / 'work' = the saved ones."""
    which = (origin or "current").strip().lower()
    if which in ("home", "work"):
        try:
            res = get_supabase().table("users").select("home_lat,home_lng,home_address,work_lat,work_lng,work_address").eq("id", user_id).maybe_single().execute()
            d = res.data if res and res.data else {}
        except Exception:
            return None, None, "Could not read the saved places."
        lat, lng = d.get(f"{which}_lat"), d.get(f"{which}_lng")
        if lat is None or lng is None:
            return None, None, f"No {which} location is saved. Tell the user it is not recorded and offer to save it; do not guess one."
        return lat, lng, d.get(f"{which}_address") or which.capitalize()
    lat, lng = await _get_user_location(user_id)
    if not lat:
        return None, None, "Location not available"
    return lat, lng, "Your current location"


def route_time_params(depart_at: str, arrive_by: str, zone_name, now_utc):
    """TomTom parameters + a plain statement of what the estimate is based on. Both empty = live traffic right now.
    A time without an offset is the user's own local time. Raises time_tools.TimeError (a readable message)."""
    from backend.tools import time_tools
    if depart_at and arrive_by:
        raise time_tools.TimeError("Give either depart_at_local or arrive_by_local, not both.")
    value = depart_at or arrive_by
    if not value:
        return {}, "live traffic right now"
    moment, zone_used, _ = time_tools.parse_when(value, zone_name, now_utc)
    local = moment.astimezone(time_tools.get_zone(zone_name)[0])
    key = "departAt" if depart_at else "arriveAt"
    when = time_tools.describe(local, zone_used)
    basis = (f"predicted from typical traffic for departing at {when}; not live" if depart_at
             else f"predicted from typical traffic for arriving at {when}; not live")
    return {key: local.isoformat()}, basis


@tool
async def get_route_and_traffic(
    user_id: Annotated[str, InjectedState("user_id")],
    destination_lat: float,
    destination_lng: float,
    destination_label: str = "destination",
    mode: str = "car",
    origin: str = "current",
    depart_at_local: str = "",
    arrive_by_local: str = "",
) -> dict:
    """
    Get a traffic-aware route using TomTom Routing API: live traffic now, or a prediction for a future time.

    ALWAYS use this for travel time and directions questions:
    - "how long to get to work?"
    - "how do I get home from here?"
    - "directions to [place]"
    - "is there traffic on my way?"
    - "should I leave now or wait?"

    Args:
        user_id: The user's UUID
        destination_lat: Destination latitude
        destination_lng: Destination longitude
        destination_label: Human-readable destination name (e.g. "Work", "Home")
        mode: car, pedestrian, bicycle, motorcycle
        origin: where the trip starts: "current" (default), "home" or "work" (the saved places). When the user says "from home", pass "home".
        depart_at_local: set this when the question is about a FUTURE departure ("leave at 7:30 tomorrow"); an ISO time from time_math.
        arrive_by_local: set this when the user must ARRIVE by a time ("be at work by 8:30 tomorrow"); the tool then returns the
            departure time that gets them there, and the prediction for that hour. Use this instead of guessing the drive time.
        Leave both empty for "now". Never present live traffic as what tomorrow will be: read `basis` and say what the number is based on.

    The result includes `basis` (what the estimate is based on), `departure_local` and `arrival_local` when known, and `origin_label`.
    """
    api_key = os.getenv("TOMTOM_API_KEY")
    if not api_key:
        return {"error": "TomTom API key not configured"}

    from backend.tools import time_tools
    try:
        time_params, basis = route_time_params(depart_at_local, arrive_by_local, await time_tools.user_timezone(user_id), time_tools.utc_now())
    except time_tools.TimeError as exc:
        return {"error": str(exc)}

    lat, lng, origin_label = await _resolve_origin(user_id, origin)
    if lat is None:
        return {"error": origin_label}

    if not await _check_and_increment_tomtom(user_id):
        return {"error": "You've used your daily map searches. Limit resets at midnight. Try asking me something else!"}

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(
                f"https://api.tomtom.com/routing/1/calculateRoute/"
                f"{lat},{lng}:{destination_lat},{destination_lng}/json",
                params={
                    "key": api_key,
                    "travelMode": mode,
                    "traffic": "true",
                    "routeType": "fastest",
                    "computeTravelTimeFor": "all",
                    **time_params,
                },
            )
            if r.status_code != 200:
                print(f"[maps] TomTom routing HTTP {r.status_code}: {r.text[:200]}")
                return {"error": "Route not available", "duration_minutes": None}
            data = r.json()

        routes = data.get("routes", [])
        if not routes:
            return {"error": "No route found", "duration_minutes": None}

        summary = routes[0].get("summary", {})
        duration_s          = summary.get("travelTimeInSeconds", 0)
        duration_no_traffic = summary.get("noTrafficTravelTimeInSeconds", duration_s)
        distance_m          = summary.get("lengthInMeters", 0)

        minutes            = int(duration_s / 60)
        minutes_no_traffic = int(duration_no_traffic / 60)
        km                 = round(distance_m / 1000, 1)
        delay              = minutes - minutes_no_traffic

        predicted = bool(time_params)          # a future time: typical traffic for that hour, not what the roads are doing now
        if delay > 15:
            traffic_status = f"Heavy traffic — {delay} min delay"
            advice = (
                f"Traffic is typically heavy at that time — {minutes} min vs {minutes_no_traffic} min without traffic. Allow extra time."
                if predicted else
                f"Traffic is bad right now — {minutes} min vs {minutes_no_traffic} min without traffic. "
                f"Consider waiting 30-60 min or leaving now if you can't wait."
            )
        elif delay > 5:
            traffic_status = f"Moderate traffic — {delay} min delay"
            advice = (f"Some traffic is typical then. Expect about {minutes} min to {destination_label}." if predicted
                      else f"Some traffic on your route. Expect {minutes} min to {destination_label}.")
        else:
            traffic_status = "Light traffic"
            advice = (f"Roads are typically clear then. About {minutes} min to {destination_label}." if predicted
                      else f"Roads are clear. About {minutes} min to {destination_label}.")

        # Extract waypoints from route leg points
        waypoints = []
        for leg in routes[0].get("legs", []):
            for pt in leg.get("points", []):
                waypoints.append([pt["latitude"], pt["longitude"]])

        # Downsample to 100 points max for map performance
        if len(waypoints) > 100:
            step = max(1, len(waypoints) // 100)
            waypoints = waypoints[::step]
            # Always keep destination
            if waypoints[-1] != [destination_lat, destination_lng]:
                waypoints.append([destination_lat, destination_lng])

        if not waypoints:
            waypoints = [[lat, lng], [destination_lat, destination_lng]]

        result = {
            "duration_minutes": minutes,
            "duration_no_traffic_minutes": minutes_no_traffic,
            "traffic_delay_minutes": delay,
            "distance_km": km,
            "traffic_status": traffic_status,
            "advice": advice,
            "basis": basis,
            "origin_label": origin_label,
        }
        # The route's own departure/arrival times, in the user's timezone (for arrive_by_local this IS the answer to "when do I leave").
        zone_name = await time_tools.user_timezone(user_id)
        zone = time_tools.get_zone(zone_name)[0]
        for field, label in (("departureTime", "departure_local"), ("arrivalTime", "arrival_local")):
            raw = summary.get(field)
            if raw:
                try:
                    result[label] = time_tools.describe(datetime.fromisoformat(raw).astimezone(zone), zone.key)
                    result[label + "_iso"] = datetime.fromisoformat(raw).astimezone(zone).isoformat()
                except ValueError:
                    pass
        if time_params:
            result["note"] = ("This is a prediction from typical traffic for that time, not live traffic. Say so. "
                              "To pick when to leave with a buffer, call time_math with offsets_minutes on departure_local_iso.")
        # The bulky map data goes last, so the facts a person (and a log) needs come first.
        result["waypoints"] = waypoints
        result["origin"] = {"lat": lat, "lng": lng}
        result["destination"] = {"lat": destination_lat, "lng": destination_lng, "label": destination_label}
        result["summary"] = f"{minutes} min with traffic ({km} km) — {traffic_status}"
        return result

    except Exception as e:
        print(f"[maps] get_route_and_traffic error: {e}")
        return {"error": str(e), "duration_minutes": None}


@tool
async def check_traffic_to_saved_location(
    user_id: Annotated[str, InjectedState("user_id")],
    location_type: str = "work",
) -> dict:
    """
    Check current traffic conditions to a saved location (home or work).

    CALL THIS for proactive traffic warnings and planning:
    - "how's traffic to work?"
    - "should I leave for work now?"
    - "is it a good time to head home?"
    - "traffic update"
    - "how long to get home?"
    - "am I going to be late?"

    Args:
        user_id: The user's UUID
        location_type: "home" or "work"
    """
    db = get_supabase()
    try:
        res = db.table("users")\
            .select("home_lat,home_lng,home_address,work_lat,work_lng,work_address")\
            .eq("id", user_id)\
            .maybe_single()\
            .execute()

        if not res or not res.data:
            return {"error": "No saved locations found"}

        d = res.data
        if location_type == "work":
            dest_lat   = d.get("work_lat")
            dest_lng   = d.get("work_lng")
            dest_label = d.get("work_address") or "Work"
        else:
            dest_lat   = d.get("home_lat")
            dest_lng   = d.get("home_lng")
            dest_label = d.get("home_address") or "Home"

        if not dest_lat or not dest_lng:
            return {
                "error": (
                    f"No {location_type} location saved. "
                    f"Tell me your {location_type} address to save it."
                )
            }

        result = await get_route_and_traffic.ainvoke({
            "user_id": user_id,
            "destination_lat": dest_lat,
            "destination_lng": dest_lng,
            "destination_label": dest_label,
            "mode": "car",
        })
        result["destination_type"] = location_type
        return result

    except Exception as e:
        return {"error": str(e)}


@tool
async def search_place_by_name(
    user_id: Annotated[str, InjectedState("user_id")],
    place_name: str,
) -> dict:
    """
    Search for a specific named place and get its coordinates.

    Use when user mentions a specific place by name and wants
    directions to it or wants to know where it is:
    - "how do I get to Blenco Supermarket?"
    - "where is City General Hospital?"
    - "find Acme Corp Main branch"

    After getting coordinates, pass them to get_route_and_traffic
    to give the user directions.

    Args:
        user_id: The user's UUID
        place_name: The name of the place to find
    """
    api_key = os.getenv("TOMTOM_API_KEY")
    if not api_key:
        return {"error": "TomTom API key not configured"}

    if not await _check_and_increment_tomtom(user_id):
        return {"error": "You've used your daily map searches. Limit resets at midnight. Try asking me something else!"}

    lat, lng = await _get_user_location(user_id)

    try:
        params: dict = {
            "key": api_key,
            "limit": 1,
            "countrySet": "NG",
            "language": "en-GB",
        }
        if lat:
            params["lat"] = lat
            params["lon"] = lng
            params["radius"] = 50000

        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(
                f"https://api.tomtom.com/search/2/search/{place_name} Lagos.json",
                params=params,
            )
            data = r.json()

        results = data.get("results", [])
        if not results:
            return {"error": f"Could not find '{place_name}'"}

        p = results[0]
        pos = p.get("position", {})
        p_lat = pos.get("lat")
        p_lng = pos.get("lon")
        dist = p.get("dist") or (_haversine(lat, lng, p_lat, p_lng) if lat and p_lat else 0)
        dist_str = f"{round(dist / 1000, 1)} km away" if dist >= 1000 else f"{int(dist)} m away"

        poi = p.get("poi", {})
        address = p.get("address", {})

        return {
            "name": poi.get("name") or place_name,
            "lat": p_lat,
            "lng": p_lng,
            "address": address.get("freeformAddress", ""),
            "distance_str": dist_str,
            "distance_m": int(dist),
            "phone": poi.get("phone", ""),
        }

    except Exception as e:
        return {"error": str(e)}
