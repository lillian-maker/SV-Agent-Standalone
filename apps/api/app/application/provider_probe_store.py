"""Redis-backed verification state and per-tenant probe cooldown store (M3-3 / Q2=A).

Security invariants:
- Fingerprints are HMAC-SHA256 using a server-derived key over the FULL api_key
  and credential metadata (never masked_key / last-4).
- Redis stores ONLY `{fingerprint, ok, category, detail, checked_at}` — zero
  secret fragments, zero upstream raw response bodies, zero account identifiers.
- Redis unavailability fails soft: reads return None (`configured_unverified`),
  never falsely reporting `verified`.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID

import redis as redis_client

from app.domain.providers.credentials import ProviderKey
from app.settings import Settings, settings

LOGGER = logging.getLogger(__name__)

PROBE_VERIFICATION_TTL_SECONDS = 30 * 86400
DEFAULT_PROBE_COOLDOWN_SECONDS = 10
_VERIFY_KEY_PREFIX = "rem:provider-probe:"
_COOLDOWN_KEY_PREFIX = "rem:provider-probe-cooldown:"
_FINGERPRINT_DOMAIN = b"rem:provider-probe-fingerprint:v1"
_EPHEMERAL_FALLBACK_KEY = secrets.token_bytes(32)


@dataclass(frozen=True, slots=True)
class ProbeVerificationRecord:
    fingerprint: str
    ok: bool
    category: str
    detail: str
    checked_at: datetime


def resolve_probe_fingerprint_key(cfg: Settings = settings) -> bytes:
    """Derive a domain-separated HMAC key from existing server secrets."""
    for secret in (
        cfg.credential_encryption_key,
        cfg.identity_hash_key,
        cfg.resource_ticket_secret,
        cfg.settings_write_token,
    ):
        if secret is not None:
            raw = secret.get_secret_value().strip()
            if raw:
                return hmac.new(raw.encode("utf-8"), _FINGERPRINT_DOMAIN, hashlib.sha256).digest()
    return _EPHEMERAL_FALLBACK_KEY


def compute_credential_fingerprint(
    *,
    provider_key: ProviderKey,
    source: str,
    revision: int | None,
    base_url: str,
    model: str,
    api_key: str,
    key: bytes | None = None,
) -> str:
    """Compute HMAC-SHA256 fingerprint over full credential state (no masked_key)."""
    signing_key = key if key is not None else resolve_probe_fingerprint_key()
    payload = "\x1f".join(
        [
            provider_key.value,
            source,
            "" if revision is None else str(revision),
            base_url.rstrip("/"),
            model.strip(),
            api_key,
        ]
    ).encode("utf-8")
    return hmac.new(signing_key, payload, hashlib.sha256).hexdigest()


def fingerprints_match(expected: str, actual: str) -> bool:
    return hmac.compare_digest(expected, actual)


class ProviderProbeStore(Protocol):
    async def get_verification(
        self, tenant_id: UUID, provider_key: ProviderKey
    ) -> ProbeVerificationRecord | None: ...

    async def set_verification(
        self, tenant_id: UUID, provider_key: ProviderKey, record: ProbeVerificationRecord
    ) -> None: ...

    async def clear_verification(self, tenant_id: UUID, provider_key: ProviderKey) -> None: ...

    async def acquire_cooldown(
        self,
        tenant_id: UUID,
        provider_key: ProviderKey,
        *,
        cooldown_seconds: int = DEFAULT_PROBE_COOLDOWN_SECONDS,
    ) -> tuple[bool, int]: ...


def _verification_key(tenant_id: UUID, provider_key: ProviderKey) -> str:
    return f"{_VERIFY_KEY_PREFIX}{tenant_id}:{provider_key.value}"


def _cooldown_key(tenant_id: UUID, provider_key: ProviderKey) -> str:
    return f"{_COOLDOWN_KEY_PREFIX}{tenant_id}:{provider_key.value}"


def _serialize_record(record: ProbeVerificationRecord) -> str:
    return json.dumps(
        {
            "fingerprint": record.fingerprint,
            "ok": record.ok,
            "category": record.category,
            "detail": record.detail,
            "checked_at": record.checked_at.astimezone(UTC).isoformat(),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _deserialize_record(raw: str) -> ProbeVerificationRecord | None:
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    fingerprint = payload.get("fingerprint")
    ok = payload.get("ok")
    category = payload.get("category")
    detail = payload.get("detail")
    checked_at_raw = payload.get("checked_at")
    if (
        not isinstance(fingerprint, str)
        or not fingerprint
        or not isinstance(ok, bool)
        or not isinstance(category, str)
        or not isinstance(detail, str)
        or not isinstance(checked_at_raw, str)
    ):
        return None
    try:
        checked_at = datetime.fromisoformat(checked_at_raw)
    except ValueError:
        return None
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=UTC)
    return ProbeVerificationRecord(
        fingerprint=fingerprint,
        ok=ok,
        category=category,
        detail=detail,
        checked_at=checked_at.astimezone(UTC),
    )


class RedisProviderProbeStore:
    def __init__(
        self,
        *,
        redis_url: str | None = None,
        ttl_seconds: int = PROBE_VERIFICATION_TTL_SECONDS,
    ) -> None:
        self._redis_url = redis_url
        self._ttl_seconds = ttl_seconds

    def _client(self) -> redis_client.Redis:
        return redis_client.Redis.from_url(
            self._redis_url or settings.redis_url,
            socket_connect_timeout=0.2,
            socket_timeout=0.2,
            decode_responses=True,
        )

    def _get_sync(self, key: str) -> str | None:
        client = self._client()
        try:
            raw = client.get(key)
        finally:
            client.close()
        return None if raw is None else str(raw)

    def _set_sync(self, key: str, value: str, ex: int) -> None:
        client = self._client()
        try:
            client.set(key, value, ex=ex)
        finally:
            client.close()

    def _delete_sync(self, key: str) -> None:
        client = self._client()
        try:
            client.delete(key)
        finally:
            client.close()

    def _acquire_cooldown_sync(self, key: str, cooldown_seconds: int) -> tuple[bool, int]:
        client = self._client()
        try:
            acquired = bool(client.set(key, "1", nx=True, ex=cooldown_seconds))
            if acquired:
                return True, 0
            ttl = client.ttl(key)
            retry_after = int(ttl) if isinstance(ttl, int) and ttl > 0 else cooldown_seconds
            return False, retry_after
        finally:
            client.close()

    async def get_verification(
        self, tenant_id: UUID, provider_key: ProviderKey
    ) -> ProbeVerificationRecord | None:
        try:
            raw = await asyncio.to_thread(self._get_sync, _verification_key(tenant_id, provider_key))
        except (redis_client.RedisError, OSError, TimeoutError) as exc:
            LOGGER.warning(
                "failed to read provider probe verification from Redis; degrading to unverified",
                extra={
                    "event": "provider_probe_redis_read_failed",
                    "provider_key": provider_key.value,
                    "error_type": type(exc).__name__,
                },
            )
            return None
        if raw is None:
            return None
        return _deserialize_record(raw)

    async def set_verification(
        self, tenant_id: UUID, provider_key: ProviderKey, record: ProbeVerificationRecord
    ) -> None:
        try:
            await asyncio.to_thread(
                self._set_sync,
                _verification_key(tenant_id, provider_key),
                _serialize_record(record),
                self._ttl_seconds,
            )
        except (redis_client.RedisError, OSError, TimeoutError) as exc:
            LOGGER.warning(
                "failed to persist provider probe verification to Redis",
                extra={
                    "event": "provider_probe_redis_write_failed",
                    "provider_key": provider_key.value,
                    "error_type": type(exc).__name__,
                },
            )

    async def clear_verification(self, tenant_id: UUID, provider_key: ProviderKey) -> None:
        try:
            await asyncio.to_thread(
                self._delete_sync,
                _verification_key(tenant_id, provider_key),
            )
        except (redis_client.RedisError, OSError, TimeoutError) as exc:
            LOGGER.warning(
                "failed to clear provider probe verification in Redis",
                extra={
                    "event": "provider_probe_redis_clear_failed",
                    "provider_key": provider_key.value,
                    "error_type": type(exc).__name__,
                },
            )

    async def acquire_cooldown(
        self,
        tenant_id: UUID,
        provider_key: ProviderKey,
        *,
        cooldown_seconds: int = DEFAULT_PROBE_COOLDOWN_SECONDS,
    ) -> tuple[bool, int]:
        if cooldown_seconds <= 0:
            return True, 0
        try:
            return await asyncio.to_thread(
                self._acquire_cooldown_sync,
                _cooldown_key(tenant_id, provider_key),
                cooldown_seconds,
            )
        except (redis_client.RedisError, OSError, TimeoutError) as exc:
            LOGGER.warning(
                "failed to check provider probe cooldown in Redis; allowing request",
                extra={
                    "event": "provider_probe_cooldown_redis_failed",
                    "provider_key": provider_key.value,
                    "error_type": type(exc).__name__,
                },
            )
            return True, 0


class InMemoryProviderProbeStore:
    """Thread-safe-enough in-memory probe store for unit and integration tests."""

    def __init__(self) -> None:
        self._records: dict[tuple[UUID, ProviderKey], ProbeVerificationRecord] = {}
        self._cooldown_until: dict[tuple[UUID, ProviderKey], float] = {}

    async def get_verification(
        self, tenant_id: UUID, provider_key: ProviderKey
    ) -> ProbeVerificationRecord | None:
        return self._records.get((tenant_id, provider_key))

    async def set_verification(
        self, tenant_id: UUID, provider_key: ProviderKey, record: ProbeVerificationRecord
    ) -> None:
        self._records[(tenant_id, provider_key)] = record

    async def clear_verification(self, tenant_id: UUID, provider_key: ProviderKey) -> None:
        self._records.pop((tenant_id, provider_key), None)

    async def acquire_cooldown(
        self,
        tenant_id: UUID,
        provider_key: ProviderKey,
        *,
        cooldown_seconds: int = DEFAULT_PROBE_COOLDOWN_SECONDS,
    ) -> tuple[bool, int]:
        import math
        import time

        key = (tenant_id, provider_key)
        now = time.monotonic()
        expires_at = self._cooldown_until.get(key, 0.0)
        if now < expires_at:
            return False, max(1, math.ceil(expires_at - now))
        self._cooldown_until[key] = now + cooldown_seconds
        return True, 0

    def reset_cooldowns(self) -> None:
        self._cooldown_until.clear()
