from fastapi import Request
from fastapi.responses import JSONResponse
from collections import defaultdict
from datetime import datetime, timedelta
import asyncio

_request_counts: dict = defaultdict(list)
_lock = asyncio.Lock()

# 60 requests per minute per IP
# Voice endpoint gets more headroom — 120/min
LIMITS = {
    "default": (60, 60),
    "/voice": (120, 60),
    "/speech": (20, 60),     # /transcribe and /speak: 20 per minute per IP
    "/health": None,
}


async def rate_limit_middleware(request: Request, call_next):
    path = request.url.path

    if path == "/health" or request.method == "OPTIONS":
        return await call_next(request)

    if path.startswith("/voice"):
        limit_key = "/voice"
    elif path in ("/transcribe", "/speak"):
        limit_key = "/speech"
    else:
        limit_key = "default"
    max_requests, window_seconds = LIMITS[limit_key]

    client_ip = request.client.host if request.client else "unknown"
    cache_key = f"{client_ip}:{limit_key}"
    now = datetime.now()
    window_start = now - timedelta(seconds=window_seconds)

    async with _lock:
        _request_counts[cache_key] = [
            t for t in _request_counts[cache_key] if t > window_start
        ]

        if len(_request_counts[cache_key]) >= max_requests:
            retry_after = max(1, int((min(_request_counts[cache_key]) + timedelta(seconds=window_seconds) - now).total_seconds()) + 1)
            return JSONResponse(
                {"detail": f"Rate limit exceeded. Max {max_requests} requests per {window_seconds}s."},
                status_code=429, headers={"Retry-After": str(retry_after)},
            )

        _request_counts[cache_key].append(now)

    return await call_next(request)
