"""Client-side rate limiting and retry with backoff.

* `RateLimiter` is a thread-safe token bucket. The default burst is 10% of the
  per-minute rate so that, even in the worst case, calls in any 60-second window stay
  under the configured rate plus that small burst.
* `retry_call` retries only errors flagged ``retryable`` (429, 5xx, connection
  errors), uses exponential backoff with jitter, and honours a provider-supplied
  ``Retry-After``.
"""

from __future__ import annotations

import math
import random
import threading
import time
from collections.abc import Callable
from typing import TypeVar

from app.marketdata.errors import ProviderError, ProviderRateLimited

T = TypeVar("T")


class RateLimiter:
    def __init__(
        self,
        per_minute: int,
        *,
        burst: int | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if per_minute < 1:
            raise ValueError("per_minute must be >= 1")
        self.per_minute = per_minute
        self.capacity = float(burst if burst is not None else max(1, math.ceil(per_minute * 0.1)))
        self._rate = per_minute / 60.0  # tokens per second
        self._tokens = self.capacity
        self._clock = clock
        self._sleep = sleep
        self._updated = clock()
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def _refill(self, now: float) -> None:
        elapsed = max(0.0, now - self._updated)
        self._tokens = min(self.capacity, self._tokens + elapsed * self._rate)
        self._updated = now

    def acquire(self, timeout: float = 30.0) -> float:
        """Block until a token is available. Returns seconds waited.

        Raises `ProviderRateLimited` if the wait would exceed ``timeout`` (fail fast
        instead of piling up threads behind a saturated limiter).
        """
        waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                self._refill(now)
                cooldown = max(0.0, self._blocked_until - now)
                if cooldown == 0.0 and self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return waited
                needed = cooldown if cooldown > 0 else (1.0 - self._tokens) / self._rate
            if waited + needed > timeout:
                raise ProviderRateLimited(
                    "Local rate limiter saturated; retry shortly", retry_after=round(needed, 2)
                )
            self._sleep(needed)
            waited += needed

    def penalize(self, seconds: float) -> None:
        """Pause all callers for ``seconds`` (called after the provider returns 429)."""
        with self._lock:
            now = self._clock()
            self._blocked_until = max(self._blocked_until, now + max(0.0, seconds))
            self._tokens = 0.0


def retry_call(
    fn: Callable[[], T],
    *,
    attempts: int = 4,
    base_delay: float = 0.5,
    max_delay: float = 20.0,
    sleep: Callable[[float], None] = time.sleep,
    jitter: Callable[[], float] = random.random,
    on_retry: Callable[[int, ProviderError, float], None] | None = None,
) -> T:
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except ProviderError as exc:
            if not exc.retryable or attempt == attempts:
                raise
            if exc.retry_after is not None:
                delay = min(float(exc.retry_after), max_delay)
            else:
                backoff = min(max_delay, base_delay * (2 ** (attempt - 1)))
                delay = backoff * (0.5 + jitter() * 0.5)  # 50-100% of the backoff
            if on_retry:
                on_retry(attempt, exc, delay)
            sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover
