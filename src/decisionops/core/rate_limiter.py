from __future__ import annotations

import threading
from collections import OrderedDict
from time import monotonic
from typing import Any

from redis import Redis

from decisionops.core.logging import get_logger

logger = get_logger(__name__)

_MAX_MEMORY_BUCKETS = 10_000


class MemoryRateLimiter:
    def __init__(self, max_buckets: int = _MAX_MEMORY_BUCKETS) -> None:
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, list[float]] = OrderedDict()
        self._max_buckets = max_buckets

    def check(self, client_key: str, max_requests: int) -> bool:
        now = monotonic()
        window = 60.0
        with self._lock:
            bucket = self._buckets.get(client_key)
            if bucket is None:
                bucket = []
                self._buckets[client_key] = bucket
            bucket[:] = [ts for ts in bucket if 0 <= now - ts < window]
            if len(bucket) >= max_requests:
                return False
            bucket.append(now)
            self._buckets.move_to_end(client_key)
            while len(self._buckets) > self._max_buckets:
                self._buckets.popitem(last=False)
        return True


class RedisRateLimiter:
    _RATE_LIMIT_SCRIPT = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local current = redis.call('INCR', key)
if current == 1 then
    redis.call('EXPIRE', key, window)
end
return current
"""

    def __init__(self, redis_url: str) -> None:
        self._fallback = MemoryRateLimiter()
        self._client: Redis | None = None
        self._script: Any | None = None
        self._init_lock = threading.Lock()
        self._redis_url = redis_url

    def _get_client(self) -> Redis | None:
        client = self._client
        if client is not None:
            return client
        with self._init_lock:
            if self._client is not None:
                return self._client
            try:
                self._client = Redis.from_url(
                    self._redis_url,
                    socket_connect_timeout=1,
                    socket_timeout=1,
                    decode_responses=True,
                )
                self._client.ping()
                self._script = self._client.register_script(self._RATE_LIMIT_SCRIPT)
                return self._client
            except Exception:
                logger.warning("rate_limiter.redis_unavailable_using_memory_fallback")
                return None

    def check(self, client_key: str, max_requests: int) -> bool:
        client = self._get_client()
        if client is not None and self._script is not None:
            try:
                key = f"decisionops:ratelimit:{client_key}"
                current_count = int(self._script(keys=[key], args=[max_requests, 60]))
                return current_count <= max_requests
            except Exception:
                logger.debug("rate_limiter.redis_command_failed_using_fallback")
        return self._fallback.check(client_key, max_requests)


_rate_limiter: MemoryRateLimiter | RedisRateLimiter | None = None
_rate_limiter_init_lock = threading.Lock()


def get_rate_limiter(redis_url: str | None = None) -> MemoryRateLimiter | RedisRateLimiter:
    global _rate_limiter
    limiter = _rate_limiter
    if limiter is not None:
        return limiter
    with _rate_limiter_init_lock:
        if _rate_limiter is not None:
            return _rate_limiter
        _rate_limiter = RedisRateLimiter(redis_url) if redis_url else MemoryRateLimiter()
        return _rate_limiter


def reset_rate_limiter() -> None:
    global _rate_limiter
    _rate_limiter = None
