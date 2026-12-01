"""Bound request buffering and keep unexpected pre-stream errors explicit."""
import asyncio
import logging
import os

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)
MAX_BODY_BYTES = 256 * 1024
READ_TIMEOUT_SECONDS = 15


def limits_for(path: str) -> tuple[int, int]:
    """(max body bytes, body read timeout seconds). Everything stays small except audio uploads for dictation, which are bounded by
    TRANSCRIBE_MAX_BYTES (default 2 MB) and get a longer read window for slow mobile uploads."""
    if path == "/transcribe":
        return int(os.getenv("TRANSCRIBE_MAX_BYTES", str(2 * 1024 * 1024))) + 4096, 40
    return MAX_BODY_BYTES, READ_TIMEOUT_SECONDS


class RequestSafetyMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        body = bytearray()
        max_body, read_timeout = limits_for(scope.get("path", ""))
        try:
            async with asyncio.timeout(read_timeout):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    body.extend(message.get("body", b""))
                    if len(body) > max_body:
                        await JSONResponse({"detail": "Request body too large"}, status_code=413)(scope, receive, send)
                        return
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await JSONResponse({"detail": "Request body timeout"}, status_code=408)(scope, receive, send)
            return

        consumed = False
        started = False

        async def bounded_receive():
            nonlocal consumed
            if not consumed:
                consumed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        async def tracked_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, bounded_receive, tracked_send)
        except Exception as exc:
            logger.error("Request failed (%s)", type(exc).__name__)
            if started:
                raise
            await JSONResponse({"detail": "Request failed"}, status_code=500)(scope, receive, send)
