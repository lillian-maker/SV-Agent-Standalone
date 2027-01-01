"""Platform-managed model credential service with fail-closed kill switch (B4 / AD-6).

Priority inside platform-managed credentials:
1. ``platform_managed_credentials`` DB row:
   - ``enabled=True`` -> use DB row (encrypted via MultiFernet).
   - ``enabled=False`` -> explicitly disabled (DOES NOT fall through to env).
2. Dedicated env secrets (``REM_PLATFORM_MANAGED_*``).

Redis override fail-closed rule (coordinator approval Q6 ③):
- If Redis override lookup fails or times out, treat platform-managed credentials
  as DISABLED (return ``False, "redis_unavailable_fail_closed"``), NEVER allow by default.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Mapping

import redis as redis_client
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.platform_credential_repository import PlatformCredentialRepository
from app.domain.providers.credentials import (
    ProviderDefinition,
    ProviderKey,
    ResolvedCredential,
    provider_definition,
)
from app.domain.providers.errors import CredentialEncryptionUnavailable
from app.ports.credential_cipher import CredentialCipher
from app.settings import Settings, settings

LOGGER = logging.getLogger(__name__)

PLATFORM_CREDENTIALS_DISABLED_CODE = "PLATFORM_CREDENTIALS_DISABLED"
_FALSY_TOKENS: frozenset[str] = frozenset({"0", "false", "off", "no", "disabled"})
_TRUTHY_TOKENS: frozenset[str] = frozenset({"1", "true", "on", "yes", "enabled"})


class PlatformManagedCredentialsDisabledError(Exception):
    code = PLATFORM_CREDENTIALS_DISABLED_CODE


def _read_redis_override_sync(redis_url: str, key: str) -> str | None:
    client = redis_client.Redis.from_url(
        redis_url,
        socket_connect_timeout=0.2,
        socket_timeout=0.2,
        decode_responses=True,
    )
    try:
        raw = client.get(key)
    finally:
        client.close()
    if raw is None:
        return None
    return str(raw).strip().lower()


async def is_platform_managed_credentials_enabled(
    *,
    cfg: Settings | None = None,
) -> tuple[bool, str]:
    """Return (enabled, source); fails CLOSED if Redis is unreachable or invalid."""
    active_cfg = cfg or settings
    if not active_cfg.platform_managed_credentials_enabled:
        return False, "env"
    try:
        override = await asyncio.to_thread(
            _read_redis_override_sync,
            active_cfg.redis_url,
            active_cfg.platform_managed_credentials_redis_key,
        )
    except (redis_client.RedisError, OSError, TimeoutError) as exc:
        LOGGER.warning(
            "platform managed credentials Redis check failed; failing closed",
            extra={
                "event": "platform_credentials_redis_check_failed",
                "error_type": type(exc).__name__,
            },
        )
        return False, "redis_unavailable_fail_closed"

    if override in _FALSY_TOKENS:
        return False, "redis_override"
    if override in _TRUTHY_TOKENS or override is None:
        return True, "redis_override" if override is not None else "env"
    return False, "redis_override_invalid_fail_closed"


def _secret_value(raw: object) -> str:
    if isinstance(raw, SecretStr):
        return raw.get_secret_value().strip()
    if isinstance(raw, str):
        return raw.strip()
    return ""


class PlatformCredentialService:
    """Resolves platform-managed credentials without ever exposing them to tenants."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        cipher: CredentialCipher | None,
        environment: Mapping[str, str] | None = None,
        cfg: Settings | None = None,
    ) -> None:
        self._repo = PlatformCredentialRepository(session)
        self._cipher = cipher
        self._environment = environment or {}
        self._cfg = cfg or settings

    async def resolve(
        self,
        provider_key: ProviderKey,
        *,
        raise_if_disabled: bool = False,
    ) -> ResolvedCredential | None:
        enabled, source = await is_platform_managed_credentials_enabled(cfg=self._cfg)
        if not enabled:
            if raise_if_disabled:
                raise PlatformManagedCredentialsDisabledError(
                    f"Platform-managed credentials are disabled (source={source})."
                )
            return None

        # Priority 1: DB governance table row (enabled=False explicitly blocks env fallback).
        record = await self._repo.get(provider_key.value)
        if record is not None:
            if not record.enabled:
                return None
            if self._cipher is None:
                raise CredentialEncryptionUnavailable(
                    "Set REM_CREDENTIAL_ENCRYPTION_KEY to read platform-managed credentials."
                )
            return ResolvedCredential(
                provider_key=provider_key,
                base_url=record.base_url,
                model=record.model,
                api_key=self._cipher.decrypt(record.encrypted_api_key),
                source="platform_managed",
            )

        # Priority 2: Dedicated REM_PLATFORM_MANAGED_* env settings.
        env_secret = self._env_secret_for(provider_key)
        if not env_secret:
            return None
        definition = provider_definition(provider_key)
        return ResolvedCredential(
            provider_key=provider_key,
            base_url=definition.default_base_url,
            model=self._env_model_for(provider_key, definition),
            api_key=env_secret,
            source="platform_managed",
        )

    def _env_model_for(
        self,
        provider_key: ProviderKey,
        definition: ProviderDefinition,
    ) -> str:
        candidates = [f"REM_PLATFORM_MANAGED_{provider_key.value.upper()}_MODEL"]
        if provider_key is ProviderKey.TOKENHUB:
            candidates.extend(["REM_TOKENHUB_TEXT_MODEL", "REM_TOKENHUB_MODEL"])
        for env_name in candidates:
            val = self._environment.get(env_name, "").strip()
            if val:
                return val
            proc_val = os.environ.get(env_name, "").strip()
            if proc_val:
                return proc_val
        return definition.default_model

    def _env_secret_for(self, provider_key: ProviderKey) -> str:
        mapping = {
            ProviderKey.TOKENHUB: _secret_value(self._cfg.platform_managed_tokenhub_api_key),
            ProviderKey.TENCENT_MPS: _secret_value(self._cfg.platform_managed_tencent_mps_secret),
            ProviderKey.TENCENT_VOD_AIGC: _secret_value(
                self._cfg.platform_managed_tencent_vod_aigc_secret
            ),
            ProviderKey.OPENAI: _secret_value(self._cfg.platform_managed_openai_api_key),
        }
        val = mapping.get(provider_key, "")
        if val:
            return val
        env_name = f"REM_PLATFORM_MANAGED_{provider_key.value.upper()}_API_KEY"
        return self._environment.get(env_name, "").strip()
