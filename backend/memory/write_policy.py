"""What goes into long-term memory, and from what text.

Why: the extraction step used to read the user's message AND the assistant's own reply. In a real chat the assistant's wrong
arithmetic ("leave at 7:38") was stored as a fact about the user and retrieved later. The policy:

  * Only the user's words are evidence. The assistant's reply to THIS turn is not sent to extraction at all.
  * The assistant's PREVIOUS message may be sent as context, so a bare "yes" or "the Lekki one" can be understood, but the
    instructions below tell the extractor never to record what only the assistant said, computed or looked up.
  * One-off task requests and questions are not memories. Reminders and tools are where those belong.

These rules go to Mem0 as its highest-priority custom instructions for each add().
"""
from __future__ import annotations

USER_ONLY_RULES = """\
Record only facts that the USER stated or explicitly confirmed in their own message.
- A message with role "assistant" is context only, to understand what the user means (for example what "yes" or "the older one" refers to). \
Never record anything that only the assistant said, calculated, looked up or suggested: times, durations, routes, prices, advice, summaries or its own actions.
- Do not record one-off task requests or questions (for example "be at work by 8:30 tomorrow", "remind me at 5", "how long is the drive", "convert 250 dollars"). \
Those are handled by reminders and tools, not memory. Also do not record that a reminder, timer or message was set or sent.
- A question is not a fact. Never record that the user asked, wondered, checked, wanted to know or expects something (no "User asked ...", "User wants to know ...", "User is interested in ..."), and never log the exchange itself.
- Only information that is NEW goes in. Do not restate anything that is already in the existing memories, and do not treat a fact that appears only in the existing memories or in the assistant message as something the user just said.
- Do record durable facts about the user and the people in their life, preferences, relationships, goals the user states as their own, and corrections the user makes.
- If the user's message contains no such fact, return an empty memory list.
"""

# Short, ambiguous user messages need the assistant's previous message to be understood. Longer messages stand alone.
SHORT_REPLY_CHARS = 60


def extraction_messages(user_text: str, previous_assistant: str | None) -> list[dict]:
    """The messages sent to extraction: the user's text, preceded by the assistant's previous message only when the reply is short
    enough to depend on it. The assistant's reply to this turn never goes in."""
    out: list[dict] = []
    if previous_assistant and len(user_text.strip()) <= SHORT_REPLY_CHARS:
        out.append({"role": "assistant", "content": previous_assistant[:1200]})
    out.append({"role": "user", "content": user_text})
    return out
