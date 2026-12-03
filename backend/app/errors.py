"""Shared application exceptions."""

from __future__ import annotations


class ProviderError(Exception):
    """Raised when an inference provider fails or is unreachable."""

    def __init__(self, provider: str, message: str, *, status_code: int = 502, retryable: bool = True) -> None:
        self.provider = provider
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        super().__init__(f"[{provider}] {message}")
