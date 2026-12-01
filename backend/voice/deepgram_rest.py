"""Deepgram REST calls for dictation (pre-recorded speech-to-text) and read-aloud (text-to-speech).

EVERY request sets mip_opt_out=true. Deepgram documents it as: "Add mip_opt_out=true as a query parameter of all API requests that you
want to be excluded from the Model Improvement Program", and that data from opted-out requests "is retained only for the duration
necessary to process the request" (https://developers.deepgram.com/docs/the-deepgram-model-improvement-partnership-program).
Audio and text are never written to disk, the database or logs here. Errors are raised as DeepgramError with a status code only: the
response body (which can echo input) is never propagated.
"""
from __future__ import annotations

import logging
import os

import httpx

logger = logging.getLogger(__name__)
BASE = "https://api.deepgram.com/v1"


class DeepgramError(Exception):
    def __init__(self, status: int):
        super().__init__(f"deepgram status {status}")
        self.status = status


def _key() -> str:
    key = os.getenv("DEEPGRAM_API_KEY", "")
    if not key:
        raise DeepgramError(503)
    return key


def listen_params(keyterms: list[str]) -> list[tuple[str, str]]:
    """Query parameters for a pre-recorded request. Pure, so the opt-out and keyterm encoding are unit-tested."""
    params = [
        ("model", os.getenv("TRANSCRIBE_MODEL", "nova-3")),
        ("language", os.getenv("TRANSCRIBE_LANGUAGE", "en")),
        ("smart_format", "true"),
        ("mip_opt_out", "true"),
    ]
    params += [("keyterm", term) for term in keyterms]
    return params


def speak_params() -> list[tuple[str, str]]:
    return [
        ("model", os.getenv("VOICE_TTS_DEEPGRAM_MODEL", "aura-2-orion-en")),
        ("encoding", "mp3"),
        ("mip_opt_out", "true"),
    ]


async def transcribe(audio: bytes, content_type: str, keyterms: list[str], client: httpx.AsyncClient | None = None) -> dict:
    """Returns {"text": str, "duration_s": float}."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=8.0))
    try:
        resp = await client.post(f"{BASE}/listen", params=listen_params(keyterms), content=audio,
                                 headers={"Authorization": f"Token {_key()}", "Content-Type": content_type})
    except httpx.HTTPError as exc:
        logger.error("deepgram listen transport error (%s)", type(exc).__name__)
        raise DeepgramError(504) from None
    finally:
        if own:
            await client.aclose()
    if resp.status_code != 200:
        logger.error("deepgram listen status %d", resp.status_code)
        raise DeepgramError(resp.status_code)
    try:
        body = resp.json()
        alt = body["results"]["channels"][0]["alternatives"][0]
        return {"text": (alt.get("transcript") or "").strip(), "duration_s": float(body.get("metadata", {}).get("duration") or 0)}
    except (KeyError, IndexError, ValueError, TypeError):
        raise DeepgramError(502) from None


async def speak(text: str, client: httpx.AsyncClient | None = None) -> bytes:
    own = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=8.0))
    try:
        resp = await client.post(f"{BASE}/speak", params=speak_params(), json={"text": text},
                                 headers={"Authorization": f"Token {_key()}"})
    except httpx.HTTPError as exc:
        logger.error("deepgram speak transport error (%s)", type(exc).__name__)
        raise DeepgramError(504) from None
    finally:
        if own:
            await client.aclose()
    if resp.status_code != 200 or not resp.content:
        logger.error("deepgram speak status %d", resp.status_code)
        raise DeepgramError(resp.status_code if resp.status_code != 200 else 502)
    return resp.content
