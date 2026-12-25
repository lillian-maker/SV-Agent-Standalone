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
