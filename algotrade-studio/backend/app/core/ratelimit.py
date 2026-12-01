"""HTTP request rate limiting (per client IP, per named bucket).

Fixed-window counters. In-memory by default; Redis-backed (shared across workers) when a
Redis URL is configured and reachable. Login/setup use a much stricter bucket than the
rest of the API.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Protocol

from fastapi import Request

from app.core.errors import RateLimitedError

log = logging.getLogger(__name__)


class CounterBackend(Protocol):
    def hit(self, key: str, window_seconds: int) -> tuple[int, float]:
        """Increment and return (count_in_window, seconds_until_window_resets)."""


class MemoryCounter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._windows: dict[str, tuple[float, int]] = {}
        self._lock = threading.Lock()
        self._last_sweep = clock()

    def hit(self, key: str, window_seconds: int) -> tuple[int, float]:
        now = self._clock()
        with self._lock:
            if now - self._last_sweep > 300:  # drop expired windows so memory stays bounded
                self._windows = {k: v for k, v in self._windows.items() if v[0] > now}
                self._last_sweep = now
            reset_at, count = self._windows.get(key, (0.0, 0))
            if reset_at <= now:
                reset_at, count = now + window_seconds, 0
            count += 1
            self._windows[key] = (reset_at, count)
            return count, max(0.0, reset_at - now)


class RedisCounter:
    def __init__(self, url: str) -> None:
        import redis

        self._client = redis.Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1)
        self._fallback = MemoryCounter()

    def hit(self, key: str, window_seconds: int) -> tuple[int, float]:
        redis_key = f"algotrade:rl:{key}"
        try:
            pipe = self._client.pipeline()
            pipe.incr(redis_key)
            pipe.ttl(redis_key)
            count, ttl = pipe.execute()
            if ttl is None or ttl < 0:
                self._client.expire(redis_key, window_seconds)
                ttl = window_seconds
            return int(count), float(ttl)
        except Exception as exc:
            # Fail open to a local counter: a Redis outage must not lock users out.
            log.warning("redis rate limiter unavailable, using local counter: %s", exc)
            return self._fallback.hit(key, window_seconds)


def build_counter(redis_url: str | None) -> CounterBackend:
    if redis_url:
        return RedisCounter(redis_url)
    return MemoryCounter()


def client_ip(request: Request) -> str:
    # X-Forwarded-For is deliberately ignored: this app is served directly on localhost,
    # and trusting a client-supplied header would let anyone dodge the limiter.
    return request.client.host if request.client else "unknown"


def rate_limit(bucket: str, limit_attr: str, window_seconds: int = 60) -> Callable[[Request], None]:
    """Dependency factory. ``limit_attr`` names the Settings field holding the limit."""

    def dependency(request: Request) -> None:
        settings = request.app.state.settings
        limit = getattr(settings, limit_attr)
        counter: CounterBackend = request.app.state.rate_counter
        count, reset_in = counter.hit(f"{bucket}:{client_ip(request)}", window_seconds)
        if count > limit:
            retry_after = max(1, int(reset_in) + 1)
            raise RateLimitedError(
                "Too many requests; slow down.",
                headers={"Retry-After": str(retry_after)},
                details={"retry_after_seconds": retry_after},
            )

    return dependency
