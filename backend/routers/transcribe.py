"""Dictation (/transcribe) and read-aloud (/speak). Both are authenticated like /agent and add NO retrieval path: dictation only turns
speech into text for the composer; the text then goes through the normal chat endpoint if the user sends it.

Privacy: audio and text are processed in memory only. Logs carry numbers (bytes, seconds, ms, status), never content.
Limits (env): TRANSCRIBE_MAX_BYTES (2 MB), TRANSCRIBE_MAX_SECONDS (90), SPEAK_MAX_CHARS (1500).
Kill switches: ENABLE_TRANSCRIBE=0 / ENABLE_SPEAK=0 -> 404.
"""
import asyncio
import logging
import os
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import get_current_user
from backend.voice import deepgram_rest as dg
from backend.voice.keyterms import keyterms_for
from backend.voice.speech_text import strip_for_speech

logger = logging.getLogger(__name__)
router = APIRouter()

ALLOWED_AUDIO = ("audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav", "audio/x-wav", "audio/aac", "audio/flac")


def _enabled(name: str) -> bool:
    return os.getenv(name, "1").strip() != "0"


def max_bytes() -> int:
    return int(os.getenv("TRANSCRIBE_MAX_BYTES", str(2 * 1024 * 1024)))


def _http_error(exc: dg.DeepgramError) -> HTTPException:
    if exc.status == 503:
        return HTTPException(503, "Speech service is not configured")
    return HTTPException(502, "Speech service failed")


@router.post("/transcribe")
async def transcribe(request: Request, user_id: str = Depends(get_current_user)):
    if not _enabled("ENABLE_TRANSCRIBE"):
        raise HTTPException(404, "Not found")
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_AUDIO:
        raise HTTPException(415, "Unsupported audio type")
    audio = await request.body()
    if not audio:
        raise HTTPException(422, "No audio received")
    if len(audio) > max_bytes():
        raise HTTPException(413, "Audio too large")
    started = time.perf_counter()
    # keyterm lookup is synchronous DB work: run it off the event loop, and in parallel with nothing else (it is cached).
    terms = await asyncio.to_thread(keyterms_for, user_id)
    # Send the clip's real container type to Deepgram (it detects the codec itself).
    try:
        result = await dg.transcribe(audio, request.headers.get("content-type", content_type), terms)
    except dg.DeepgramError as exc:
        raise _http_error(exc) from None
    if result["duration_s"] > float(os.getenv("TRANSCRIBE_MAX_SECONDS", "90")) + 1:
        raise HTTPException(413, "Recording too long")
    logger.info("[transcribe] bytes=%d seconds=%.1f keyterms=%d chars=%d ms=%d",
                len(audio), result["duration_s"], len(terms), len(result["text"]), int((time.perf_counter() - started) * 1000))
    return {"text": result["text"], "duration_s": round(result["duration_s"], 1), "language": os.getenv("TRANSCRIBE_LANGUAGE", "en")}


class SpeakIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20000)


@router.post("/speak")
async def speak(body: SpeakIn, user_id: str = Depends(get_current_user)):
    if not _enabled("ENABLE_SPEAK"):
        raise HTTPException(404, "Not found")
    text = strip_for_speech(body.text)
    if not text:
        raise HTTPException(422, "Nothing to read aloud")
    limit = int(os.getenv("SPEAK_MAX_CHARS", "1500"))
    if len(text) > limit:
        # Read the beginning rather than refuse: cut at a sentence/line boundary under the limit.
        cut = max(text.rfind(". ", 0, limit), text.rfind("\n", 0, limit))
        text = text[: cut + 1] if cut > limit // 2 else text[:limit]
    started = time.perf_counter()
    try:
        audio = await dg.speak(text)
    except dg.DeepgramError as exc:
        raise _http_error(exc) from None
    logger.info("[speak] chars=%d bytes=%d ms=%d", len(text), len(audio), int((time.perf_counter() - started) * 1000))
    return Response(content=audio, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})
