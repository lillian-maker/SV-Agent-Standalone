"""F-ACC-006 TDD tests: /health/ready without tenant context and probe error distinction."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.api import health
from app.main import create_app


def _app_with_session(session: AsyncSession) -> object:
    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db_session] = override_session
    return app


async def test_readiness_200_with_openai_compatible_env_key_and_no_tenant_context(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health.settings, "health_ready_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(health.settings, "health_ready_require_redis", False)
    monkeypatch.setattr(health.settings, "script_provider", "openai_compatible")
    monkeypatch.setenv("REM_TOKENHUB_API_KEY", "sk-synthetic-ready-test-key")
    monkeypatch.delenv("REM_VOD_API_KEY", raising=False)

    with tenant_scope(None):
        app = _app_with_session(db_session)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:  # type: ignore[arg-type]
            resp = await client.get("/health/ready")

    assert resp.status_code == 200, f"got {resp.status_code}: {resp.text}"
    body = resp.json()
    assert body["status"] == "ok"
    assert body["checks"]["script_provider_route"] == "ok"


async def test_readiness_503_provider_misconfigured_when_no_key_configured(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health.settings, "health_ready_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(health.settings, "health_ready_require_redis", False)
    monkeypatch.setattr(health.settings, "script_provider", "openai_compatible")
    monkeypatch.setattr(health.settings, "platform_managed_credentials_enabled", False)
    for env_name in (
        "REM_OPENAI_API_KEY",
        "REM_TOKENHUB_API_KEY",
        "REM_DEEPSEEK_API_KEY",
        "REM_DASHSCOPE_API_KEY",
        "REM_SILICONFLOW_API_KEY",
        "REM_ARK_API_KEY",
        "REM_ZHIPU_API_KEY",
        "REM_OPENROUTER_API_KEY",
        "REM_MOONSHOT_API_KEY",
        "REM_MINIMAX_API_KEY",
        "REM_GEMINI_API_KEY",
        "REM_ANTHROPIC_API_KEY",
        "REM_VOD_API_KEY",
        "OPENAI_API_KEY",
    ):
        monkeypatch.delenv(env_name, raising=False)

    with tenant_scope(None):
        app = _app_with_session(db_session)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:  # type: ignore[arg-type]
            resp = await client.get("/health/ready")

    assert resp.status_code == 503
    body = resp.json()
    assert body["code"] == "PROVIDER_MISCONFIGURED"
    assert "API key" in body["detail"]


async def test_readiness_distinguishes_probe_internal_error_from_missing_config(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health.settings, "health_ready_cache_ttl_seconds", 0.0)
    monkeypatch.setattr(health.settings, "health_ready_require_redis", False)
    monkeypatch.setattr(health.settings, "script_provider", "openai_compatible")

    class ExplodingCredentials:
        async def resolve_route(self, _route: object) -> list[object]:
            raise RuntimeError("boom unexpected probe crash")

    monkeypatch.setattr(
        health, "build_provider_credential_service", lambda _session: ExplodingCredentials()
    )

    with tenant_scope(None):
        app = _app_with_session(db_session)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:  # type: ignore[arg-type]
            resp = await client.get("/health/ready")

    assert resp.status_code == 503
    body = resp.json()
    assert body["code"] == "DEPENDENCY_UNAVAILABLE", f"got {body}"
    assert "script_provider_route" in body["detail"]
    assert "No script provider route has a configured API key." not in body["detail"]
