"""Encrypts the OAuth refresh token and PKCE verifier before they reach the database (Fernet, key derived from PORTFOLIO_TOKEN_KEY).

The key is a long random string the owner generates and keeps out of chat and out of the repo. It is never logged. Without it nothing is stored:
connecting fails with a clear message instead of writing a token in the clear.
"""
import base64
import os

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MIN_KEY_CHARS = 24


class KeyMissing(Exception):
    pass


def _fernet() -> Fernet:
    secret = os.getenv("PORTFOLIO_TOKEN_KEY", "")
    if len(secret) < MIN_KEY_CHARS:
        raise KeyMissing(f"PORTFOLIO_TOKEN_KEY must be set (at least {MIN_KEY_CHARS} characters)")
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"jarvis-portfolio-token-v1").derive(secret.encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str | None:
    """None if the key changed or the value is damaged (the caller treats that as "not connected")."""
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
