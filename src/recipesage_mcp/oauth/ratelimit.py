"""In-memory sliding-window limiter for failed sign-ins (per client IP and per email).

State is per process and lost on restart, which is fine for slowing down password guessing on a small
self-hosted server. Email keys are hashed so the limiter doesn't hold submitted addresses in memory.
"""

from __future__ import annotations

from collections import deque
import hashlib
import time


class FailureLimiter:
    _MAX_KEYS = 10_000

    def __init__(self, max_failures: int, window_seconds: float) -> None:
        self.max_failures = max_failures
        self.window = window_seconds
        self._failures: dict[str, deque[float]] = {}

    @staticmethod
    def key(kind: str, value: str) -> str:
        return kind + ":" + hashlib.sha256(value.strip().lower().encode()).hexdigest()

    def blocked(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        recent = self._recent(key, now)
        return recent is not None and len(recent) >= self.max_failures

    def record_failure(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if len(self._failures) >= self._MAX_KEYS:
            self._prune(now)
        self._failures.setdefault(key, deque()).append(now)

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)

    def _recent(self, key: str, now: float) -> deque[float] | None:
        entries = self._failures.get(key)
        if entries is None:
            return None
        while entries and entries[0] <= now - self.window:
            entries.popleft()
        if not entries:
            del self._failures[key]
            return None
        return entries

    def _prune(self, now: float) -> None:
        for key in list(self._failures):
            self._recent(key, now)
        if len(self._failures) >= self._MAX_KEYS:  # still full of active keys: drop the oldest half
            oldest = sorted(self._failures, key=lambda k: self._failures[k][-1])
            for key in oldest[: len(oldest) // 2]:
                del self._failures[key]
