"""Token-bucket rate limiting for remote commands."""

from __future__ import annotations

import time
from collections import defaultdict, deque


class RateLimiter:
    """Sliding-window rate limiter keyed by user or device."""

    def __init__(self, max_calls: int = 30, window_seconds: int = 60):
        self.max_calls = max_calls
        self.window_seconds = window_seconds
        self._calls: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> bool:
        """Return True if the call is allowed, recording it. False if limited."""
        now = time.monotonic()
        window = self._calls[key]
        cutoff = now - self.window_seconds
        while window and window[0] < cutoff:
            window.popleft()
        if len(window) >= self.max_calls:
            return False
        window.append(now)
        return True

    def retry_after(self, key: str) -> float:
        """Seconds until the next call would be permitted."""
        window = self._calls.get(key)
        if not window or len(window) < self.max_calls:
            return 0.0
        return max(0.0, window[0] + self.window_seconds - time.monotonic())

    def reset(self, key: str | None = None) -> None:
        if key is None:
            self._calls.clear()
        else:
            self._calls.pop(key, None)


class CooldownTracker:
    """Per-key cooldown for expensive operations (screenshots, camera)."""

    def __init__(self, cooldown_seconds: float = 5.0):
        self.cooldown_seconds = cooldown_seconds
        self._last: dict[str, float] = {}

    def check(self, key: str) -> bool:
        now = time.monotonic()
        last = self._last.get(key)
        if last is not None and now - last < self.cooldown_seconds:
            return False
        self._last[key] = now
        return True

    def remaining(self, key: str) -> float:
        last = self._last.get(key)
        if last is None:
            return 0.0
        return max(0.0, self.cooldown_seconds - (time.monotonic() - last))
