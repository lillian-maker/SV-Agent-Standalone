"""`/mcp/v1` JSON-RPC 2.0 routes and `/.well-known/oauth-protected-resource` metadata."""

from __future__ import annotations

import hmac
import json
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.mcp import McpEdgeStore, McpPrincipal, McpService
from app.api.problems import get_request_id
from app.application.account_context import resolve_account_context
from app.domain.sage_contracts.error_codes import build_sage_error_payload
from app.domain.tenancy import AuthenticatedPrincipal
from app.domain.tenancy.errors import TenantContextError
from app.settings import Settings, settings

router = APIRouter(tags=["mcp"])

_EDGE_STORE = McpEdgeStore()
_NO_CACHE_HEADERS = {"Cache-Control": "no-store, no-cache, must-revalidate"}
_CORS_HEADERS = {
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": (
        "Authorization, Content-Type, X-Billing-Account, X-Request-Id, "
        "X-Sage-Desktop-Version, Idempotency-Key"
    ),
    "Access-Control-Max-Age": "600",
}


def get_mcp_edge_store() -> McpEdgeStore:
    return _EDGE_STORE


def _extract_bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if not auth:
        return None
    parts = auth.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token if token else None


def _authenticate_mcp_key(
    token: str,
    cfg: Settings,
) -> tuple[McpPrincipal | None, str]:
    """Authenticate `store-mcp-api-key` in constant time without default-tenant fallback.

    Returns `(principal, failure_code)`.
    """
    if cfg.mcp_api_key_map is None:
        return None, "desktop-token-signature-invalid"
    raw_map = cfg.mcp_api_key_map.get_secret_value().strip()
    if not raw_map:
        return None, "desktop-token-signature-invalid"
    try:
        parsed = json.loads(raw_map)
    except json.JSONDecodeError:
        return None, "desktop-token-signature-invalid"
    if not isinstance(parsed, dict):
        return None, "desktop-token-signature-invalid"

    token_bytes = token.encode("utf-8")
    matched_entry: dict[str, Any] | None = None
    matched = False
    for expected_key, entry in parsed.items():
        if not isinstance(expected_key, str) or not expected_key.strip():
            continue
        is_match = hmac.compare_digest(token_bytes, expected_key.encode("utf-8"))
        if is_match and not matched and isinstance(entry, dict):
            matched_entry = entry
        matched = matched or is_match

    if not matched or matched_entry is None:
        return None, "desktop-token-signature-invalid"

    raw_tenant = matched_entry.get("tenant_id")
    if not isinstance(raw_tenant, str) or not raw_tenant.strip():
        return None, "ACCOUNT_CONTEXT_REQUIRED"
    try:
        tenant_id = UUID(raw_tenant.strip())
    except ValueError:
        return None, "ACCOUNT_CONTEXT_REQUIRED"

    raw_scopes = matched_entry.get("scopes", [])
    scopes = (
        frozenset(str(s) for s in raw_scopes if isinstance(s, str))
        if isinstance(raw_scopes, list)
        else frozenset()
    )
    if "store.mcp" not in scopes:
        return None, "desktop-token-scope-denied"

    actor_id = str(matched_entry.get("actor_id") or "mcp-client")
    read_only_cap = bool(matched_entry.get("read_only_cap", False))
    return (
        McpPrincipal(
            actor_id=actor_id,
            tenant_id=tenant_id,
            scopes=scopes,
            read_only_cap=read_only_cap,
        ),
        "",
    )


def _refusal_response(request: Request, code: str, status: int) -> JSONResponse:
    req_id = get_request_id(request)
    payload, out_status = build_sage_error_payload(code, status=status, request_id=req_id)
    return JSONResponse(
        status_code=out_status,
        media_type="application/json",
        content=payload,
        headers={"X-Request-Id": req_id},
    )


@router.get(
    "/.well-known/oauth-protected-resource",
    operation_id="oauth_protected_resource_metadata_get",
)
@router.head(
    "/.well-known/oauth-protected-resource",
    operation_id="oauth_protected_resource_metadata_head",
)
@router.get(
    "/.well-known/oauth-protected-resource/{subpath:path}",
    operation_id="oauth_protected_resource_metadata_subpath_get",
)
@router.head(
    "/.well-known/oauth-protected-resource/{subpath:path}",
    operation_id="oauth_protected_resource_metadata_subpath_head",
)
async def oauth_protected_resource_metadata(
    request: Request,
    subpath: str = "",
) -> JSONResponse:
    req_id = get_request_id(request)
    base_url = str(request.base_url).rstrip("/")
    resource = f"{base_url}/{subpath}" if subpath else f"{base_url}/mcp/v1"
    issuer = settings.oauth_protected_resource_issuer.strip()
    body: dict[str, Any] = {
        "resource": resource,
        "authorization_servers": [issuer] if issuer else [],
        "scopes_supported": [
            "desktop.commerce.read",
            "desktop.store",
            "desktop.governance.write",
            "store.mcp",
        ],
        "bearer_methods_supported": ["header"],
        "request_id": req_id,
    }
    headers = {**_NO_CACHE_HEADERS, "X-Request-Id": req_id}
    return JSONResponse(status_code=200, content=body, headers=headers)


@router.options("/mcp/v1", operation_id="mcp_options_noslash")
@router.options("/mcp/v1/", operation_id="mcp_options_slash")
async def mcp_options(request: Request) -> Response:
    req_id = get_request_id(request)
    return Response(
        status_code=204,
        headers={**_CORS_HEADERS, "X-Request-Id": req_id},
    )


@router.post("/mcp/v1", operation_id="mcp_dispatch_noslash")
@router.post("/mcp/v1/", operation_id="mcp_dispatch_slash")
async def mcp_dispatch(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> JSONResponse:
    req_id = get_request_id(request)
    token = _extract_bearer_token(request)
    if token is None:
        return _refusal_response(request, "desktop-bearer-required", 401)

    principal, failure_code = _authenticate_mcp_key(token, settings)
    if principal is None:
        status = (
            403
            if failure_code == "desktop-token-scope-denied"
            else 400
            if failure_code == "ACCOUNT_CONTEXT_REQUIRED"
            else 401
        )
        return _refusal_response(request, failure_code, status)

    auth_principal = AuthenticatedPrincipal(
        actor_id=principal.actor_id,
        auth_source="access_token_map",
        credential_tenant_id=principal.tenant_id,
    )
    try:
        account_context = await resolve_account_context(
            session,
            auth_principal,
            billing_account_header=request.headers.get("x-billing-account"),
        )
    except TenantContextError as exc:
        return _refusal_response(request, exc.code, exc.status)

    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        return JSONResponse(
            status_code=400,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32700,
                    "message": "Parse error.",
                    "data": {"sage_code": "INVALID_REQUEST", "http_status": 400},
                },
            },
            headers={"X-Request-Id": req_id},
        )

    service = McpService(_EDGE_STORE, settings)
    with tenant_scope(account_context.tenant_id):
        payload, status_code = await service.handle_request(
            body,
            principal=principal,
            session=session,
        )
    in_transaction = getattr(session, "in_transaction", None)
    if callable(in_transaction) and in_transaction():
        if 200 <= status_code < 300:
            await session.commit()
        else:
            await session.rollback()
    return JSONResponse(
        status_code=status_code,
        content=payload,
        headers={"X-Request-Id": req_id},
    )
