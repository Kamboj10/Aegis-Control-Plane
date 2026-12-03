"""Loop and failure circuit breakers.

Autonomous agents frequently enter retry loops (identical prompt, no progress).
The breaker fingerprints the last user turn and trips when the same fingerprint
repeats too often inside a window.  Independent failure streaks (provider
outages) trip a resilience circuit for the tenant.
"""

from __future__ import annotations

import hashlib
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from app.schemas.openai import ChatMessage


@dataclass
class CircuitDecision:
    allowed: bool
    reason: str = ""
    code: str | None = None
    retry_after_seconds: int = 0
    fingerprint: str = ""
    repeat_count: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "code": self.code,
            "retry_after_seconds": self.retry_after_seconds,
            "fingerprint": self.fingerprint,
            "repeat_count": self.repeat_count,
        }


def request_fingerprint(messages: list[ChatMessage], model: str | None) -> str:
    """Stable fingerprint of the *intent* of a request.

    Uses the last user message and model so an agent retrying the identical
    turn with a growing assistant history is still detected as a loop.
    """
    last_user = ""
    for message in reversed(messages):
        if message.role in {"user", "developer"}:
            last_user = message.text().strip()
            break
    normalized = " ".join(last_user.lower().split())[:600]
    payload = f"{model or 'auto'}|{normalized}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:32]


class LoopCircuitBreaker:
    def __init__(
        self,
        threshold: int = 25,
        window_seconds: int = 60,
        cooldown_seconds: int = 120,
        failure_threshold: int = 5,
        clock=time.monotonic,
    ) -> None:
        self.threshold = max(2, threshold)
        self.window_seconds = max(1, window_seconds)
        self.cooldown_seconds = max(1, cooldown_seconds)
        self.failure_threshold = max(2, failure_threshold)
        self._clock = clock
        self._history: dict[str, deque[tuple[float, str]]] = defaultdict(deque)
        self._tripped_until: dict[str, float] = {}
        self._failures: dict[str, int] = defaultdict(int)
        self._last_reason: dict[str, str] = {}

    def _prune(self, key_id: str, now: float) -> deque[tuple[float, str]]:
        history = self._history[key_id]
        cutoff = now - self.window_seconds
        while history and history[0][0] <= cutoff:
            history.popleft()
        return history

    def _cooldown_decision(self, key_id: str, now: float) -> CircuitDecision | None:
        until = self._tripped_until.get(key_id)
        if until is None:
            return None
        if now >= until:
            self._tripped_until.pop(key_id, None)
            self._history.pop(key_id, None)
            self._failures.pop(key_id, None)
            self._last_reason.pop(key_id, None)
            return None
        return CircuitDecision(
            allowed=False,
            reason=self._last_reason.get(key_id, "Circuit open after repeated failures."),
            code="circuit_open",
            retry_after_seconds=max(1, int(until - now)),
        )

    def check(self, key_id: str, fingerprint: str) -> CircuitDecision:
        now = self._clock()
        cooldown = self._cooldown_decision(key_id, now)
        if cooldown is not None:
            return cooldown

        history = self._prune(key_id, now)
        repeats = sum(1 for _, fp in history if fp == fingerprint)
        if repeats >= self.threshold:
            self._tripped_until[key_id] = now + self.cooldown_seconds
            self._last_reason[key_id] = (
                f"Loop detected: identical request repeated {repeats + 1} times within "
                f"{self.window_seconds}s. Cooldown {self.cooldown_seconds}s."
            )
            return CircuitDecision(
                allowed=False,
                reason=self._last_reason[key_id],
                code="loop_detected",
                retry_after_seconds=self.cooldown_seconds,
                fingerprint=fingerprint,
                repeat_count=repeats + 1,
            )

        history.append((now, fingerprint))
        return CircuitDecision(allowed=True, fingerprint=fingerprint, repeat_count=repeats + 1)

    def record_failure(self, key_id: str, reason: str = "upstream failure") -> None:
        self._failures[key_id] += 1
        if self._failures[key_id] >= self.failure_threshold:
            now = self._clock()
            self._tripped_until[key_id] = now + self.cooldown_seconds
            self._last_reason[key_id] = (
                f"Provider failure circuit open after {self._failures[key_id]} consecutive errors "
                f"({reason}). Cooldown {self.cooldown_seconds}s."
            )

    def record_success(self, key_id: str) -> None:
        self._failures.pop(key_id, None)

    def reset(self, key_id: str | None = None) -> None:
        if key_id is None:
            self._history.clear()
            self._tripped_until.clear()
            self._failures.clear()
            self._last_reason.clear()
            return
        self._history.pop(key_id, None)
        self._tripped_until.pop(key_id, None)
        self._failures.pop(key_id, None)
        self._last_reason.pop(key_id, None)

    def state(self) -> dict[str, object]:
        now = self._clock()
        return {
            "tracked_keys": len(self._history),
            "open_circuits": sum(1 for until in self._tripped_until.values() if until > now),
            "threshold": self.threshold,
            "window_seconds": self.window_seconds,
            "cooldown_seconds": self.cooldown_seconds,
        }


circuit_breaker = LoopCircuitBreaker()
