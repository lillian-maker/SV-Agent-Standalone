"""Provisioning anti-abuse rate limiter (D-69 / sage-identity-provisioning-v1).

Thresholds:
- Same IP hash: 3 / hour, 10 / day
- Same device fingerprint hash: 2 / day
Linked steady reads never call this limiter and do not consume quota.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Protocol

from redis.asyncio import Redis

IP_HOURLY_MAX = 3
IP_DAILY_MAX = 10
DEVICE_DAILY_MAX = 2

_HOUR_SECONDS = 3600
_DAY_SECONDS = 86400


@dataclass(frozen=True, slots=True)
class ProvisioningRateLimitDecision:
    allowed: bool
    retry_after_seconds: int | None = None
    reason: str | None = None


class ProvisioningRateLimiter(Protocol):
    async def check_and_consume(
        self,
        ip_hash: str,
        device_hash: str,
    ) -> ProvisioningRateLimitDecision: ...


class InMemoryProvisioningRateLimiter:
    """Deterministic sliding-window limiter for unit/integration tests."""

    def __init__(self) -> None:
        self._ip_hits: dict[str, list[float]] = {}
        self._device_hits: dict[str, list[float]] = {}

    def reset(self) -> None:
        self._ip_hits.clear()
        self._device_hits.clear()

    async def check_and_consume(
        self,
        ip_hash: str,
        device_hash: str,
    ) -> ProvisioningRateLimitDecision:
        now = time.time()
        ip_events = [ts for ts in self._ip_hits.get(ip_hash, []) if now - ts < _DAY_SECONDS]
        ip_hour_events = [ts for ts in ip_events if now - ts < _HOUR_SECONDS]
        dev_events = [ts for ts in self._device_hits.get(device_hash, []) if now - ts < _DAY_SECONDS]

        if len(ip_hour_events) >= IP_HOURLY_MAX:
            retry_after = max(1, math.ceil(_HOUR_SECONDS - (now - min(ip_hour_events))))
            return ProvisioningRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason="ip_hourly_limit_exceeded",
            )
        if len(ip_events) >= IP_DAILY_MAX:
            retry_after = max(1, math.ceil(_DAY_SECONDS - (now - min(ip_events))))
            return ProvisioningRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason="ip_daily_limit_exceeded",
            )
        if len(dev_events) >= DEVICE_DAILY_MAX:
            retry_after = max(1, math.ceil(_DAY_SECONDS - (now - min(dev_events))))
            return ProvisioningRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason="device_daily_limit_exceeded",
            )

        ip_events.append(now)
        dev_events.append(now)
        self._ip_hits[ip_hash] = ip_events
        self._device_hits[device_hash] = dev_events
        return ProvisioningRateLimitDecision(allowed=True)


class RedisProvisioningRateLimiter:
    """Fixed-bucket Redis counter limiter implementing D-69 thresholds."""

    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._client: Redis | None = None  # type: ignore[type-arg]

    def _get_client(self) -> Redis:  # type: ignore[type-arg]
        if self._client is None:
            self._client = Redis.from_url(self._redis_url, decode_responses=True)
        return self._client

    async def check_and_consume(
        self,
        ip_hash: str,
        device_hash: str,
    ) -> ProvisioningRateLimitDecision:
        now = int(time.time())
        hour_bucket = now // _HOUR_SECONDS
        day_bucket = now // _DAY_SECONDS

        ip_hour_key = f"sv:prov:ip:h:{hour_bucket}:{ip_hash}"
        ip_day_key = f"sv:prov:ip:d:{day_bucket}:{ip_hash}"
        dev_day_key = f"sv:prov:dev:d:{day_bucket}:{device_hash}"

        client = self._get_client()
        ip_hour_raw, ip_day_raw, dev_day_raw = await client.mget(
            ip_hour_key, ip_day_key, dev_day_key
        )
        ip_hour_count = int(ip_hour_raw or 0)
        ip_day_count = int(ip_day_raw or 0)
        dev_day_count = int(dev_day_raw or 0)

        if ip_hour_count >= IP_HOURLY_MAX:
            retry_after = max(1, _HOUR_SECONDS - (now % _HOUR_SECONDS))
            return ProvisioningRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason="ip_hourly_limit_exceeded",
            )
        if ip_day_count >= IP_DAILY_MAX:
            retry_after = max(1, _DAY_SECONDS - (now % _DAY_SECONDS))
            return ProvisioningRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason="ip_daily_limit_exceeded",
            )
        if dev_day_count >= DEVICE_DAILY_MAX:
            retry_after = max(1, _DAY_SECONDS - (now % _DAY_SECONDS))
            return ProvisioningRateLimitDecision(
                allowed=False,
                retry_after_seconds=retry_after,
                reason="device_daily_limit_exceeded",
            )

        pipe = client.pipeline(transaction=True)
        pipe.incr(ip_hour_key)
        pipe.expire(ip_hour_key, _HOUR_SECONDS + 60)
        pipe.incr(ip_day_key)
        pipe.expire(ip_day_key, _DAY_SECONDS + 60)
        pipe.incr(dev_day_key)
        pipe.expire(dev_day_key, _DAY_SECONDS + 60)
        await pipe.execute()
        return ProvisioningRateLimitDecision(allowed=True)
