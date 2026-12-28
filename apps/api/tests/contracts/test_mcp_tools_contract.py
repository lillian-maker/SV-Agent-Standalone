from __future__ import annotations

import json
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.adapters.db.session import get_db_session
from app.adapters.mcp import (
    export_mcp_registry_document,
    list_public_mcp_tools,
)
from app.domain.tenancy import AccountContext
from app.main import create_app
from app.settings import settings
from tests.contracts.loader import build_validator, load_contract_json, load_schema

MCP_REGISTRY_FILE = "docs/contracts/registries/sage-mcp-tools-v1.json"
MCP_SCHEMA_FILE = "docs/contracts/schemas/sage-mcp-tools-v1.schema.json"
_TENANT_A = uuid4()
_TENANT_B = uuid4()


def _configure_mcp_keys(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    key_rw = "mcp-key-rw-tenant-a"
    key_ro = "mcp-key-ro-tenant-a"
    key_noscope = "mcp-key-noscope"
    key_b = "mcp-key-rw-tenant-b"
    mapping = {
        key_rw: {
            "tenant_id": str(_TENANT_A),
            "actor_id": "actor-a",
            "scopes": ["store.mcp"],
            "read_only_cap": False,
        },
        key_ro: {
            "tenant_id": str(_TENANT_A),
            "actor_id": "actor-ro",
            "scopes": ["store.mcp"],
            "read_only_cap": True,
        },
        key_noscope: {
            "tenant_id": str(_TENANT_A),
            "actor_id": "actor-ns",
            "scopes": ["desktop.commerce.read"],
            "read_only_cap": False,
        },
        key_b: {
            "tenant_id": str(_TENANT_B),
            "actor_id": "actor-b",
            "scopes": ["store.mcp"],
            "read_only_cap": False,
        },
    }
    monkeypatch.setattr(settings, "mcp_api_key_map", SecretStr(json.dumps(mapping)))
    return {"rw": key_rw, "ro": key_ro, "noscope": key_noscope, "b": key_b}


def _fake_account_ctx(tenant_id: object) -> AccountContext:
    tid = tenant_id if isinstance(tenant_id, UUID) else UUID(str(tenant_id))
    return AccountContext(
        tenant_id=tid,
        tenant_kind="organization",
        tenant_name="Synthetic Test Tenant",
        role="owner",
        account_id=None,
        user_id="mcp-test-user",
        auth_source="access_token_map",
    )


def _rpc(method: str, params: dict[str, object] | None = None, req_id: int = 1) -> dict[str, object]:
    payload: dict[str, object] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        payload["params"] = params
    return payload


def test_mcp_registry_matches_pinned_soul_11_tools_contract() -> None:
    schema = load_schema(MCP_SCHEMA_FILE)
    expected = load_contract_json(MCP_REGISTRY_FILE)
    actual = export_mcp_registry_document()

    assert list(build_validator(schema).iter_errors(actual)) == []
    assert actual["total_tools"] == 11
    assert actual["enabled_tools"] == 10
    assert actual["stub_tools"] == ["sage_provide_input"]
    assert [t["name"] for t in actual["tools"]] == [t["name"] for t in expected["tools"]]

    public_tools = list_public_mcp_tools(include_stubs=False)
    assert len(public_tools) == 10
    assert "sage_provide_input" not in {t["name"] for t in public_tools}


async def test_mcp_auth_scope_readonly_and_well_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keys = _configure_mcp_keys(monkeypatch)
    app = create_app()

    async def _fake_session() -> AsyncIterator[object]:
        yield object()

    app.dependency_overrides[get_db_session] = _fake_session

    async def _resolve_stub(
        _session: object,
        principal: object,
        **_kwargs: object,
    ) -> AccountContext:
        return _fake_account_ctx(principal.credential_tenant_id)  # type: ignore[attr-defined]

    # Resolve AccountContext in route unit test without requiring live DB rows.
    with patch(
        "app.adapters.mcp.auth.resolve_account_context",
        new=AsyncMock(side_effect=_resolve_stub),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Public well-known probe (no auth, no cache)
            wk = await client.get("/.well-known/oauth-protected-resource")
            assert wk.status_code == 200
            assert "no-store" in wk.headers["cache-control"]
            assert wk.json()["request_id"]
            assert wk.headers["x-request-id"] == wk.json()["request_id"]

            # 2. OPTIONS preflight on both /mcp/v1 and /mcp/v1/ (no 307 redirect!)
            for path in ("/mcp/v1", "/mcp/v1/"):
                opt = await client.options(path)
                assert opt.status_code == 204
                assert "Authorization" in opt.headers["access-control-allow-headers"]

            # 3. Missing auth / cookie-only -> 401 refused envelope
            no_auth = await client.post("/mcp/v1", json=_rpc("tools/list"))
            assert no_auth.status_code == 401
            assert no_auth.json() == {"state": "refused", "code": "desktop-bearer-required"}

            cookie_only = await client.post(
                "/mcp/v1/",
                json=_rpc("tools/list"),
                headers={"Cookie": "sv_rt_deadbeef=fake-ticket"},
            )
            assert cookie_only.status_code == 401
            assert cookie_only.json() == {"state": "refused", "code": "desktop-bearer-required"}

            # 4. Invalid key -> 401 refused envelope
            bad_key = await client.post(
                "/mcp/v1",
                json=_rpc("tools/list"),
                headers={"Authorization": "Bearer wrong-key"},
            )
            assert bad_key.status_code == 401
            assert bad_key.json() == {"state": "refused", "code": "desktop-token-signature-invalid"}

            # 5. Missing store.mcp scope -> 403 refused envelope
            no_scope = await client.post(
                "/mcp/v1",
                json=_rpc("tools/list"),
                headers={"Authorization": f"Bearer {keys['noscope']}"},
            )
            assert no_scope.status_code == 403
            assert no_scope.json() == {"state": "refused", "code": "desktop-token-scope-denied"}

            # 6. Authorized tools/list on both /mcp/v1 and /mcp/v1/ hides stub (10 tools)
            for path in ("/mcp/v1", "/mcp/v1/"):
                ok = await client.post(
                    path,
                    json=_rpc("tools/list"),
                    headers={"Authorization": f"Bearer {keys['rw']}"},
                )
                assert ok.status_code == 200
                tools = ok.json()["result"]["tools"]
                assert len(tools) == 10
                assert "sage_provide_input" not in {t["name"] for t in tools}

            # 7. read_only_cap blocks write tools
            ro_write = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_quote",
                        "arguments": {"workflow": "s1-product-direct", "inputs": {}},
                    },
                ),
                headers={"Authorization": f"Bearer {keys['ro']}"},
            )
            assert ro_write.status_code == 403
            assert (
                ro_write.json()["error"]["data"]["sage_code"]
                == "PERMISSION_TIER_EXCEEDS_STORE_BOUNDARY"
            )

            # 8. Calling stub sage_provide_input throws INPUT_NOT_NEEDED
            stub_res = await client.post(
                "/mcp/v1",
                json=_rpc(
                    "tools/call",
                    {
                        "name": "sage_provide_input",
                        "arguments": {"run_id": "run-x", "answers": {}},
                    },
                ),
                headers={"Authorization": f"Bearer {keys['rw']}"},
            )
            assert stub_res.status_code == 409
            assert stub_res.json()["error"]["data"]["tool_error"] == "INPUT_NOT_NEEDED"
