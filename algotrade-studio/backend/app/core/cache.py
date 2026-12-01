"""Small JSON cache with two interchangeable backends.

* `MemoryCache` - per-process, thread-safe, bounded (default).
* `RedisCache` - shared across processes; used when ``ALGO_REDIS_URL`` is set *and*
  reachable. If Redis is configured but down at startup we log a warning and fall back
  to memory rather than refusing to start: the cache is an optimisation, never a
  source of truth.

Values must be JSON-serialisable (both backends store JSON so behaviour is identical).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Protocol

log = logging.getLogger(__name__)


class Cache(Protocol):
    backend: str

    def get(self, key: str) -> Any | None: ...
    def set(self, key: str, value: Any, ttl: float) -> None: ...
    def delete(self, key: str) -> None: ...
    def ping(self) -> bool: ...


class MemoryCache:
    backend = "memory"

    def __init__(self, max_entries: int = 2048) -> None:
        self._data: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._max = max_entries
        self._lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            expires, raw = item
            if expires < time.monotonic():
                del self._data[key]
                return None
            self._data.move_to_end(key)
        return json.loads(raw)

    def set(self, key: str, value: Any, ttl: float) -> None:
        raw = json.dumps(value, default=str)
        with self._lock:
            self._data[key] = (time.monotonic() + ttl, raw)
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def ping(self) -> bool:
        return True


class RedisCache:
    backend = "redis"

    def __init__(self, url: str, prefix: str = "algotrade:") -> None:
        import redis

        self._client = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)
        self._prefix = prefix

    def get(self, key: str) -> Any | None:
        try:
            raw = self._client.get(self._prefix + key)
        except Exception as exc:  # cache failure must never break a request
            log.warning("redis get failed: %s", exc)
            return None
        return None if raw is None else json.loads(raw)

    def set(self, key: str, value: Any, ttl: float) -> None:
        try:
            self._client.set(self._prefix + key, json.dumps(value, default=str), px=max(1, int(ttl * 1000)))
        except Exception as exc:
            log.warning("redis set failed: %s", exc)

    def delete(self, key: str) -> None:
        try:
            self._client.delete(self._prefix + key)
        except Exception as exc:
            log.warning("redis delete failed: %s", exc)

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())
        except Exception:
            return False


def build_cache(redis_url: str | None) -> Cache:
    if redis_url:
        cache = RedisCache(redis_url)
        if cache.ping():
            log.info("using Redis cache")
            return cache
        log.warning("ALGO_REDIS_URL is set but Redis is unreachable; falling back to in-memory cache")
    return MemoryCache()
