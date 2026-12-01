"""Pronunciation respelling applied to the text just before text-to-speech (worker only; display text is unchanged).

Off by default. VOICE_PRONUNCIATION = off | joined | syllables chooses which respelling set to use.
The words themselves are NOT in the source: they are personal (names of people in the user's life), so they come from configuration:

  VOICE_PRONUNCIATIONS_JSON   a JSON object, or
  VOICE_PRONUNCIATIONS_FILE   path to a JSON file, shaped like
      {"joined":    {"Name": "Respelled", ...},
       "syllables": {"Name": "Re-spell-ed", ...}}

With neither set, enabling the filter changes nothing. See docs/PRONUNCIATION.md for the format and an example with made-up names.
Names are listed one word at a time so a name split across streamed text chunks is still handled.
"""
import json
import logging
import os
import re
from typing import AsyncIterable

logger = logging.getLogger(__name__)
VARIANTS = ("joined", "syllables")


def load_mappings() -> dict:
    """The configured respelling sets: {"joined": {...}, "syllables": {...}}. Missing or malformed config = no respelling, never an error."""
    raw = os.getenv("VOICE_PRONUNCIATIONS_JSON", "").strip()
    path = os.getenv("VOICE_PRONUNCIATIONS_FILE", "").strip()
    try:
        if raw:
            data = json.loads(raw)
        elif path:
            with open(path, encoding="utf-8-sig") as handle:
                data = json.load(handle)
        else:
            return {}
    except (OSError, ValueError) as exc:
        logger.error("pronunciation config unreadable (%s); respelling disabled", type(exc).__name__)
        return {}
    if not isinstance(data, dict):
        return {}
    return {name: {str(k): str(v) for k, v in data[name].items()} for name in VARIANTS if isinstance(data.get(name), dict)}


def variant() -> str:
    value = os.getenv("VOICE_PRONUNCIATION", "off").strip().lower()
    return value if value in VARIANTS else "off"


def respell(text: str, mapping: dict) -> str:
    """Replace whole words only (so a name inside another word is untouched); possessives keep their 's."""
    for name, spoken in mapping.items():
        text = re.sub(rf"\b{re.escape(name)}\b", spoken, text)
    return text


def make_transform(mapping: dict):
    async def respell_names(text: AsyncIterable[str]) -> AsyncIterable[str]:
        buffer = ""
        async for chunk in text:
            buffer += chunk
            cut = max(buffer.rfind(" "), buffer.rfind("\n"))
            if cut >= 0:                      # hold back the trailing partial word: a name may arrive in two chunks
                ready, buffer = buffer[: cut + 1], buffer[cut + 1:]
                yield respell(ready, mapping)
        if buffer:
            yield respell(buffer, mapping)
    return respell_names


def tts_text_transforms():
    """Value for AgentSession(tts_text_transforms=...): the SDK defaults plus the respeller when enabled AND configured; the SDK defaults alone otherwise."""
    base = ["filter_markdown", "filter_emoji"]
    chosen = variant()
    if chosen == "off":
        return base
    mapping = load_mappings().get(chosen)
    return base + [make_transform(mapping)] if mapping else base
