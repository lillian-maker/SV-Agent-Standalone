from __future__ import annotations

import hashlib
import hmac
import json
import subprocess
import time
from collections.abc import AsyncIterator
from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import JobRecord
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import (
    _do_orm_execute_guard,
    get_active_tenant_id,
    tenant_scope,
)
from app.domain.tenancy.errors import TenantContextRequiredError
from app.main import create_app
from app.settings import settings

REPO_ROOT = Path(__file__).resolve().parents[4]
LEGACY_FALLBACK_UUID = "00000000-0000-4000-8000-000000000001"
ALLOWED_LEGACY_UUID_PATHS = {
    "tools/ops/backfill_legacy_tenant.py",
    "migrations/versions/0023_tenant_backfill_legacy.py",
}
_AUTH_TOKEN = "no-default-access-token"
_WRITE_TOKEN = "no-default-write-token"
_HASH_KEY = "no-default-identity-hash-key-32bytes!"
_FERNET_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
_TENANT_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
_TENANT_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def _cookie_name(path: str) -> str:
    return f"sv_rt_{hashlib.sha256(path.encode('utf-8')).hexdigest()[:8]}"


def _forge_v3_ticket(path: str, *, secret: str, tenant_id: UUID, exp: int) -> str:
    key = hmac.new(
        secret.encode("utf-8"),
        b"sv-agent:resource-ticket:v3",
        hashlib.sha256,
    ).digest()
    path_digest = hashlib.sha256(path.encode("utf-8")).hexdigest()
    payload = f"v3.{exp}.{exp - 120}.nonce1.{tenant_id}.-.-.{path_digest}"
    sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _forge_v2_ticket(path: str, *, access_token: str, tenant_id: UUID, exp: int) -> str:
    key = hmac.new(
        access_token.encode("utf-8"),
        b"sv-agent:resource-ticket:v2",
        hashlib.sha256,
    ).digest()
    path_digest = hashlib.sha256(path.encode("utf-8")).hexdigest()
    payload = f"v2.{exp}.nonce1.{tenant_id}.{path_digest}"
    sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _forge_v1_ticket(path: str, *, access_token: str, exp: int) -> str:
    key = hmac.new(
        access_token.encode("utf-8"),
        b"sv-agent:resource-ticket:v1",
        hashlib.sha256,
    ).digest()
    path_digest = hashlib.sha256(path.encode("utf-8")).hexdigest()
    payload = f"v1.{exp}.nonce1.{path_digest}"
    sig = hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def test_default_active_tenant_is_none() -> None:
    assert get_active_tenant_id() is None


def test_repository_without_tenant_context_raises() -> None:
    mock_session = MagicMock(spec=AsyncSession)
    mock_session.info = {}
    with tenant_scope(None), pytest.raises(TenantContextRequiredError):
        ProductRepository(mock_session)


def test_orm_execute_guard_blocks_unscoped_select() -> None:
    mock_session = MagicMock()
    mock_session.info = {}
    state = MagicMock()
    state.execution_options = {}
    state.is_select = True
    state.is_update = False
    state.is_delete = False
    state.statement = select(JobRecord)
    state.session = mock_session
    with tenant_scope(None), pytest.raises(TenantContextRequiredError):
        _do_orm_execute_guard(state)


@pytest.mark.parametrize(
    "bad_tenant_id,bad_map",
    [
        (None, None),
        ("   ", None),
        ("not-a-uuid", None),
        (None, SecretStr("not-json")),
        (None, SecretStr('["not-an-object"]')),
        (None, SecretStr('{"tok": "not-a-uuid"}')),
        (None, SecretStr('{"": "11111111-1111-4111-8111-111111111111"}')),
    ],
)
def test_production_startup_rejects_missing_or_invalid_tenant_mapping(
    monkeypatch: pytest.MonkeyPatch,
    bad_tenant_id: str | None,
    bad_map: SecretStr | None,
) -> None:
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "break_glass_access_enabled", True)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr(_AUTH_TOKEN))
    monkeypatch.setattr(
        settings,
        "database_url",
        "postgresql+asyncpg://app:strong-prod-secret@db:5432/rem",
    )
    monkeypatch.setattr(settings, "access_token", SecretStr(_AUTH_TOKEN))
    monkeypatch.setattr(settings, "settings_write_token", SecretStr(_WRITE_TOKEN))
    monkeypatch.setattr(settings, "credential_encryption_key", SecretStr(_FERNET_KEY))
    monkeypatch.setattr(settings, "access_token_tenant_id", bad_tenant_id)
    monkeypatch.setattr(settings, "access_token_tenant_map", bad_map)

    with pytest.raises(RuntimeError):
        create_app()


async def test_request_with_valid_token_but_no_tenant_mapping_returns_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", True)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(_HASH_KEY))
    monkeypatch.setattr(settings, "access_token", SecretStr(_AUTH_TOKEN))
    monkeypatch.setattr(settings, "access_token_previous", None)
    monkeypatch.setattr(settings, "access_token_tenant_id", None)
    monkeypatch.setattr(settings, "access_token_tenant_map", None)
    app = create_app()

    fake_session = MagicMock(spec=AsyncSession)
    fake_session.info = {}
    fake_session.in_transaction.return_value = False

    async def _fake_db_session() -> AsyncIterator[AsyncSession]:
        yield fake_session

    app.dependency_overrides[get_db_session] = _fake_db_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/products",
            headers={"X-Access-Token": _AUTH_TOKEN},
        )
    assert resp.status_code == 400
    assert resp.json()["code"] == "ACCOUNT_CONTEXT_REQUIRED"


async def test_v1_and_v2_tickets_rejected_and_v3_ticket_binds_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", True)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr(_AUTH_TOKEN))
    monkeypatch.setattr(settings, "resource_ticket_secret_previous", None)
    monkeypatch.setattr(settings, "access_token", SecretStr(_AUTH_TOKEN))
    monkeypatch.setattr(
        settings,
        "access_token_tenant_map",
        SecretStr(json.dumps({"token-a": str(_TENANT_A), "token-b": str(_TENANT_B)})),
    )
    app = create_app()
    path = f"/api/v1/video-projects/{uuid4()}/artifact"
    exp = int(time.time()) + 120

    v1 = _forge_v1_ticket(path, access_token="token-a", exp=exp)
    v2 = _forge_v2_ticket(path, access_token="token-a", tenant_id=_TENANT_A, exp=exp)
    v3_tampered_tenant = _forge_v3_ticket(
        path, secret=_AUTH_TOKEN, tenant_id=_TENANT_A, exp=exp
    ).replace(str(_TENANT_A), str(_TENANT_B))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_v1 = await client.get(path, headers={"Cookie": f"{_cookie_name(path)}={v1}"})
        assert r_v1.status_code == 401
        assert r_v1.json()["code"] == "RESOURCE_TICKET_INVALID"

        r_v2 = await client.get(path, headers={"Cookie": f"{_cookie_name(path)}={v2}"})
        assert r_v2.status_code == 401
        assert r_v2.json()["code"] == "RESOURCE_TICKET_INVALID"

        r_tampered = await client.get(
            path, headers={"Cookie": f"{_cookie_name(path)}={v3_tampered_tenant}"}
        )
        assert r_tampered.status_code == 401
        assert r_tampered.json()["code"] == "RESOURCE_TICKET_INVALID"


def test_repo_wide_legacy_fallback_uuid_restricted_to_backfill_and_migration() -> None:
    result = subprocess.run(
        ["git", "grep", "--untracked", "-n", LEGACY_FALLBACK_UUID],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    hits: list[str] = []
    if result.returncode == 0:
        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            rel_path = line.split(":", 1)[0]
            assert not rel_path.startswith("apps/api/app/"), (
                f"Legacy fallback UUID leaked into runtime code: {line}"
            )
            if rel_path in ALLOWED_LEGACY_UUID_PATHS or rel_path.startswith(
                ("docs/", "apps/api/tests/")
            ):
                continue
            hits.append(line)
    assert hits == [], f"Unexpected occurrences of legacy fallback UUID: {hits}"
