"""Linking an owner to a messaging address with a one-time code (docs/PROACTIVE_PLAN.md, Stage 1). Messenger-neutral: the channel passes its
own link table.

  issue_code   Settings asks for a code: 8 characters from a 32-letter alphabet (40 bits), valid 10 minutes, one per owner (a new code
               replaces the old). Only a SHA-256 hash is stored. Rate-limited per owner and per IP.
  handle_inbound
               an address that is already linked -> "message" (Stage 2 answers it), or "media" for a voice note or photo; an unlinked address that sends a valid code (with or
               without "/start ") -> linked, code cleared (single use), one confirmation sent; a bare "/start" (the Start button) ->
               "start_hint", one pointer to Settings at most once per chat per hour, nothing written; anything else -> "ignored", no reply,
               no write (a wrong 8-character code counts an attempt).
               Code attempts are rate-limited per address and overall (in process), and 5 wrong codes void the pending code (in the
               database, so it holds across instances). Codes are compared with hmac.compare_digest.

Limits are in-process (like backend/middleware/rate_limit.py), so on Vercel they hold per instance only; the 40-bit code and the 10-minute
expiry are what make guessing hopeless, the limits are a second fence.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from backend.channels.base import Inbound

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no I, O, 0, 1
CODE_LENGTH = 8
CODE_TTL = timedelta(minutes=10)
WINDOW = timedelta(minutes=10)
ISSUE_PER_USER = 5
ISSUE_PER_IP = 10
REDEEM_PER_CHAT = 5
REDEEM_OVERALL = 50
MAX_CODE_ATTEMPTS = 5          # wrong codes per issued code; enforced by a CHECK in migration 010 (telegram_links.code_attempts)
LINKED_TEXT = "Linked. JARVIS will message you here. Unlink any time in Settings."
START_HINT_WINDOW = timedelta(hours=1)
START_HINT_OVERALL = 30        # hints per hour per process, whoever asks: a bare /start cannot make the bot a megaphone

_CODE = re.compile(r"^(?:/start\s+)?([A-Za-z0-9]{%d})$" % CODE_LENGTH)
_BARE_START = re.compile(r"^/start(?:@\w+)?$", re.IGNORECASE)


class RateLimited(Exception):
    pass


@dataclass
class Limits:
    """Sliding-window counters. One shared instance per process; tests make their own."""
    hits: dict = field(default_factory=lambda: defaultdict(deque))

    def _count(self, key: str, now: datetime, window: timedelta) -> int:
        q = self.hits[key]
        while q and q[0] <= now - window:
            q.popleft()
        return len(q)

    def allow(self, checks: list[tuple[str, int]], now: datetime, window: timedelta = WINDOW) -> bool:
        if any(self._count(key, now, window) >= limit for key, limit in checks):
            return False
        for key, _ in checks:
            self.hits[key].append(now)
        return True


LIMITS = Limits()


@dataclass(frozen=True)
class InboundResult:
    outcome: str                    # ignored | linked | message | media (a voice note or photo from the linked address) | start_hint
    user_id: str | None = None
    inbound: Inbound | None = None
    reason: str | None = None       # why it was ignored (a code for the logs, never the text): not_text | unlinked | hint_limited |
                                    # rate_limited | wrong_code


def _hash(code: str) -> str:
    return hashlib.sha256(code.strip().upper().encode()).hexdigest()


def _now(now):
    return now or datetime.now(timezone.utc)


def issue_code(user_id: str, ip: str, *, db, table: str, now: datetime | None = None, limits: Limits | None = None) -> str:
    now, limits = _now(now), limits or LIMITS
    if not limits.allow([(f"issue:user:{user_id}", ISSUE_PER_USER), (f"issue:ip:{ip}", ISSUE_PER_IP)], now):
        raise RateLimited()
    code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    pending = {"code_hash": _hash(code), "code_expires_at": (now + CODE_TTL).isoformat(), "code_attempts": 0, "updated_at": now.isoformat()}
    existing = db.table(table).select("user_id").eq("user_id", user_id).execute().data
    if existing:
        db.table(table).update(pending).eq("user_id", user_id).execute()
    else:
        db.table(table).insert({"user_id": user_id, "chat_id": None, "linked_at": None, **pending}).execute()
    return code


def _redeem(code: str, *, db, table: str, now: datetime) -> str | None:
    """The owner whose pending, unexpired code matches; the code is cleared (single use). None otherwise."""
    supplied = _hash(code)
    rows = db.table(table).select("user_id, code_hash, code_expires_at, code_attempts").not_.is_("code_hash", "null").execute().data or []
    match = None
    for row in rows:                                  # compare every pending hash, matched or not, so timing says nothing
        if hmac.compare_digest(str(row.get("code_hash") or ""), supplied) and match is None:
            match = row
    if match is None:
        _count_wrong_attempt(rows, db=db, table=table, now=now)
        return None
    if int(match.get("code_attempts") or 0) >= MAX_CODE_ATTEMPTS:
        return None
    try:
        expires = datetime.fromisoformat(str(match["code_expires_at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    db.table(table).update({"code_hash": None, "code_expires_at": None, "updated_at": now.isoformat()}).eq("user_id", match["user_id"]).execute()
    return match["user_id"] if now < expires else None


def _count_wrong_attempt(rows: list[dict], *, db, table: str, now: datetime) -> None:
    """A wrong code counts against every pending code (one owner in practice: a wrong code cannot say whose it was). The database caps
    code_attempts at 5 and refuses a pending code at 5, so the fifth wrong attempt voids the code on every instance, not just this one.
    Each count is ONE conditional statement (compare-and-set, no read-modify-write window):
        UPDATE <link table> SET code_attempts = n+1, updated_at = now [, code_hash = NULL, code_expires_at = NULL when n+1 = 5]
        WHERE user_id = $owner AND code_attempts = n AND code_hash IS NOT NULL
    so telegram_links_code_spent can never be violated. If another instance counted first, nothing matches; we re-read and try again."""
    for row in rows:
        seen = int(row.get("code_attempts") or 0)
        for _ in range(4):
            attempts = min(seen + 1, MAX_CODE_ATTEMPTS)
            change = {"code_attempts": attempts, "updated_at": now.isoformat()}
            if attempts >= MAX_CODE_ATTEMPTS:
                change.update({"code_hash": None, "code_expires_at": None})
            done = db.table(table).update(change).eq("user_id", row["user_id"]).eq("code_attempts", seen).not_.is_("code_hash", "null").execute()
            if done.data:
                break
            fresh = db.table(table).select("code_attempts, code_hash").eq("user_id", row["user_id"]).execute().data or []
            if not fresh or fresh[0].get("code_hash") is None:
                break                                  # redeemed, replaced or already voided meanwhile
            seen = int(fresh[0].get("code_attempts") or 0)


def store_link(user_id: str, address: str, *, db, table: str, now: datetime | None = None) -> None:
    now = _now(now)
    db.table(table).update({"chat_id": str(address), "linked_at": now.isoformat(), "updated_at": now.isoformat()}).eq("user_id", user_id).execute()


def linked_user(address: str, *, db, table: str) -> str | None:
    rows = db.table(table).select("user_id").eq("chat_id", str(address)).limit(1).execute().data or []
    return rows[0]["user_id"] if rows else None


def unlink(user_id: str, *, db, table: str) -> None:
    db.table(table).update({"chat_id": None, "linked_at": None, "code_hash": None, "code_expires_at": None}).eq("user_id", user_id).execute()


async def handle_inbound(channel, payload: dict, *, db, now: datetime | None = None, limits: Limits | None = None) -> InboundResult:
    now, limits = _now(now), limits or LIMITS
    inbound = channel.receive(payload)
    if inbound is None:
        return InboundResult("ignored", reason="not_text")
    owner = linked_user(inbound.address, db=db, table=channel.link_table)
    if inbound.kind != "text":
        return InboundResult("media", owner, inbound) if owner else InboundResult("ignored", reason="unlinked")
    if owner:
        return InboundResult("message", owner, inbound)
    text = inbound.text.strip()
    if _BARE_START.match(text):
        # The Start button without a code: one pointer to Settings, at most once per chat per hour (in process only; nothing is written).
        hint = getattr(channel, "start_hint_text", None)
        if hint and limits.allow([(f"hint:chat:{inbound.address}", 1), ("hint:all", START_HINT_OVERALL)], now, window=START_HINT_WINDOW):
            await channel.send(inbound.address, hint)
            return InboundResult("start_hint")
        return InboundResult("ignored", reason="hint_limited")
    found = _CODE.match(text)
    if not found:
        return InboundResult("ignored", reason="unlinked")
    if not limits.allow([(f"redeem:chat:{inbound.address}", REDEEM_PER_CHAT), ("redeem:all", REDEEM_OVERALL)], now):
        return InboundResult("ignored", reason="rate_limited")
    owner = _redeem(found.group(1), db=db, table=channel.link_table, now=now)
    if not owner:
        return InboundResult("ignored", reason="wrong_code")
    await channel.link_user(owner, inbound.address, db=db, now=now)
    return InboundResult("linked", owner, inbound)
