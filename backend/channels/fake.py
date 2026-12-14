"""In-memory channel for tests: records what would have been sent, parses a minimal inbound shape."""
from __future__ import annotations

from backend.channels.base import Channel, Inbound, SendResult


class FakeChannel(Channel):
    name = "fake"
    link_table = "telegram_links"     # the only link table that exists; the fake shares its shape
    start_hint_text = "Send the code shown in Settings."

    def __init__(self, fail_with: str | None = None):
        self.sent: list[tuple[str, str]] = []
        self.typing: list[str] = []
        self.fail_with = fail_with

    async def show_typing(self, address: str) -> None:
        self.typing.append(address)

    async def send(self, address: str, text: str) -> SendResult:
        if self.fail_with:
            return SendResult(False, self.fail_with)
        self.sent.append((address, text))
        return SendResult(True)

    def receive(self, payload: dict) -> Inbound | None:
        message = payload.get("message") or {}
        chat = message.get("chat") or {}
        if chat.get("type") != "private" or "id" not in chat:
            return None
        update_id, address = int(payload.get("update_id", 0)), str(chat["id"])
        if isinstance(message.get("text"), str):
            return Inbound(update_id, address, message["text"])
        if "voice" in message:
            return Inbound(update_id, address, "", "voice")
        if "photo" in message:
            return Inbound(update_id, address, "", "photo")
        return None
