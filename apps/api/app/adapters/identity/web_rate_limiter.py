"""Per-IP rate limiter for web login initiation, OIDC callback & ticket exchange (B1)."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Literal, Protocol

from redis.asyncio import Redis

WebAuthEndpoint = Literal["login", "callback", "exchange"]

_MINUTE_SECONDS = 60
_HOUR_SECONDS = 3600

# (per_minute_max, per_hour_max)
WEB_AUTH_LIMITS: dict[WebAuthEndpoint, tuple[int, int]] = {
    "login": (30, 120),
    "callback": (20, 60),
    "exchange": (20, 60),
}


@dataclass(frozen=True, slots=True)
class WebAuthRateLimitDecision:
    allowed: bool
    retry_after_seconds: int | None = None
    reason: str | None = None


class WebAuthRateLimiter(Protocol):
    async def check_and_consume(
        self,
        endpoint: WebAuthEndpoint,
        ip_hash: str,
    ) -> WebAuthRateLimitDecision: ...


class InMemoryWebAuthRateLimiter:
    """Deterministic sliding-window limiter for tests."""

    def __init__(self) -> None:
        self._hits: dict[tuple[WebAuthEndpoint, str], list[float]] = {}

    def reset(self) -> None:
        self._hits.clear()

    async def check_and_consume(
        self,
        endpoint: WebAuthEndpoint,
        ip_hash: str,
    ) -> WebAuthRateLimitDecision:
        per_min, per_hour = WEB_AUTH_LIMITS[endpoint]
        now = time.time()
        key = (endpoint, ip_hash)
        hour_events = [ts for ts in self._hits.get(key, []) if now - ts < _HOUR_SECONDS]
        min_events = [ts for ts in hour_events if now - ts < _MINUTE_SECONDS]

        if len(min_events) >= per_min:
            retry_after = max(1, math.ceil(_MINUTE_SECONDS - (now - min(min_events))))
            return WebAuthRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason=f"{endpoint}_minute_limit_exceeded",
            )
        if len(hour_events) >= per_hour:
            retry_after = max(1, math.ceil(_HOUR_SECONDS - (now - min(hour_events))))
            return WebAuthRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason=f"{endpoint}_hour_limit_exceeded",
            )

        hour_events.append(now)
        self._hits[key] = hour_events
        return WebAuthRateLimitDecision(allowed=True)


class RedisWebAuthRateLimiter:
    """Atomic fixed-bucket Redis counter limiter for web auth endpoints."""

    def __init__(self, redis_url: str, *, client: Redis | None = None) -> None:  # type: ignore[type-arg]
        self._redis_url = redis_url
        self._client: Redis | None = client  # type: ignore[type-arg]

    def _get_client(self) -> Redis:  # type: ignore[type-arg]
        if self._client is None:
            self._client = Redis.from_url(self._redis_url, decode_responses=True)
        return self._client

    async def check_and_consume(
        self,
        endpoint: WebAuthEndpoint,
        ip_hash: str,
    ) -> WebAuthRateLimitDecision:
        per_min, per_hour = WEB_AUTH_LIMITS[endpoint]
        now = int(time.time())
        min_bucket = now // _MINUTE_SECONDS
        hour_bucket = now // _HOUR_SECONDS

        min_key = f"sv:webauth:{endpoint}:m:{min_bucket}:{ip_hash}"
        hour_key = f"sv:webauth:{endpoint}:h:{hour_bucket}:{ip_hash}"

        client = self._get_client()
        pipe = client.pipeline(transaction=True)
        pipe.incr(min_key)
        pipe.expire(min_key, _MINUTE_SECONDS + 30)
        pipe.incr(hour_key)
        pipe.expire(hour_key, _HOUR_SECONDS + 60)
        results = await pipe.execute()

        min_count = int(results[0])
        hour_count = int(results[2])

        if min_count > per_min:
            retry_after = max(1, _MINUTE_SECONDS - (now % _MINUTE_SECONDS))
            return WebAuthRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason=f"{endpoint}_minute_limit_exceeded",
            )
        if hour_count > per_hour:
            retry_after = max(1, _HOUR_SECONDS - (now % _HOUR_SECONDS))
            return WebAuthRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason=f"{endpoint}_hour_limit_exceeded",
            )

        return WebAuthRateLimitDecision(allowed=True)
