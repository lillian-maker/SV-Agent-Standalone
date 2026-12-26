from collections.abc import Iterator

import pytest
from cryptography.fernet import Fernet
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.provider_credential_models import ProviderCredentialRecord
from app.adapters.providers.tencent_mps_tts import TencentMpsTtsProvider
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer

_PROVIDER_ENV_NAMES = (
    "REM_TOKENHUB_API_KEY",
    "REM_VOD_API_KEY",
    "REM_DEEPSEEK_API_KEY",
    "REM_OPENAI_API_KEY",
    "REM_ANTHROPIC_API_KEY",
    "REM_POYO_API_KEY",
    "REM_SEEDANCE_API_KEY",
    "REM_SILICONFLOW_API_KEY",
    "REM_ELEVENLABS_API_KEY",
    "REM_PROVIDER_API_KEY",
)


@pytest.fixture(autouse=True)
def provider_settings_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    for name in _PROVIDER_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        settings,
        "credential_encryption_key",
        SecretStr(Fernet.generate_key().decode()),
    )
    monkeypatch.setattr(settings, "settings_write_token", SecretStr("write-token"))
    monkeypatch.setattr(settings, "script_provider_key", "openai")
    yield


async def test_list_returns_the_catalog_with_access_token_and_reports_write_protection(
    client: AsyncClient,
) -> None:
    response = await client.get("/api/v1/settings/providers")

    assert response.status_code == 200
    body = response.json()
    assert body["encryption_configured"] is True
    assert body["write_protected"] is True
    assert {item["provider_key"] for item in body["providers"]} == {
        "tokenhub",
        "vod",
        "deepseek",
        "openai",
        "anthropic",
        "poyo",
        "seedance",
        "siliconflow",
        "tencent_mps",
        "tencent_vod_aigc",
        "elevenlabs",
    }
    assert all(item["configured"] is False for item in body["providers"])


async def test_put_encrypts_the_key_and_only_returns_a_mask(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    response = await client.put(
        "/api/v1/settings/providers/openai",
        json={
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o",
            "api_key": "sk-secret-1234",
            "enabled": True,
        },
        headers={"X-Settings-Token": "write-token"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is True
    assert body["masked_key"] == "****1234"
    assert body["source"] == "database"
    assert "sk-secret-1234" not in response.text

    record = await db_session.scalar(
        select(ProviderCredentialRecord).where(ProviderCredentialRecord.provider_key == "openai")
    )
    assert record is not None
    assert "sk-secret-1234" not in record.encrypted_api_key
    assert record.key_last4 == "1234"
    assert record.revision == 1

    listed = await client.get("/api/v1/settings/providers")
    openai = next(item for item in listed.json()["providers"] if item["provider_key"] == "openai")
    assert openai["source"] == "database"
    assert openai["masked_key"] == "****1234"


async def test_update_without_a_key_preserves_the_stored_secret(
    client: AsyncClient,
) -> None:
    first = await client.put(
        "/api/v1/settings/providers/deepseek",
        json={
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-v4-pro",
            "api_key": "sk-deepseek-9876",
            "enabled": True,
        },
        headers={"X-Settings-Token": "write-token"},
    )
    assert first.status_code == 200

    second = await client.put(
        "/api/v1/settings/providers/deepseek",
        json={
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-v4-flash",
            "enabled": True,
        },
        headers={"X-Settings-Token": "write-token"},
    )

    assert second.status_code == 200
    assert second.json()["masked_key"] == "****9876"
    assert second.json()["revision"] == 2


async def test_optional_write_token_protects_mutations_but_not_reads(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    oidc_issuer: LocalTestOidcIssuer,
) -> None:
    from tests.integration.api.conftest import TEST_BILLING_ACCOUNT_ID, TEST_SUB

    monkeypatch.setattr(settings, "settings_write_token", SecretStr("write-token"))

    listed = await client.get("/api/v1/settings/providers")
    assert listed.status_code == 200
    assert listed.json()["write_protected"] is True

    # OIDC Bearer without desktop.governance.write scope is denied 403.
    read_only_jwt = oidc_issuer.sign(sub=TEST_SUB, scope="desktop.commerce.read")
    denied_scope = await client.put(
        "/api/v1/settings/providers/openai",
        headers={
            "Authorization": f"Bearer {read_only_jwt}",
            "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
        },
        json={
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o",
            "api_key": "sk-secret-1234",
            "enabled": True,
        },
    )
    assert denied_scope.status_code == 403
    assert denied_scope.json()["code"] == "desktop-token-scope-denied"

    # OIDC Bearer with desktop.governance.write + owner role succeeds.
    allowed_bearer = await client.put(
        "/api/v1/settings/providers/openai",
        json={
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o",
            "api_key": "sk-secret-1234",
            "enabled": True,
        },
    )
    assert allowed_bearer.status_code == 200

    # Break-glass X-Access-Token still requires X-Settings-Token (fail-closed 403).
    monkeypatch.setattr(settings, "break_glass_access_enabled", True)
    saved_auth_header = client.headers.pop("Authorization", None)
    try:
        denied_bg = await client.put(
            "/api/v1/settings/providers/openai",
            headers={"X-Access-Token": "test-access-token"},
            json={
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o",
                "api_key": "sk-secret-1234",
                "enabled": True,
            },
        )
        assert denied_bg.status_code == 403
        assert denied_bg.json()["code"] == "SETTINGS_WRITE_FORBIDDEN"

        allowed_bg = await client.put(
            "/api/v1/settings/providers/openai",
            headers={
                "X-Access-Token": "test-access-token",
                "X-Settings-Token": "write-token",
            },
            json={
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o",
                "api_key": "sk-secret-1234",
                "enabled": True,
            },
        )
        assert allowed_bg.status_code == 200
    finally:
        if saved_auth_header is not None:
            client.headers["Authorization"] = saved_auth_header


async def test_environment_key_is_reported_as_a_fallback(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REM_DEEPSEEK_API_KEY", "sk-env-deepseek-0001")

    listed = await client.get("/api/v1/settings/providers")
    deepseek = next(
        item for item in listed.json()["providers"] if item["provider_key"] == "deepseek"
    )

    assert deepseek["configured"] is True
    assert deepseek["source"] == "environment"
    assert deepseek["masked_key"] == "****0001"


async def test_delete_removes_a_database_credential(client: AsyncClient) -> None:
    await client.put(
        "/api/v1/settings/providers/seedance",
        json={
            "base_url": "https://ark.cn-beijing.volces.com/api/v3",
            "model": "seedance-2.0",
            "api_key": "sk-seedance-4321",
            "enabled": True,
        },
        headers={"X-Settings-Token": "write-token"},
    )

    deleted = await client.delete(
        "/api/v1/settings/providers/seedance",
        headers={"X-Settings-Token": "write-token"},
    )

    assert deleted.status_code == 200
    assert deleted.json() == {"provider_key": "seedance", "deleted": True}
    listed = await client.get("/api/v1/settings/providers")
    seedance = next(
        item for item in listed.json()["providers"] if item["provider_key"] == "seedance"
    )
    assert seedance["configured"] is False


async def test_lists_tencent_mps_voices_with_the_verified_default(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await client.put(
        "/api/v1/settings/providers/tencent_mps",
        json={
            "base_url": "https://mps.tencentcloudapi.com",
            "model": "tts-l1-v3",
            "api_key": "AKIDtest:test-secret",
            "enabled": True,
        },
        headers={"X-Settings-Token": "write-token"},
    )

    async def fake_describe(
        self: TencentMpsTtsProvider,
        *,
        voice_type: str = "system",
        page_size: int = 10,
    ) -> list[dict[str, object]]:
        return [
            {
                "VoiceId": "s1_test_voice",
                "Name": "Test voice",
                "Category": "system",
                "Gender": "female",
                "Languages": ["zh"],
            }
        ]

    monkeypatch.setattr(
        TencentMpsTtsProvider,
        "describe_voices",
        fake_describe,
    )

    response = await client.get("/api/v1/settings/providers/tencent_mps/voices")

    assert response.status_code == 200
    body = response.json()
    assert body["verified_voice_id"] == "5mZxJZhSmJTjL7GoYfYI"
    assert body["voices"][0]["compatible"] is True
    assert any(voice["voice_id"] == "s1_test_voice" for voice in body["voices"])


@pytest.mark.parametrize(
    "base_url",
    [
        "http://127.0.0.1:8080/v1",
        "http://127.0.0.1/v1",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.1/v1",
        "http://[::1]/v1",
    ],
)
async def test_put_rejects_private_base_urls_by_default(
    client: AsyncClient,
    base_url: str,
) -> None:
    response = await client.put(
        "/api/v1/settings/providers/openai",
        json={
            "base_url": base_url,
            "model": "gpt-4o",
            "api_key": "sk-secret-1234",
            "enabled": True,
        },
        headers={"X-Settings-Token": "write-token"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "PROVIDER_CREDENTIAL_INVALID"


@pytest.mark.parametrize(
    ("env_name", "expected_status"),
    [
        ("development", 200),
        ("test", 200),
        ("staging", 200),
        ("production", 422),
    ],
)
async def test_private_base_url_toggle_across_all_environments(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    expected_status: int,
) -> None:
    monkeypatch.setattr(settings, "allow_private_provider_base_urls", True)
    monkeypatch.setattr(settings, "environment", env_name)

    response = await client.put(
        "/api/v1/settings/providers/openai",
        json={
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "gpt-4o",
            "api_key": "sk-env-1234",
            "enabled": True,
        },
        headers={"X-Settings-Token": "write-token"},
    )
    assert response.status_code == expected_status
    if expected_status == 422:
        assert response.json()["code"] == "PROVIDER_CREDENTIAL_INVALID"


async def test_missing_encryption_key_rejects_new_and_metadata_only_updates(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Seed a DB credential while encryption key is present
    seeded = await client.put(
        "/api/v1/settings/providers/openai",
        json={
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o",
            "api_key": "sk-seed-1234",
            "enabled": True,
        },
    )
    assert seeded.status_code == 200

    # Clear encryption key -> both new key AND metadata-only update must fail 503
    monkeypatch.setattr(settings, "credential_encryption_key", None)
    listed = await client.get("/api/v1/settings/providers")
    assert listed.status_code == 200
    assert listed.json()["encryption_configured"] is False

    res_new = await client.put(
        "/api/v1/settings/providers/deepseek",
        json={
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-v4-pro",
            "api_key": "sk-new-5678",
            "enabled": True,
        },
    )
    assert res_new.status_code == 503
    assert res_new.json()["code"] == "CREDENTIAL_ENCRYPTION_UNAVAILABLE"

    res_meta = await client.put(
        "/api/v1/settings/providers/openai",
        json={
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4.1",
            "enabled": False,
        },
    )
    assert res_meta.status_code == 503
    assert res_meta.json()["code"] == "CREDENTIAL_ENCRYPTION_UNAVAILABLE"


async def test_probe_cooldown_and_same_last4_env_rotation_invalidates_verification(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.api.routes.provider_settings import get_probe_store
    from app.application.provider_probe_store import InMemoryProviderProbeStore
    from app.application.provider_probes import ProbeOutcome
    from app.main import app

    store = InMemoryProviderProbeStore()
    app.dependency_overrides[get_probe_store] = lambda: store
    probe_calls = 0

    async def fake_probe(provider_key, **_kwargs) -> ProbeOutcome:
        from datetime import UTC, datetime

        nonlocal probe_calls
        probe_calls += 1
        return ProbeOutcome(
            provider_key=provider_key.value,
            ok=True,
            category="ok",
            detail="凭据有效，已连通并读取可用模型目录（不代表生成余额或配额充足）。",
            checked_at=datetime.now(UTC),
            proof_scope="免费 GET /models",
        )

    monkeypatch.setattr("app.application.provider_credentials.probe_provider", fake_probe)
    monkeypatch.setenv("REM_TOKENHUB_API_KEY", "sk-first-secret-9999")
    try:
        first_test = await client.post("/api/v1/settings/providers/tokenhub/test")
        assert first_test.status_code == 200
        assert first_test.json()["ok"] is True
        assert probe_calls == 1

        # Second call within 10s cooldown -> 429 PROVIDER_RATE_LIMITED, zero outbound probe
        second_test = await client.post("/api/v1/settings/providers/tokenhub/test")
        assert second_test.status_code == 429
        assert second_test.json()["code"] == "PROVIDER_RATE_LIMITED"
        assert int(second_test.headers["retry-after"]) >= 1
        assert probe_calls == 1

        listed_ok = await client.get("/api/v1/settings/providers")
        tokenhub_ok = next(
            p for p in listed_ok.json()["providers"] if p["provider_key"] == "tokenhub"
        )
        assert tokenhub_ok["verification_status"] == "verified"
        assert listed_ok.json()["setup_wizard"]["fast_mode_ready"] is True

        # Constraint (1): rotate env key with IDENTICAL last-4 digits -> must revert to unverified
        monkeypatch.setenv("REM_TOKENHUB_API_KEY", "sk-rotated-different-9999")
        listed_rotated = await client.get("/api/v1/settings/providers")
        tokenhub_rotated = next(
            p for p in listed_rotated.json()["providers"] if p["provider_key"] == "tokenhub"
        )
        assert tokenhub_rotated["masked_key"] == "****9999"
        assert tokenhub_rotated["verification_status"] == "configured_unverified"
        assert listed_rotated.json()["setup_wizard"]["fast_mode_ready"] is False
    finally:
        app.dependency_overrides.pop(get_probe_store, None)


async def test_unified_write_access_modes_and_kill_switch_visibility(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    oidc_issuer: LocalTestOidcIssuer,
) -> None:
    from uuid import uuid4

    from sqlalchemy import text

    from tests.integration.api.conftest import TEST_BILLING_ACCOUNT_ID
    from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID as TEST_TENANT_ID

    # 1. OIDC owner sees oidc_governance + can_write_settings=True
    monkeypatch.setattr(settings, "paid_calls_enabled", False)
    owner_list = await client.get("/api/v1/settings/providers")
    assert owner_list.status_code == 200
    owner_body = owner_list.json()
    assert owner_body["write_access_mode"] == "oidc_governance"
    assert owner_body["can_write_settings"] is True
    assert owner_body["paid_calls_enabled"] is False
    assert owner_body["paid_calls_source"] == "env"
    assert owner_body["live_charge_enabled"] is False

    # 2. OIDC read-only member sees forbidden + can_write_settings=False AND direct PUT is 403
    readonly_sub = f"ro-{uuid4()}"
    ro_jwt = oidc_issuer.sign(
        sub=readonly_sub,
        email=f"{readonly_sub}@example.test",
        scope="desktop.commerce.read desktop.governance.write",
    )
    ro_headers = {
        "Authorization": f"Bearer {ro_jwt}",
        "X-Billing-Account": str(TEST_BILLING_ACCOUNT_ID),
    }
    # Provision user via /auth/me then add viewer membership in TEST_TENANT_ID
    me = await client.get("/api/v1/auth/me", headers=ro_headers)
    assert me.status_code == 200
    ro_user_id = me.json()["user_id"]
    await db_session.execute(
        text(
            "INSERT INTO tenant_memberships (id, tenant_id, user_id, role, status) "
            "VALUES (:id, :tid, :uid, 'member', 'active')"
        ),
        {"id": uuid4(), "tid": TEST_TENANT_ID, "uid": ro_user_id},
    )
    await db_session.flush()

    ro_list = await client.get("/api/v1/settings/providers", headers=ro_headers)
    assert ro_list.status_code == 200
    assert ro_list.json()["write_access_mode"] == "forbidden"
    assert ro_list.json()["can_write_settings"] is False

    ro_put = await client.put(
        "/api/v1/settings/providers/openai",
        headers=ro_headers,
        json={
            "base_url": "https://api.openai.com/v1",
            "model": "gpt-4o",
            "api_key": "sk-ro-denied",
            "enabled": True,
        },
    )
    assert ro_put.status_code == 403
    assert ro_put.json()["code"] == "ROLE_FORBIDDEN"

    # 3. Break-glass sees settings_token_required AND PUT without X-Settings-Token is 403
    monkeypatch.setattr(settings, "break_glass_access_enabled", True)
    bg_headers = {"X-Access-Token": "test-access-token"}
    saved_auth = client.headers.pop("Authorization", None)
    try:
        bg_list = await client.get("/api/v1/settings/providers", headers=bg_headers)
        assert bg_list.status_code == 200
        assert bg_list.json()["write_access_mode"] == "settings_token_required"
        assert bg_list.json()["can_write_settings"] is True

        bg_put = await client.put(
            "/api/v1/settings/providers/openai",
            headers=bg_headers,
            json={
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o",
                "api_key": "sk-bg-denied",
                "enabled": True,
            },
        )
        assert bg_put.status_code == 403
        assert bg_put.json()["code"] == "SETTINGS_WRITE_FORBIDDEN"
    finally:
        if saved_auth is not None:
            client.headers["Authorization"] = saved_auth


async def test_cross_tenant_settings_isolation(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    oidc_issuer: LocalTestOidcIssuer,
) -> None:
    from uuid import uuid4

    from app.api.routes.provider_settings import get_probe_store
    from app.application.provider_probe_store import InMemoryProviderProbeStore
    from app.main import app

    store = InMemoryProviderProbeStore()
    app.dependency_overrides[get_probe_store] = lambda: store
    try:
        # Tenant A saves OpenAI key
        put_a = await client.put(
            "/api/v1/settings/providers/openai",
            json={
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o",
                "api_key": "sk-tenant-a-1111",
                "enabled": True,
            },
        )
        assert put_a.status_code == 200

        # Tenant B is a separate fresh personal tenant
        sub_b = f"tenant-b-{uuid4()}"
        jwt_b = oidc_issuer.sign(sub=sub_b, email=f"{sub_b}@example.test")
        accounts_b = await client.get(
            "/api/v1/auth/accounts",
            headers={"Authorization": f"Bearer {jwt_b}"},
        )
        assert accounts_b.status_code == 200
        billing_b = accounts_b.json()["accounts"][0]["id"]
        list_b = await client.get(
            "/api/v1/settings/providers",
            headers={
                "Authorization": f"Bearer {jwt_b}",
                "X-Billing-Account": billing_b,
            },
        )
        assert list_b.status_code == 200
        openai_b = next(p for p in list_b.json()["providers"] if p["provider_key"] == "openai")
        assert openai_b["configured"] is False
        assert openai_b["masked_key"] is None
    finally:
        app.dependency_overrides.pop(get_probe_store, None)
