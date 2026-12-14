"""The messaging-channel interface. Nothing here knows which messenger is behind it; each implementation lives in its own module.

  send(address, text)       -> SendResult       never raises; a failure carries a short error code, never the message text
  receive(payload)          -> Inbound | None   parse one raw inbound update from a private chat: kind "text" (with its text), "voice" or
                                                "photo" (no text); None for anything else
  link_user(user_id, address)                   remember which address belongs to the owner and confirm on that address
  start_hint_text                               the one reply to a bare "/start" (no code), or None for none
  show_typing(address)                          best effort "typing…" indicator; never raises
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class SendResult:
    ok: bool
    error_code: str | None = None


@dataclass(frozen=True)
class Inbound:
    update_id: int
    address: str
    text: str
    kind: str = "text"          # text | voice | photo


class Channel(ABC):
    name: str = ""
    link_table: str = ""        # where this channel's owner links (and pending link codes) are stored
    start_hint_text: str | None = None   # the one reply to a bare "start" without a code; None = no reply

    @abstractmethod
    async def send(self, address: str, text: str) -> SendResult: ...

    @abstractmethod
    def receive(self, payload: dict) -> Inbound | None: ...

    async def show_typing(self, address: str) -> None:
        """Best effort "typing…" while a reply is being worked out. Never raises; a channel without it does nothing."""
        return None

    async def link_user(self, user_id: str, address: str, *, db, now: datetime | None = None) -> None:
        from backend.channels import linking
        linking.store_link(user_id, address, db=db, table=self.link_table, now=now)
        await self.send(address, linking.LINKED_TEXT)
