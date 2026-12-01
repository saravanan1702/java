"""Cache, rate-limit counters (memory + real Redis), logging redaction."""

from __future__ import annotations

import logging
import shutil
import socket
import subprocess
import time

import pytest

from app.core import cache as cache_module
from app.core.cache import MemoryCache, RedisCache, build_cache
from app.core.logging import RedactingFilter, RingBufferHandler, redact_text
from app.core.ratelimit import MemoryCounter, RedisCounter, build_counter


# ============================================================================== memory cache
def test_memory_cache_roundtrip_and_ttl(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cache_module.time, "monotonic", lambda: now[0])
    cache = MemoryCache()
    cache.set("k", {"a": [1, 2, {"b": None}]}, ttl=10)
    assert cache.get("k") == {"a": [1, 2, {"b": None}]}
    now[0] += 9.9
    assert cache.get("k") is not None
    now[0] += 0.2
    assert cache.get("k") is None  # expired
    assert cache.get("missing") is None and cache.ping() and cache.backend == "memory"


def test_memory_cache_returns_independent_copies():
    cache = MemoryCache()
    cache.set("k", {"list": [1]}, ttl=10)
    cache.get("k")["list"].append(2)
    assert cache.get("k") == {"list": [1]}  # mutating a result cannot corrupt the cache


def test_memory_cache_is_bounded_and_evicts_least_recently_used():
    cache = MemoryCache(max_entries=3)
    for i in range(3):
        cache.set(f"k{i}", i, ttl=60)
    cache.get("k0")  # touch k0 -> k1 is now the oldest
    cache.set("k3", 3, ttl=60)
    assert cache.get("k1") is None and cache.get("k0") == 0 and cache.get("k3") == 3
    cache.delete("k0")
    assert cache.get("k0") is None


# ============================================================================== memory rate counter
def test_memory_counter_windows_and_reset():
    now = [0.0]
    counter = MemoryCounter(clock=lambda: now[0])
    assert [counter.hit("a", 60)[0] for _ in range(3)] == [1, 2, 3]
    assert counter.hit("b", 60)[0] == 1  # keys are independent
    count, reset_in = counter.hit("a", 60)
    assert count == 4 and reset_in == pytest.approx(60)
    now[0] = 61
    assert counter.hit("a", 60)[0] == 1  # new window


def test_memory_counter_sweeps_expired_windows():
    now = [0.0]
    counter = MemoryCounter(clock=lambda: now[0])
    for i in range(50):
        counter.hit(f"ip{i}", 10)
    now[0] = 1000
    counter.hit("fresh", 10)
    assert len(counter._windows) == 1  # memory stays bounded


# ============================================================================== logging
@pytest.mark.parametrize(
    ("raw", "must_not_contain"),
    [
        ("calling with api_key=PKABCDEF123456 now", "PKABCDEF123456"),
        ("secret: 's3cr3t-value-123' rejected", "s3cr3t-value-123"),
        ('{"password": "hunter2hunter2"}', "hunter2hunter2"),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abcdefghijklmnop", "eyJhbGciOiJIUzI1NiJ9"),
        ("GET https://api.telegram.org/bot123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw/getMe", "AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"),
        ("token=abc123def456", "abc123def456"),
    ],
)  # fmt: skip
def test_redaction(raw, must_not_contain):
    out = redact_text(raw)
    assert must_not_contain not in out and "REDACTED" in out


def test_redaction_leaves_ordinary_text_alone():
    msg = "GET /api/market/bars -> 200 (12 ms) [abc123]"
    assert redact_text(msg) == msg


def test_redacting_filter_and_ring_buffer_never_store_secrets():
    handler = RingBufferHandler(capacity=5)
    handler.addFilter(RedactingFilter())
    logger = logging.getLogger("test.redaction")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        logger.info("loaded config api_key=%s", "PKSUPERSECRETKEY123")
        try:
            raise RuntimeError("failed with secret=topsecretvalue99")
        except RuntimeError:
            logger.exception("boom")
    finally:
        logger.removeHandler(handler)
    dump = str(handler.snapshot())
    assert "PKSUPERSECRETKEY123" not in dump and "topsecretvalue99" not in dump


def test_ring_buffer_order_limit_level_and_capacity():
    handler = RingBufferHandler(capacity=3)
    logger = logging.getLogger("test.ring")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        for i in range(5):
            logger.info("info %d", i)
        logger.error("an error")
    finally:
        logger.removeHandler(handler)
    snap = handler.snapshot(limit=10)
    assert [r["message"] for r in snap] == [
        "an error",
        "info 4",
        "info 3",
    ]  # newest first, capped at capacity
    assert [r["message"] for r in handler.snapshot(min_level="ERROR")] == ["an error"]
    assert len(handler.snapshot(limit=2)) == 2


# ============================================================================== Redis (real server)
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def redis_url(tmp_path_factory):
    binary = shutil.which("redis-server")
    if binary is None:
        pytest.skip("redis-server not installed")
    port = _free_port()
    proc = subprocess.Popen(  # noqa: S603 - trusted local binary, test-only
        [binary, "--port", str(port), "--bind", "127.0.0.1", "--save", "", "--appendonly", "no",
         "--dir", str(tmp_path_factory.mktemp("redis"))],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    url = f"redis://127.0.0.1:{port}/0"
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                break
        except OSError:
            time.sleep(0.05)
    else:
        proc.kill()
        pytest.skip("redis-server did not start")
    yield url
    proc.terminate()
    proc.wait(timeout=5)


@pytest.mark.redis
def test_redis_cache_roundtrip_ttl_and_delete(redis_url):
    cache = RedisCache(redis_url, prefix="t1:")
    assert cache.ping() and cache.backend == "redis"
    cache.set("k", {"x": [1, 2]}, ttl=0.3)
    assert cache.get("k") == {"x": [1, 2]}
    time.sleep(0.45)
    assert cache.get("k") is None  # real server-side expiry
    cache.set("d", 1, ttl=30)
    cache.delete("d")
    assert cache.get("d") is None


@pytest.mark.redis
def test_redis_cache_is_shared_between_instances(redis_url):
    RedisCache(redis_url, prefix="t2:").set("shared", "yes", ttl=30)
    assert RedisCache(redis_url, prefix="t2:").get("shared") == "yes"
    assert RedisCache(redis_url, prefix="other:").get("shared") is None  # prefixes isolate


@pytest.mark.redis
def test_redis_counter_counts_per_window_and_is_shared(redis_url):
    a, b = RedisCounter(redis_url), RedisCounter(redis_url)
    key = f"rl-{time.time_ns()}"
    assert a.hit(key, 60)[0] == 1
    assert b.hit(key, 60)[0] == 2  # two workers see one counter
    count, ttl = a.hit(key, 60)
    assert count == 3 and 0 < ttl <= 60


@pytest.mark.redis
def test_redis_counter_window_expires(redis_url):
    counter = RedisCounter(redis_url)
    key = f"rl-exp-{time.time_ns()}"
    counter.hit(key, 1)
    time.sleep(1.2)
    assert counter.hit(key, 1)[0] == 1


@pytest.mark.redis
def test_build_helpers_choose_redis_when_reachable(redis_url):
    assert build_cache(redis_url).backend == "redis"
    assert isinstance(build_counter(redis_url), RedisCounter)


def test_unreachable_redis_falls_back_instead_of_failing():
    dead = f"redis://127.0.0.1:{_free_port()}/0"
    assert build_cache(dead).backend == "memory"  # cache is an optimisation, never a hard dependency
    counter = RedisCounter(dead)
    assert [counter.hit("k", 60)[0] for _ in range(3)] == [1, 2, 3]  # fails open to a local counter
    assert RedisCache(dead).get("k") is None  # errors swallowed, treated as a miss
    RedisCache(dead).set("k", 1, ttl=1)  # and no exception on write either


def test_build_helpers_default_to_memory():
    assert build_cache(None).backend == "memory"
    assert isinstance(build_counter(None), MemoryCounter)
