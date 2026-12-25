from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.adapters.db.session import get_db_session
from app.adapters.mcp import (
    McpEdgeStore,
    McpPrincipal,
    McpService,
    export_mcp_registry_document,
    list_public_mcp_tools,
)
from app.api.routes import mcp as mcp_route
from app.domain.tenancy import AccountContext
from app.main import create_app
from app.settings import settings
from tests.contracts.loader import build_validator, load_contract_json, load_schema

MCP_REGISTRY_FILE = "docs/contracts/registries/sage-mcp-tools-v1.json"
MCP_SCHEMA_FILE = "docs/contracts/schemas/sage-mcp-tools-v1.schema.json"
_MIN_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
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
    from uuid import UUID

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

    with patch.object(mcp_route, "resolve_account_context", new=AsyncMock(side_effect=_resolve_stub)):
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


async def test_mcp_upload_limits_idempotency_24h_and_tenant_isolation() -> None:
    now = datetime(2026, 12, 26, 0, 0, 0, tzinfo=UTC)
    store = McpEdgeStore(clock=lambda: now)
    service = McpService(store, settings)
    p_a = McpPrincipal(actor_id="actor-a", tenant_id=_TENANT_A, scopes=frozenset({"store.mcp"}))
    p_a2 = McpPrincipal(actor_id="actor-a2", tenant_id=_TENANT_A, scopes=frozenset({"store.mcp"}))
    p_b = McpPrincipal(actor_id="actor-b", tenant_id=_TENANT_B, scopes=frozenset({"store.mcp"}))

    # Reject non-image (MP4)
    mp4_res, mp4_st = await service.handle_request(
        _rpc(
            "tools/call",
            {
                "name": "sage_upload",
                "arguments": {
                    "filename": "clip.mp4",
                    "content_base64": base64.b64encode(b"\x00\x00\x00\x18ftypmp42").decode(),
                    "purpose": "input",
                },
            },
        ),
        principal=p_a,
    )
    assert mp4_st == 400
    assert "video-projects" in mp4_res["error"]["message"]

    # Reject appeal image > 5 MB
    big_appeal = _MIN_PNG + b"\x00" * (5 * 1024 * 1024)
    big_res, big_st = await service.handle_request(
        _rpc(
            "tools/call",
            {
                "name": "sage_upload",
                "arguments": {
                    "filename": "appeal.png",
                    "content_base64": base64.b64encode(big_appeal).decode(),
                    "purpose": "appeal",
                },
            },
        ),
        principal=p_a,
    )
    assert big_st == 413
    assert big_res["error"]["data"]["sage_code"] == "desktop-request-too-large"

    # Valid input image
    up_res, up_st = await service.handle_request(
        _rpc(
            "tools/call",
            {
                "name": "sage_upload",
                "arguments": {
                    "filename": "product.png",
                    "content_base64": base64.b64encode(_MIN_PNG).decode(),
                    "purpose": "input",
                },
            },
        ),
        principal=p_a,
    )
    assert up_st == 200
    file_id = up_res["result"]["structuredContent"]["file_id"]

    # Quote + run + idempotency replay within 24h + conflict on different quote
    q1_res, _ = await service.handle_request(
        _rpc(
            "tools/call",
            {
                "name": "sage_quote",
                "arguments": {
                    "workflow": "video-quality-review",
                    "inputs": {"project_id": "proj-1"},
                    "file_ids": [file_id],
                },
            },
        ),
        principal=p_a,
    )
    q1 = q1_res["result"]["structuredContent"]["quote_id"]

    q2_res, _ = await service.handle_request(
        _rpc(
            "tools/call",
            {
                "name": "sage_quote",
                "arguments": {
                    "workflow": "script-fact-validation",
                    "inputs": {"script_text": "hello"},
                },
            },
        ),
        principal=p_a,
    )
    q2 = q2_res["result"]["structuredContent"]["quote_id"]

    r1_res, r1_st = await service.handle_request(
        _rpc(
            "tools/call",
            {"name": "sage_run", "arguments": {"quote_id": q1, "idempotency_key": "idem-1"}},
        ),
        principal=p_a,
    )
    assert r1_st == 200
    run_id = r1_res["result"]["structuredContent"]["run_id"]
    assert r1_res["result"]["structuredContent"]["idempotent_replay"] is False

    # Replay same key + same quote returns same run_id
    replay_res, replay_st = await service.handle_request(
        _rpc(
            "tools/call",
            {"name": "sage_run", "arguments": {"quote_id": q1, "idempotency_key": "idem-1"}},
        ),
        principal=p_a,
    )
    assert replay_st == 200
    assert replay_res["result"]["structuredContent"]["run_id"] == run_id
    assert replay_res["result"]["structuredContent"]["idempotent_replay"] is True

    # Replay same key + different quote -> 409 IDEMPOTENCY_CONFLICT
    conflict_res, conflict_st = await service.handle_request(
        _rpc(
            "tools/call",
            {"name": "sage_run", "arguments": {"quote_id": q2, "idempotency_key": "idem-1"}},
        ),
        principal=p_a,
    )
    assert conflict_st == 409
    assert conflict_res["error"]["data"]["sage_code"] == "IDEMPOTENCY_CONFLICT"

    # Cross-tenant get_run -> 404 RUN_NOT_FOUND
    other_res, other_st = await service.handle_request(
        _rpc("tools/call", {"name": "sage_get_run", "arguments": {"run_id": run_id}}),
        principal=p_b,
    )
    assert other_st == 404
    assert other_res["error"]["data"]["sage_code"] == "RUN_NOT_FOUND"

    # Self-accept blocked; independent recipient succeeds
    self_acc, self_st = await service.handle_request(
        _rpc("tools/call", {"name": "sage_accept", "arguments": {"run_id": run_id}}),
        principal=p_a,
    )
    assert self_st == 409
    assert self_acc["error"]["data"]["sage_code"] == "INDEPENDENT_RECIPIENT_REQUIRED"

    ind_acc, ind_st = await service.handle_request(
        _rpc("tools/call", {"name": "sage_accept", "arguments": {"run_id": run_id}}),
        principal=p_a2,
    )
    assert ind_st == 200
    assert ind_acc["result"]["structuredContent"]["accepted"] is True

    # After 24h window expires, same key starts a new run
    now = now + timedelta(hours=24, seconds=1)
    new_res, new_st = await service.handle_request(
        _rpc(
            "tools/call",
            {"name": "sage_run", "arguments": {"quote_id": q1, "idempotency_key": "idem-1"}},
        ),
        principal=p_a,
    )
    assert new_st == 200
    assert new_res["result"]["structuredContent"]["run_id"] != run_id
    assert new_res["result"]["structuredContent"]["idempotent_replay"] is False
