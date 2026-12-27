from __future__ import annotations

import hashlib
import hmac
import json
from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.adapters.mcp.service import McpPrincipal, McpService
from app.api.auth import validate_startup_security
from app.main import create_app
from app.settings import Settings, settings


def _prod_base_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "environment": "production",
        "credential_encryption_key": SecretStr("a" * 32),
        "identity_hash_key": SecretStr("b" * 32),
        "resource_ticket_secret": SecretStr("c" * 32),
        "metrics_scrape_token": SecretStr("d" * 32),
        "sage_desktop_oidc_issuer": "https://auth.example.com/oidc",
        "sage_desktop_oidc_jwks_uri": "https://auth.example.com/.well-known/jwks.json",
        "sage_desktop_oidc_audience": "sv-prod",
        "database_url": "postgresql+asyncpg://prod:strong-pass@pg:5432/sv_prod",
        "redis_url": "redis://:strong-pass@redis:6379/0",
        "store_workflow_live_charge_enabled": False,
        "mcp_api_key_map": None,
        "mcp_fake_store_registry_enabled": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def test_production_blocks_static_mcp_api_key_map_and_fake_store_registry() -> None:
    cfg_static = _prod_base_settings(
        mcp_api_key_map=SecretStr(json.dumps({"k": {"tenant_id": str(uuid4()), "scopes": ["store.mcp"]}}))
    )
    with pytest.raises(RuntimeError, match="REM_MCP_API_KEY_MAP"):
        validate_startup_security(cfg_static)

    cfg_fake = _prod_base_settings(mcp_fake_store_registry_enabled=True)
    with pytest.raises(RuntimeError, match="REM_MCP_FAKE_STORE_REGISTRY_ENABLED"):
        validate_startup_security(cfg_fake)


def test_no_http_route_exposes_fake_store_key_issuance() -> None:
    app = create_app()
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not any("mcp-keys" in p or "store/keys" in p or "/mcp/v1/keys" in p for p in paths), (
        f"Fake Store key registry must NOT expose HTTP routes; found matching path in {paths}"
    )


async def test_stateful_mcp_tools_reject_without_db_session_no_in_memory_fallback() -> None:
    service = McpService(settings)
    principal = McpPrincipal(
        actor_id="actor-a",
        tenant_id=uuid4(),
        scopes=frozenset({"store.mcp"}),
    )
    res, st = await service.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "sage_quote",
                "arguments": {"workflow": "fast-draft", "inputs": {"prompt": "hello"}},
            },
        },
        principal=principal,
        session=None,
    )
    assert st == 503
    assert res["error"]["data"]["sage_code"] == "DATABASE_UNAVAILABLE"


async def test_sage_ad_diagnosis_returns_contract_refusal_not_fake_advice() -> None:
    service = McpService(settings)
    principal = McpPrincipal(
        actor_id="actor-a",
        tenant_id=uuid4(),
        scopes=frozenset({"store.mcp"}),
    )
    res, st = await service.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "sage_ad_diagnosis",
                "arguments": {"objective": "optimize ROAS"},
            },
        },
        principal=principal,
        session=None,
    )
    assert st == 409
    assert "error" in res
    assert res["error"]["data"]["sage_code"] == "WORKFLOW_NOT_PREPARING"
    assert res["error"]["data"]["tool_error"] == "AD_DIAGNOSIS_NOT_SUPPORTED"


async def test_no_derived_credentials_helper_or_secret_leak_in_mcp_key_hashing() -> None:
    from app.adapters.mcp.auth import hash_store_api_key

    secret = "sv_mcp_live_secret_token_998877"
    key = b"test-identity-hash-key-32-bytes!"
    digest = hash_store_api_key(key, secret)
    expected = hmac.new(key, secret.encode("utf-8"), hashlib.sha256).hexdigest()
    assert digest == expected
    assert secret not in digest
