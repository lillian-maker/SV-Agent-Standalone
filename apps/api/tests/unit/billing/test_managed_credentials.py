"""TDD unit tests for platform-managed credentials, Redis fail-closed, priority, and rotation."""

from __future__ import annotations

import pytest
import redis as redis_client
from cryptography.fernet import Fernet

from app.adapters.crypto.fernet_cipher import FernetCredentialCipher
from app.application.platform_credentials import (
    PLATFORM_CREDENTIALS_DISABLED_CODE,
    PlatformManagedCredentialsDisabledError,
    is_platform_managed_credentials_enabled,
)
from app.domain.providers.credentials import ProviderKey
from app.settings import Settings


def test_multifernet_rotation_decrypts_old_and_encrypts_with_new() -> None:
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()
    old_cipher = FernetCredentialCipher(old_key)
    old_token = old_cipher.encrypt("sk-legacy-sample-123456")

    rotated = FernetCredentialCipher(new_key, previous_key=old_key)
    assert rotated.decrypt(old_token) == "sk-legacy-sample-123456"

    new_token = rotated.encrypt("sk-new-sample-654321")
    # New ciphertext MUST be encrypted with new_key (cannot be decrypted by old_key alone).
    from app.domain.providers.errors import ProviderCredentialInvalid

    with pytest.raises(ProviderCredentialInvalid):
        old_cipher.decrypt(new_token)
    assert FernetCredentialCipher(new_key).decrypt(new_token) == "sk-new-sample-654321"


async def test_platform_managed_switch_redis_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = Settings(
        _env_file=None,  # type: ignore[call-arg]
        platform_managed_credentials_enabled=True,
    )

    def _boom(*args: object, **kwargs: object) -> str | None:
        raise redis_client.ConnectionError("redis down")

    monkeypatch.setattr(
        "app.application.platform_credentials._read_redis_override_sync",
        _boom,
    )
    enabled, source = await is_platform_managed_credentials_enabled(cfg=cfg)
    assert enabled is False
    assert source == "redis_unavailable_fail_closed"

    # Explicit Redis falsy override disables managed credentials immediately
    monkeypatch.setattr(
        "app.application.platform_credentials._read_redis_override_sync",
        lambda *_a, **_kw: "false",
    )
    enabled2, source2 = await is_platform_managed_credentials_enabled(cfg=cfg)
    assert enabled2 is False
    assert source2 == "redis_override"

    # Explicit Redis truthy override allows when env baseline is True
    monkeypatch.setattr(
        "app.application.platform_credentials._read_redis_override_sync",
        lambda *_a, **_kw: "true",
    )
    enabled3, source3 = await is_platform_managed_credentials_enabled(cfg=cfg)
    assert enabled3 is True
    assert source3 == "redis_override"

    # Env baseline False blocks regardless of Redis
    cfg_off = Settings(
        _env_file=None,  # type: ignore[call-arg]
        platform_managed_credentials_enabled=False,
    )
    enabled4, source4 = await is_platform_managed_credentials_enabled(cfg=cfg_off)
    assert enabled4 is False
    assert source4 == "env"

    err = PlatformManagedCredentialsDisabledError("disabled")
    assert err.code == PLATFORM_CREDENTIALS_DISABLED_CODE
    assert ProviderKey.TOKENHUB.value == "tokenhub"
