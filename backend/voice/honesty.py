"""What the voice agent says it can do, and when it must say it cannot. Rules only (no model call, no I/O).

Why this exists (a live voice test): the agent said "Yes, I can check your Google Drive", two turns later said it had no Drive tool, ran web
searches in place of the portfolio, and gave a job title from old memory. Four fixes, all here:
  1. what you can do   -> generated from the tool names registered for THIS session (capabilities_text), never a fixed list;
  2. unavailable source -> a per-turn notice when the user names Drive/Gmail/Calendar/portfolio and no tool for it is registered;
  3. dispute            -> "that's wrong, check again" about location/weather/time makes the model call get_world_state first (same rule as chat);
  4. claim without tool -> a reply that says "I checked / searched / sent" when no tool ran this turn gets one spoken correction.
"""
from __future__ import annotations

import re

from backend import faithfulness

# (what the agent can do, phrased for speech, tool names that make it true). The order is the order it is spoken in.
_CAPABILITIES = (
    ("know your location, the weather and the time", {"get_world_state"}),
    ("find places near you and give live traffic and travel times", {"find_nearby_places", "get_route_and_traffic", "check_traffic_to_saved_location", "search_place_by_name", "plan_departure"}),
    ("remember your people, goals and notes", {"hybrid_search_notes_tool", "search_my_memory", "get_goals", "add_person", "add_note_for_person"}),
    ("set reminders and timers", {"create_reminder", "create_timer"}),
    ("search the web, convert currencies and do calculations", {"web_search", "get_exchange_rate", "calculate"}),
)

# Sources that hold the owner's own data. Each needs its own tool: a web search is never a substitute for them.
# (label, tools that read it, how a person names it out loud)
SOURCES = (
    ("your LivePortfolio", {"portfolio_read"},
     re.compile(r"\b(?:live\s*portfolio|portfolio|c\.?v\.?|r[eé]sum[eé])\b", re.I), "read your portfolio, with your career, projects and skills"),
    ("your Google Drive", {"drive_search", "drive_read"},
     re.compile(r"\bgoogle\s+(?:drive|docs?|sheets?)\b|\bmy\s+drive\b|\b(?:check|search|look\s+(?:in|at|through)|open|read|find|access|see|use)\b[^.?!]{0,30}\bdrive\b", re.I),
     "search and read your Google Drive"),
    ("your Gmail", {"gmail_search", "gmail_read"},
     re.compile(r"\b(?:e-?mails?|inbox|gmail)\b", re.I), "search and read your Gmail"),
    ("your Google Calendar", {"calendar_list"},
     re.compile(r"\b(?:calendar|my\s+meetings?|my\s+schedule)\b", re.I), "look at your Google Calendar (read only: events are created in the app)"),
)

_CAPABILITIES_BLOCK = re.compile(r"## Capabilities question\n.*?(?=\n## )", re.S)


def split(tool_names) -> tuple[list[str], list[str]]:
    """(what is available, which owner-data sources have no tool), phrased for speech, from the registered tool names."""
    names = set(tool_names or ())
    can = [phrase for phrase, needs in _CAPABILITIES if names & needs]
    can += [phrase for _label, needs, _rx, phrase in SOURCES if names & needs]
    missing = [label for label, needs, _rx, _phrase in SOURCES if not names & needs]
    return can, missing


def capabilities_text(tool_names) -> str:
    can, missing = split(tool_names)
    text = "You can: " + "; ".join(can) + "." if can else "You have no tools in this session."
    if missing:
        text += " Not available in this session: " + ", ".join(missing) + "."
    return text


def session_section(tool_names, channel: str = "voice") -> str:
    """The prompt section that replaces the fixed capability paragraph. `tool_names` must be EVERY tool registered for the session, never the
    per-turn subset the selector offered (a subset made chat say "I can't check the internet" on 2026-12-14). Chat passes channel="chat"."""
    names = set(tool_names or ())
    if channel == "voice":
        rule = ("When asked what you can do, or whether you can check something, answer from this section only, in plain spoken language and without tool names. "
                "Never say you can do something that is not listed here; if it is not listed, say in one sentence that you cannot do it from voice right now.")
    else:
        rule = ("When asked what you can do, or whether you can check something, answer from this section only. Never say you cannot do something "
                "listed here (search the web, read email, check the calendar...): if the tool for it is not among the tools you can call this turn, "
                "call request_more_tools first, then do it. Only something NOT listed here is unavailable; say so in one sentence.")
    lines = [
        "## What you can do (this session)",
        capabilities_text(names),
        rule,
        "Never use web_search in place of the owner's own data (portfolio, Drive, Gmail, Calendar). If you have no tool for it, say it is unavailable; do not search the web and "
        "report that the results did not confirm a connection. Never say you checked, looked up or searched unless you called a tool in this turn.",
    ]
    if "portfolio_read" in names:
        lines.append("For the user's current job title, employer, projects, skills or CV, call portfolio_read first and say the answer comes from their portfolio. "
                     "Memory is only the fallback, and say so when you use it. If portfolio_read says there is no synced content or that it is not connected, "
                     "tell the user their portfolio is not connected yet, and that a title or employer you give from memory is from your notes and may be out of date.")
    else:
        lines.append("You cannot read the user's portfolio in this session. When you answer a job title, employer, projects or skills question from memory, "
                     "say it is from your notes and may be out of date.")
    return "\n".join(lines)


def with_session_capabilities(base_prompt: str, tool_names, channel: str = "voice") -> str:
    """base_prompt with the fixed 'Capabilities question' paragraph removed (it lists a fixed set of abilities that omits the connectors) and
    the generated section appended at the end, so it is the last thing the model reads about what it can do."""
    stripped = _CAPABILITIES_BLOCK.sub("", base_prompt)
    return stripped.rstrip() + "\n\n" + session_section(tool_names, channel)


def unavailable_notice(user_text: str, tool_names) -> str:
    """For this turn only: which owner-data sources the user just named that have no registered tool. "" when there is nothing to warn about."""
    names = set(tool_names or ())
    text = user_text or ""
    gone = [label for label, needs, rx, _phrase in SOURCES if not names & needs and rx.search(text)]
    if not gone:
        return ""
    return ("You have no tool for " + " or ".join(gone) + " in this session. Say so in one sentence and offer to do it from the app. Do not claim you can check it, "
            "and do not web-search for it. Do not answer it from memory as if it were current.")


def dispute_instruction(user_text: str, previous_reply: str = "") -> str:
    """Chat forces get_world_state when the user disputes a location, weather or time answer; the voice SDK cannot force a tool, so it is an instruction."""
    if faithfulness.dispute_tool(user_text, previous_reply) != "get_world_state":
        return ""
    return ("The user is disputing your last answer about where they are, the weather or the time. Call get_world_state before you answer, then say what it "
            "returned and how old the location fix is. Do not repeat the earlier answer.")


def claim_correction(reply: str, tools_called: bool) -> str:
    """An instruction for ONE corrective reply when the reply just spoken claimed an action ("I checked", "I've sent") and no tool ran this turn."""
    if not faithfulness.enabled() or tools_called or not faithfulness.has_claim(reply):
        return ""
    return ("Your last reply said you checked, searched or did something, but no tool ran this turn. Say plainly that you have not done it. Then, if one of your "
            "tools can do it, call it now; otherwise say you cannot.")
