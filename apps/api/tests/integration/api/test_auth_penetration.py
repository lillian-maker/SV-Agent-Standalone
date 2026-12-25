import hashlib
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.session import get_db_session
from app.main import create_app
from app.settings import settings
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

_ACCESS_TOKEN = "test-access-token"
_WRITE_TOKEN = "test-settings-write-token"


def _cookie_name(path: str) -> str:
    return f"sv_rt_{hashlib.sha256(path.encode('utf-8')).hexdigest()[:8]}"


async def test_unauthenticated_base_url_override_and_test_trigger_no_outbound_requests(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outbound_calls: list[str] = []
    real_async_client = httpx.AsyncClient

    class SpyAsyncClient(real_async_client):
        async def request(self, method: str, url: httpx.URL | str, *args: object, **kwargs: object) -> httpx.Response:  # type: ignore[override]
            outbound_calls.append(f"{method} {url}")
            raise AssertionError(f"Unexpected outbound request: {method} {url}")

    monkeypatch.setattr(httpx, "AsyncClient", SpyAsyncClient)
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(
        settings,
        "identity_hash_key",
        SecretStr("test-identity-hash-key-for-penetration-suite"),
    )
    monkeypatch.setattr(settings, "access_token", SecretStr(_ACCESS_TOKEN))
    monkeypatch.setattr(settings, "access_token_tenant_id", str(SYNTHETIC_TEST_TENANT_ID))
    monkeypatch.setattr(settings, "settings_write_token", SecretStr(_WRITE_TOKEN))

    app = create_app()
    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session

    async with real_async_client(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as unauth_client:
        put_resp = await unauth_client.put(
            "/api/v1/settings/providers/openai",
            json={
                "base_url": "https://attacker.example/v1",
                "model": "gpt-4o",
                "api_key": "sk-attacker",
                "enabled": True,
            },
        )
        assert put_resp.status_code == 401
        test_resp = await unauth_client.post("/api/v1/settings/providers/openai/test")
        assert test_resp.status_code == 401

        # When break-glass is disabled (default), X-Access-Token is rejected with 401.
        put_bg_off = await unauth_client.put(
            "/api/v1/settings/providers/openai",
            headers={"X-Access-Token": _ACCESS_TOKEN},
            json={
                "base_url": "https://attacker.example/v1",
                "model": "gpt-4o",
                "api_key": "sk-attacker",
                "enabled": True,
            },
        )
        assert put_bg_off.status_code == 401

        # Even with break-glass enabled and valid access token, missing X-Settings-Token blocks both.
        monkeypatch.setattr(settings, "break_glass_access_enabled", True)
        put_no_write = await unauth_client.put(
            "/api/v1/settings/providers/openai",
            headers={"X-Access-Token": _ACCESS_TOKEN},
            json={
                "base_url": "https://attacker.example/v1",
                "model": "gpt-4o",
                "api_key": "sk-attacker",
                "enabled": True,
            },
        )
        assert put_no_write.status_code == 403
        test_no_write = await unauth_client.post(
            "/api/v1/settings/providers/openai/test",
            headers={"X-Access-Token": _ACCESS_TOKEN},
        )
        assert test_no_write.status_code == 403

    assert outbound_calls == []


async def test_resource_ticket_allows_real_motion_reference_download_and_blocks_cross_resource(
    client: AsyncClient,
    db_session: AsyncSession,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))
    motion_dir = tmp_path / "tenants" / str(SYNTHETIC_TEST_TENANT_ID) / "motion-references"
    motion_dir.mkdir(parents=True)
    file_a = motion_dir / "alpha.mp4"
    file_b = motion_dir / "beta.mp4"
    file_a.write_bytes(b"fake-video-a")
    file_b.write_bytes(b"fake-video-b")

    path_a = "/api/v1/video-projects/motion-references/alpha.mp4"
    path_b = "/api/v1/video-projects/motion-references/beta.mp4"

    mint = await client.post(
        "/api/v1/auth/resource-tickets",
        json={"resource_path": path_a},
    )
    assert mint.status_code == 200
    cookie_val = mint.cookies.get(_cookie_name(path_a))
    assert cookie_val is not None

    # Open a headerless client simulating browser <video>/<a> load.
    app = client._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as browser_client:
        ok_resp = await browser_client.get(
            path_a,
            headers={"Cookie": f"{_cookie_name(path_a)}={cookie_val}"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.content == b"fake-video-a"

        cross_resp = await browser_client.get(
            path_b,
            headers={"Cookie": f"{_cookie_name(path_a)}={cookie_val}"},
        )
        assert cross_resp.status_code == 403
        assert cross_resp.json()["code"] == "RESOURCE_TICKET_SCOPE_MISMATCH"
