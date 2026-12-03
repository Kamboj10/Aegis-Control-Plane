"""Small encrypted vault for secrets that must survive in approval tickets.

The vault key is derived from ``SECRET_KEY``; rotating that key intentionally
invalidates old ticket secrets (they are re-issued, never recoverable).
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


class SecretsVault:
    def __init__(self, secret_key: str | None = None) -> None:
        material = (secret_key or get_settings().secret_key).encode("utf-8")
        digest = hashlib.sha256(b"aegis-ticket-vault:" + material).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(digest))

    def encrypt(self, value: str) -> str:
        return "enc:" + self._fernet.encrypt(value.encode("utf-8")).decode("utf-8")

    def decrypt(self, value: str) -> str:
        if not value.startswith("enc:"):
            return value
        try:
            return self._fernet.decrypt(value[4:].encode("utf-8")).decode("utf-8")
        except (InvalidToken, ValueError):
            return "[unavailable: secret was encrypted with a different key]"

    @staticmethod
    def is_encrypted(value: object) -> bool:
        return isinstance(value, str) and value.startswith("enc:")


# Public alias: "is_encrypted_value" reads better at call sites that also
# handle non-string values from decrypted JSON trees.
is_encrypted_value = SecretsVault.is_encrypted


def encrypt_secret(value: str) -> str:
    return SecretsVault().encrypt(value)


def decrypt_secret(value: str) -> str:
    return SecretsVault().decrypt(value)
