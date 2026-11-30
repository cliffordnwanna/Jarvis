"""Central OpenAI model names. Override any of them with an env var; no code change needed.

GPT-4o / 4o-mini are scheduled for shutdown (Jan 14, 2027), so the defaults are the GPT-5.4 mini/nano tier.
Reasoning effort is left at the models' default (`none`), so there are no hidden thinking tokens before the first word.
To roll back instantly: set JARVIS_CHAT_MODEL=gpt-4o-mini and JARVIS_BACKGROUND_MODEL=gpt-4o-mini, then redeploy.
"""
import os

from dotenv import load_dotenv

load_dotenv()  # so JARVIS_*_MODEL set in .env apply no matter which module imports this first

# Interactive path: text chat + tool calls, voice, and user-facing generated text (briefing, nudges, suggestions).
CHAT_MODEL = os.getenv("JARVIS_CHAT_MODEL", "gpt-5.4-mini")
# Low-stakes, high-volume background work: titles, summaries, memory-lifecycle yes/no checks.
BACKGROUND_MODEL = os.getenv("JARVIS_BACKGROUND_MODEL", "gpt-5.4-nano")
# Mem0 fact extraction. Defaults to the chat model: extraction quality protects the seeded memory.
MEMORY_MODEL = os.getenv("JARVIS_MEMORY_MODEL", CHAT_MODEL)
EMBEDDING_MODEL = "text-embedding-3-small"


def out_limit(model: str, n: int) -> dict:
    """Output-cap kwarg for the Chat Completions API: the GPT-5/o-series reject `max_tokens`
    and require `max_completion_tokens`; older models still take `max_tokens`."""
    name = (model or "").lower().rsplit("/", 1)[-1]
    if name.startswith(("gpt-5", "o1", "o3", "o4")):
        return {"max_completion_tokens": n}
    return {"max_tokens": n}
