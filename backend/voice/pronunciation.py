"""Pronunciation respelling applied to the text just before text-to-speech (worker only; display text is unchanged).

Off by default. VOICE_PRONUNCIATION = off | joined | syllables
  joined     "Obiageli" -> "Obeeahgelee"        (single words; TTS reads them as one token)
  syllables  "Obiageli" -> "Oh-bee-ah-geh-lee"  (hyphenated; may add tiny pauses)
The respellings are UNVERIFIED by ear: they exist to be compared in listening samples. Pick one (or reject both) before enabling.
Names are listed one word at a time so a name split across streamed text chunks is still handled.
"""
import os
import re
from typing import AsyncIterable

PRONUNCIATIONS = {
    "joined": {
        "Obiageli": "Obeeahgelee", "Nwanna": "Wahnah", "Ezekwe": "Ezekway", "Nnenna": "Nenah",
        "Uju": "Oojoo", "Nnamdi": "Namdee", "Azikiwe": "Azeekiway",
    },
    "syllables": {
        "Obiageli": "Oh-bee-ah-geh-lee", "Nwanna": "Nwah-nah", "Ezekwe": "Eh-zeh-kweh", "Nnenna": "Neh-nah",
        "Uju": "Oo-joo", "Nnamdi": "Nahm-dee", "Azikiwe": "Ah-zee-kee-weh",
    },
}


def variant() -> str:
    value = os.getenv("VOICE_PRONUNCIATION", "off").strip().lower()
    return value if value in PRONUNCIATIONS else "off"


def respell(text: str, mapping: dict) -> str:
    """Replace whole words only (so 'Nwanna' inside another word is untouched); possessives like Nwanna's keep their 's."""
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
    """Value for AgentSession(tts_text_transforms=...): the SDK defaults plus the respeller when enabled; the SDK defaults alone when off."""
    base = ["filter_markdown", "filter_emoji"]
    chosen = variant()
    return base if chosen == "off" else base + [make_transform(PRONUNCIATIONS[chosen])]
