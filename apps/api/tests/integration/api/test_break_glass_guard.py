from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.session import get_db_session
from app.main import create_app
from app.settings import settings
from tests.helpers.local_oidc import LocalTestOidcIssuer
from tests.integration.api.conftest import (
    TEST_IDENTITY_HASH_KEY,
    TEST_RESOURCE_TICKET_SECRET,
)
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


async def _make_prod_like_client(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    *,
    break_glass_enabled: bool,
) -> AsyncClient:
    issuer = LocalTestOidcIssuer()
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+asyncpg://app:strong-prod-secret@db:5432/rem",
    )
    monkeypatch.setattr(
        settings,
        "credential_encryption_key",
        SecretStr("MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="),
    )
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(
        settings,
        "resource_ticket_secret",
        SecretStr(TEST_RESOURCE_TICKET_SECRET),
    )
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "break_glass_access_enabled", break_glass_enabled)
    monkeypatch.setattr(settings, "access_token", SecretStr("m1-legacy-token"))
    monkeypatch.setattr(settings, "access_token_tenant_id", str(SYNTHETIC_TEST_TENANT_ID))
    monkeypatch.setattr(settings, "settings_write_token", SecretStr("m1-write-token"))
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr("m35-test-metrics-token"))
    monkeypatch.setattr(settings, "redis_url", "redis://:strong-prod-redis@redis:6379/0")

    app = create_app()
    app.state.jwks_client = issuer.build_jwks_client()
    factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with factory() as request_session:
            yield request_session

    app.dependency_overrides[get_db_session] = override_session
    return AsyncClient(transport=ASGITransport(app=app), base_url="https://prod.example")


async def test_production_default_rejects_m1_access_token(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with await _make_prod_like_client(
        db_session, monkeypatch, break_glass_enabled=False
    ) as client:
        res = await client.get(
            "/api/v1/products",
            headers={"X-Access-Token": "m1-legacy-token"},
        )
        assert res.status_code == 401
        assert res.json()["code"] == "desktop-bearer-required"


async def test_explicit_break_glass_allows_access_and_records_immutable_audit(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with await _make_prod_like_client(
        db_session, monkeypatch, break_glass_enabled=True
    ) as client:
        res = await client.get(
            "/api/v1/products",
            headers={"X-Access-Token": "m1-legacy-token"},
        )
        assert res.status_code == 200

        # Settings write still requires X-Settings-Token under break-glass.
        write_no_tok = await client.delete(
            "/api/v1/settings/providers/openai",
            headers={"X-Access-Token": "m1-legacy-token"},
        )
        assert write_no_tok.status_code == 403
        assert write_no_tok.json()["code"] == "SETTINGS_WRITE_FORBIDDEN"

        audit_count = await db_session.scalar(
            text(
                "SELECT COUNT(*) FROM identity_audit_events "
                "WHERE event_type = 'auth.break_glass.used' AND reason = 'break_glass_enabled'"
            )
        )
        assert audit_count is not None and audit_count >= 1
        assert uuid4()
