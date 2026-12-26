"""Unit tests for HMAC provider probe fingerprint & Redis store (M3-3 / Constraint 1)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from uuid import uuid4

from cryptography.fernet import Fernet
from pydantic import SecretStr

from app.application.provider_probe_store import (
    ProbeVerificationRecord,
    RedisProviderProbeStore,
    compute_credential_fingerprint,
    fingerprints_match,
    resolve_probe_fingerprint_key,
)
from app.domain.providers.credentials import ProviderKey
from app.settings import Settings


def test_fingerprint_uses_full_api_key_not_last4() -> None:
    key = resolve_probe_fingerprint_key(
        Settings(credential_encryption_key=SecretStr(Fernet.generate_key().decode()))
    )
    fp_old = compute_credential_fingerprint(
        provider_key=ProviderKey.TOKENHUB,
        source="environment",
        revision=None,
        base_url="https://tokenhub.tencentmaas.com/v1",
        model="deepseek-v4-flash",
        api_key="sk-old-secret-9999",
        key=key,
    )
    fp_new_same_last4 = compute_credential_fingerprint(
        provider_key=ProviderKey.TOKENHUB,
        source="environment",
        revision=None,
        base_url="https://tokenhub.tencentmaas.com/v1",
        model="deepseek-v4-flash",
        api_key="sk-new-rotated-9999",
        key=key,
    )
    assert fp_old != fp_new_same_last4
    assert not fingerprints_match(fp_old, fp_new_same_last4)
    assert re.fullmatch(r"[0-9a-f]{64}", fp_old)
    assert re.fullmatch(r"[0-9a-f]{64}", fp_new_same_last4)
    assert "sk-old-secret-9999" not in fp_old
    assert "sk-old" not in fp_old


def test_fingerprint_changes_across_server_keys_and_metadata() -> None:
    key_a = resolve_probe_fingerprint_key(
        Settings(credential_encryption_key=SecretStr(Fernet.generate_key().decode()))
    )
    key_b = resolve_probe_fingerprint_key(
        Settings(credential_encryption_key=SecretStr(Fernet.generate_key().decode()))
    )
    fp_a = compute_credential_fingerprint(
        provider_key=ProviderKey.OPENAI,
        source="database",
        revision=1,
        base_url="https://api.openai.com/v1",
        model="gpt-4o",
        api_key="sk-exact-same-key",
        key=key_a,
    )
    fp_b = compute_credential_fingerprint(
        provider_key=ProviderKey.OPENAI,
        source="database",
        revision=1,
        base_url="https://api.openai.com/v1",
        model="gpt-4o",
        api_key="sk-exact-same-key",
        key=key_b,
    )
    fp_rev2 = compute_credential_fingerprint(
        provider_key=ProviderKey.OPENAI,
        source="database",
        revision=2,
        base_url="https://api.openai.com/v1",
        model="gpt-4o",
        api_key="sk-exact-same-key",
        key=key_a,
    )
    assert fp_a != fp_b
    assert fp_a != fp_rev2


async def test_redis_store_persists_only_sanitized_fields_and_degrades_on_error(
    monkeypatch,
) -> None:
    captured: dict[str, str] = {}

    class _FakeRedis:
        def __init__(self, fail: bool = False) -> None:
            self.fail = fail

        def get(self, key: str) -> str | None:
            if self.fail:
                raise OSError("redis down")
            return captured.get(key)

        def set(self, key: str, value: str, *, nx: bool = False, ex: int = 0) -> bool:
            if self.fail:
                raise OSError("redis down")
            if nx and key in captured:
                return False
            captured[key] = value
            return True

        def ttl(self, _key: str) -> int:
            return 7

        def delete(self, key: str) -> None:
            captured.pop(key, None)

        def close(self) -> None:
            pass

    store = RedisProviderProbeStore(redis_url="redis://invalid:6379/0")
    monkeypatch.setattr(store, "_client", lambda: _FakeRedis(fail=False))

    tenant_id = uuid4()
    record = ProbeVerificationRecord(
        fingerprint="a" * 64,
        ok=True,
        category="ok",
        detail="凭据有效。",
        checked_at=datetime.now(UTC),
    )
    await store.set_verification(tenant_id, ProviderKey.TOKENHUB, record)
    assert len(captured) == 1
    raw_json = next(iter(captured.values()))
    parsed = json.loads(raw_json)
    assert set(parsed.keys()) == {"fingerprint", "ok", "category", "detail", "checked_at"}

    # Cooldown SET NX EX
    ok1, retry1 = await store.acquire_cooldown(tenant_id, ProviderKey.TOKENHUB, cooldown_seconds=10)
    ok2, retry2 = await store.acquire_cooldown(tenant_id, ProviderKey.TOKENHUB, cooldown_seconds=10)
    assert (ok1, retry1) == (True, 0)
    assert (ok2, retry2) == (False, 7)

    # Redis outage degrades safely to None (unverified)
    monkeypatch.setattr(store, "_client", lambda: _FakeRedis(fail=True))
    assert await store.get_verification(tenant_id, ProviderKey.TOKENHUB) is None
