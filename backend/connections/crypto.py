"""Encrypts connection secrets (refresh tokens, PKCE verifiers) before they reach the database.

Key = HKDF(PORTFOLIO_TOKEN_KEY, info="jarvis-connection-v1:<provider>"): one derived key per provider, so a token stored for one provider can never
be decrypted as another's. Never logged. Without the key nothing is stored: connecting fails with a clear message.
"""
import base64
import os

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MIN_KEY_CHARS = 24


class KeyMissing(Exception):
    pass


def _fernet(provider: str) -> Fernet:
    secret = os.getenv("PORTFOLIO_TOKEN_KEY", "")
    if len(secret) < MIN_KEY_CHARS:
        raise KeyMissing(f"PORTFOLIO_TOKEN_KEY must be set (at least {MIN_KEY_CHARS} characters)")
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=f"jarvis-connection-v1:{provider}".encode()).derive(secret.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(provider: str, text: str) -> str:
    return _fernet(provider).encrypt(text.encode("utf-8")).decode("ascii")


def decrypt(provider: str, token: str) -> str | None:
    """None if the key changed, the provider differs or the value is damaged (the caller treats that as "not connected")."""
    try:
        return _fernet(provider).decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
