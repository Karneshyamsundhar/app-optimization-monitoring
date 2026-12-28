"""Redis cache. If Redis is down, the app keeps working and reads from PostgreSQL."""

import json
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from redis import Redis, RedisError

from app.observability import CACHE

logger = logging.getLogger("app.cache")

RETRY_AFTER_SECONDS = 5


class Cache:
    def __init__(self, url: str, ttl_seconds: int, enabled: bool = True):
        self._redis = Redis.from_url(
            url, socket_timeout=0.25, socket_connect_timeout=0.25, decode_responses=True
        )
        self._ttl = ttl_seconds
        self._enabled = enabled
        self._down_until = 0.0
        # When a popular entry expires, one thread reloads it while the others wait,
        # instead of all of them running the same heavy query.
        self._locks = [threading.Lock() for _ in range(64)]

    def get_or_load(self, key: str, load: Callable[[], Any]) -> Any:
        """Return the cached value, or call `load` and cache the result."""
        if not self._enabled:
            return load()
        if (value := self._get(key)) is not None:
            CACHE.labels("hit").inc()
            return value
        with self._locks[hash(key) % len(self._locks)]:
            if (value := self._get(key)) is not None:
                CACHE.labels("hit").inc()
                return value
            CACHE.labels("miss").inc()
            value = load()
            self._call(lambda: self._redis.set(key, json.dumps(value), ex=self._ttl))
            return value

    def delete(self, key: str) -> None:
        if self._enabled:
            self._call(lambda: self._redis.delete(key))

    def ping(self) -> bool:
        try:
            return bool(self._redis.ping())
        except RedisError:
            return False

    def close(self) -> None:
        self._redis.close()

    def _get(self, key: str) -> Any:
        raw = self._call(lambda: self._redis.get(key))
        return None if raw is None else json.loads(raw)

    def _call(self, operation: Callable[[], Any]) -> Any:
        # After a failure, skip Redis briefly so requests do not each wait for a timeout.
        if time.monotonic() < self._down_until:
            return None
        try:
            return operation()
        except RedisError as error:
            self._down_until = time.monotonic() + RETRY_AFTER_SECONDS
            CACHE.labels("error").inc()
            logger.warning("Redis is unavailable, using the database: %s", error)
            return None
