"""MCP credential verifier port (`store_api_key`, `desktop_oidc`, non-prod `dev_static_map`) and download tokens."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import UUID

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.identity_repository import IdentityRepository
from app.api.auth import (
    build_audit_request_context,
    constant_time_token_matches,
    get_jwks_client_for_app,
    get_rate_limiter_for_request,
)
from app.api.problems import ApiProblem
from app.application.account_context import resolve_account_context
from app.application.identity import IdentityService
from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.hashing import resolve_identity_hash_key, sha256_subject_audit_hash
from app.domain.identity.jwt_verifier import decode_and_verify_bearer_jwt, preflight_parse_jwt
from app.domain.tenancy import AccountContext, AuthenticatedPrincipal
from app.domain.tenancy.errors import TenantContextError
from app.settings import Settings

from .repository import McpCredentialRepository

_DOWNLOAD_TOKEN_DOMAIN = b"sv-agent:mcp-download:v1"
_DOWNLOAD_TOKEN_VERSION = "v1"
_EPHEMERAL_DEV_DOWNLOAD_SECRET: bytes = secrets.token_bytes(32)


@dataclass(frozen=True, slots=True)
class McpPrincipal:
    actor_id: str
    tenant_id: UUID
    scopes: frozenset[str]
    read_only_cap: bool = False
    monthly_credit_budget: int = 2000
    available_credits: int = 0
    key_monthly_budget: int = 500
    single_run_cap: int = 500
    key_id: str | None = None
    credential_path: str = "store_api_key"
    credential_id: str | None = None
    purpose: str | None = None
    account_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class McpVerifiedAuth:
    principal: McpPrincipal
    account_context: AccountContext
    credential_path: str
    credential_id: str | None
    purpose: str | None


class McpAuthRefusal(Exception):
    def __init__(
        self,
        code: str,
        status: int,
        *,
        reason: str | None = None,
        credential_path: str = "unauthenticated",
        credential_id: str | None = None,
        purpose: str | None = None,
        actor_id: str | None = None,
        tenant_id: UUID | None = None,
        account_id: UUID | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.reason = reason
        self.credential_path = credential_path
        self.credential_id = credential_id
        self.purpose = purpose
        self.actor_id = actor_id
        self.tenant_id = tenant_id
        self.account_id = account_id


class McpCredentialVerifierPort(Protocol):
    async def verify_request(
        self,
        request: Request,
        *,
        token: str,
        session: object,
    ) -> McpVerifiedAuth: ...


def hash_store_api_key(hash_key: bytes, raw_secret: str) -> str:
    """Compute HMAC-SHA256 hex digest for storing/looking up Store MCP API keys."""
    return hmac.new(hash_key, raw_secret.encode("utf-8"), hashlib.sha256).hexdigest()


def extract_bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if not auth:
        return None
    parts = auth.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token if token else None


def _match_static_dev_map(
    token: str,
    cfg: Settings,
) -> tuple[McpPrincipal | None, str]:
    if cfg.environment == "production":
        return None, "desktop-token-signature-invalid"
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
    single_run_cap = int(matched_entry.get("single_run_cap", cfg.mcp_default_single_run_cap))
    monthly_budget = int(
        matched_entry.get("monthly_credit_budget", cfg.mcp_default_tenant_monthly_budget)
    )
    key_budget = int(matched_entry.get("key_monthly_budget", cfg.mcp_default_key_monthly_budget))
    cred_id = f"static:{hashlib.sha256(token_bytes).hexdigest()[:12]}"
    return (
        McpPrincipal(
            actor_id=actor_id,
            tenant_id=tenant_id,
            scopes=scopes,
            read_only_cap=read_only_cap,
            monthly_credit_budget=monthly_budget,
            key_monthly_budget=key_budget,
            single_run_cap=single_run_cap,
            key_id=None,
            credential_path="dev_static_map",
            credential_id=cred_id,
            purpose="internal_ops",
        ),
        "",
    )


class CompositeMcpCredentialVerifier:
    """Authenticates Store API Keys (`mcp_api_keys`), Desktop OIDC JWTs, or non-prod static map."""

    def __init__(self, cfg: Settings) -> None:
        self._cfg = cfg

    async def verify_request(
        self,
        request: Request,
        *,
        token: str,
        session: object,
    ) -> McpVerifiedAuth:
        # Unused helper reference silenced while explicitly forbidding break-glass constants here.
        _ = constant_time_token_matches
        now = datetime.now(UTC)
        billing_header = request.headers.get("x-billing-account")

        # 1. Database-backed Store API Key lookup via HMAC-SHA256.
        if isinstance(session, AsyncSession):
            hash_key = resolve_identity_hash_key(self._cfg)
            key_hash = hash_store_api_key(hash_key, token)
            key_rec = await McpCredentialRepository(session).get_by_key_hash(key_hash)
            if key_rec is not None:
                if key_rec.expires_at is not None and key_rec.expires_at <= now:
                    raise McpAuthRefusal(
                        "desktop-token-expired",
                        401,
                        credential_path="store_api_key",
                        credential_id=key_rec.key_id,
                        purpose=key_rec.purpose,
                        actor_id=key_rec.created_by,
                        tenant_id=key_rec.tenant_id,
                    )
                if key_rec.revoked_at is not None:
                    raise McpAuthRefusal(
                        "desktop-token-revoked",
                        401,
                        reason=key_rec.revoked_reason or "key_revoked",
                        credential_path="store_api_key",
                        credential_id=key_rec.key_id,
                        purpose=key_rec.purpose,
                        actor_id=key_rec.created_by,
                        tenant_id=key_rec.tenant_id,
                    )
                rev = await IdentityRepository(session).find_active_revocation(
                    jti=key_rec.key_id,
                    user_id=key_rec.created_by,
                    issuer=None,
                    subject_hash=None,
                    iat=key_rec.created_at.timestamp(),
                )
                if rev is not None:
                    raise McpAuthRefusal(
                        "desktop-token-revoked",
                        401,
                        reason=rev.reason,
                        credential_path="store_api_key",
                        credential_id=key_rec.key_id,
                        purpose=key_rec.purpose,
                        actor_id=key_rec.created_by,
                        tenant_id=key_rec.tenant_id,
                    )
                scopes = frozenset(str(s) for s in (key_rec.scopes or []))
                if "store.mcp" not in scopes:
                    raise McpAuthRefusal(
                        "desktop-token-scope-denied",
                        403,
                        credential_path="store_api_key",
                        credential_id=key_rec.key_id,
                        purpose=key_rec.purpose,
                        actor_id=key_rec.created_by,
                        tenant_id=key_rec.tenant_id,
                    )

                auth_principal = AuthenticatedPrincipal(
                    actor_id=key_rec.created_by,
                    auth_source="access_token_map",
                    credential_tenant_id=key_rec.tenant_id,
                    user_id=key_rec.created_by,
                )
                try:
                    account_ctx = await resolve_account_context(
                        session,
                        auth_principal,
                        billing_account_header=billing_header,
                    )
                except TenantContextError as exc:
                    raise McpAuthRefusal(
                        exc.code,
                        exc.status,
                        credential_path="store_api_key",
                        credential_id=key_rec.key_id,
                        purpose=key_rec.purpose,
                        actor_id=key_rec.created_by,
                        tenant_id=key_rec.tenant_id,
                    ) from exc

                principal = McpPrincipal(
                    actor_id=key_rec.created_by,
                    tenant_id=account_ctx.tenant_id,
                    scopes=scopes,
                    read_only_cap=bool(key_rec.read_only_cap),
                    monthly_credit_budget=self._cfg.mcp_default_tenant_monthly_budget,
                    key_monthly_budget=int(key_rec.monthly_credit_budget),
                    single_run_cap=int(key_rec.single_run_cap),
                    key_id=key_rec.key_id,
                    credential_path="store_api_key",
                    credential_id=key_rec.key_id,
                    purpose=key_rec.purpose,
                    account_id=account_ctx.account_id,
                )
                return McpVerifiedAuth(
                    principal=principal,
                    account_context=account_ctx,
                    credential_path="store_api_key",
                    credential_id=key_rec.key_id,
                    purpose=key_rec.purpose,
                )

        # 2. Non-production static map transition fallback (strictly disabled in production).
        static_principal, static_fail_code = _match_static_dev_map(token, self._cfg)
        if static_principal is not None:
            auth_principal = AuthenticatedPrincipal(
                actor_id=static_principal.actor_id,
                auth_source="access_token_map",
                credential_tenant_id=static_principal.tenant_id,
            )
            try:
                account_ctx = await resolve_account_context(
                    session,  # type: ignore[arg-type]
                    auth_principal,
                    billing_account_header=billing_header,
                )
            except TenantContextError as exc:
                raise McpAuthRefusal(
                    exc.code,
                    exc.status,
                    credential_path="dev_static_map",
                    credential_id=static_principal.credential_id,
                    purpose="internal_ops",
                    actor_id=static_principal.actor_id,
                    tenant_id=static_principal.tenant_id,
                ) from exc
            resolved = McpPrincipal(
                actor_id=static_principal.actor_id,
                tenant_id=account_ctx.tenant_id,
                scopes=static_principal.scopes,
                read_only_cap=static_principal.read_only_cap,
                monthly_credit_budget=static_principal.monthly_credit_budget,
                key_monthly_budget=static_principal.key_monthly_budget,
                single_run_cap=static_principal.single_run_cap,
                key_id=None,
                credential_path="dev_static_map",
                credential_id=static_principal.credential_id,
                purpose="internal_ops",
                account_id=account_ctx.account_id,
            )
            return McpVerifiedAuth(
                principal=resolved,
                account_context=account_ctx,
                credential_path="dev_static_map",
                credential_id=resolved.credential_id,
                purpose="internal_ops",
            )
        if static_fail_code != "desktop-token-signature-invalid":
            status = 403 if static_fail_code == "desktop-token-scope-denied" else 400
            raise McpAuthRefusal(
                static_fail_code,
                status,
                credential_path="dev_static_map",
            )

        # 3. Desktop OIDC Bearer JWT (no derived credentials in B6).
        if (
            isinstance(session, AsyncSession)
            and token.count(".") == 2
            and self._cfg.sage_desktop_oidc_issuer
            and self._cfg.sage_desktop_oidc_issuer.strip()
            and self._cfg.sage_desktop_oidc_jwks_uri
            and self._cfg.sage_desktop_oidc_jwks_uri.strip()
        ):
            try:
                preflight = preflight_parse_jwt(token)
                jwks_client = get_jwks_client_for_app(request.app)
                jwk = await jwks_client.get_jwk(preflight.kid)
                claims = decode_and_verify_bearer_jwt(
                    preflight,
                    jwk,
                    expected_issuer=self._cfg.sage_desktop_oidc_issuer.strip(),
                    expected_audience=(self._cfg.sage_desktop_oidc_audience or "").strip(),
                    expected_client_id=(self._cfg.sage_desktop_oidc_client_id or "").strip()
                    or None,
                )
            except IdentityAuthError as exc:
                raise McpAuthRefusal(
                    exc.code,
                    exc.status,
                    reason=exc.reason,
                    credential_path="desktop_oidc",
                ) from exc

            hash_key = resolve_identity_hash_key(self._cfg)
            audit_ctx = build_audit_request_context(request, hash_key=hash_key)
            rate_limiter = get_rate_limiter_for_request(request)
            try:
                auth_principal, _did_write = await IdentityService(
                    hash_key=hash_key
                ).authenticate_bearer_claims(
                    session,
                    claims,
                    audit_ctx=audit_ctx,
                    rate_limiter=rate_limiter,
                )
            except IdentityAuthError as exc:
                raise McpAuthRefusal(
                    exc.code,
                    exc.status,
                    reason=exc.reason,
                    credential_path="desktop_oidc",
                    credential_id=(claims.jti or sha256_subject_audit_hash(claims.subject)[:16]),
                ) from exc

            if "store.mcp" not in auth_principal.scopes:
                raise McpAuthRefusal(
                    "desktop-token-scope-denied",
                    403,
                    credential_path="desktop_oidc",
                    credential_id=(claims.jti or sha256_subject_audit_hash(claims.subject)[:16]),
                    actor_id=auth_principal.actor_id,
                )

            try:
                account_ctx = await resolve_account_context(
                    session,
                    auth_principal,
                    billing_account_header=billing_header,
                )
            except TenantContextError as exc:
                raise McpAuthRefusal(
                    exc.code,
                    exc.status,
                    credential_path="desktop_oidc",
                    credential_id=(claims.jti or sha256_subject_audit_hash(claims.subject)[:16]),
                    actor_id=auth_principal.actor_id,
                ) from exc

            cred_id = (claims.jti or sha256_subject_audit_hash(claims.subject)[:16])[:128]
            principal = McpPrincipal(
                actor_id=auth_principal.actor_id,
                tenant_id=account_ctx.tenant_id,
                scopes=auth_principal.scopes,
                read_only_cap=False,
                monthly_credit_budget=self._cfg.mcp_default_tenant_monthly_budget,
                key_monthly_budget=self._cfg.mcp_default_key_monthly_budget,
                single_run_cap=self._cfg.mcp_default_single_run_cap,
                key_id=None,
                credential_path="desktop_oidc",
                credential_id=cred_id,
                purpose=None,
                account_id=account_ctx.account_id,
            )
            return McpVerifiedAuth(
                principal=principal,
                account_context=account_ctx,
                credential_path="desktop_oidc",
                credential_id=cred_id,
                purpose=None,
            )

        raise McpAuthRefusal("desktop-token-signature-invalid", 401)


@dataclass(frozen=True, slots=True)
class DeliverableTokenClaims:
    tenant_id: UUID
    key_id: str | None
    actor_id: str
    run_id: str
    project_id: UUID
    artifact_id: str
    file_kind: Literal["video", "sagepack"]
    content_hash: str
    exp: int
    nonce: str


class DeliverableTokenError(Exception):
    def __init__(self, code: str, *, soul_code: str, status: int = 401) -> None:
        super().__init__(code)
        self.code = code
        self.soul_code = soul_code
        self.status = status


def _download_signing_keys(cfg: Settings) -> tuple[bytes, ...]:
    slots: list[str] = []
    for candidate in (
        cfg.mcp_download_secret,
        cfg.resource_ticket_secret,
        cfg.resource_ticket_secret_previous,
    ):
        if candidate is not None:
            raw = candidate.get_secret_value().strip()
            if raw:
                slots.append(raw)
    if slots:
        return tuple(
            hmac.new(item.encode("utf-8"), _DOWNLOAD_TOKEN_DOMAIN, hashlib.sha256).digest()
            for item in slots
        )
    if cfg.environment == "production":
        raise ApiProblem(
            status=503,
            code="ACCESS_GUARD_MISCONFIGURED",
            title="Download signing unavailable",
            detail="REM_MCP_DOWNLOAD_SECRET is not configured.",
        )
    return (hmac.new(_EPHEMERAL_DEV_DOWNLOAD_SECRET, _DOWNLOAD_TOKEN_DOMAIN, hashlib.sha256).digest(),)


def sign_deliverable_token(
    cfg: Settings,
    *,
    tenant_id: UUID,
    key_id: str | None,
    actor_id: str,
    run_id: str,
    project_id: UUID,
    artifact_id: str,
    file_kind: Literal["video", "sagepack"],
    content_hash: str,
    ttl_seconds: int | None = None,
    now: int | None = None,
) -> str:
    keys = _download_signing_keys(cfg)
    current_ts = int(time.time()) if now is None else now
    ttl = cfg.mcp_download_url_ttl_seconds if ttl_seconds is None else ttl_seconds
    payload_obj: dict[str, Any] = {
        "t": str(tenant_id),
        "k": key_id,
        "a": actor_id,
        "r": run_id,
        "p": str(project_id),
        "art": artifact_id,
        "fk": file_kind,
        "h": content_hash,
        "exp": current_ts + ttl,
        "n": secrets.token_hex(8),
    }
    raw_json = json.dumps(payload_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")
    signing_input = f"{_DOWNLOAD_TOKEN_VERSION}.{b64}"
    sig = hmac.new(keys[0], signing_input.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{signing_input}.{sig}"


def verify_deliverable_token(
    cfg: Settings,
    token: str,
    *,
    now: int | None = None,
) -> DeliverableTokenClaims:
    keys = _download_signing_keys(cfg)
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != _DOWNLOAD_TOKEN_VERSION:
        raise DeliverableTokenError(
            "DELIVERABLE_TOKEN_INVALID",
            soul_code="desktop-token-signature-invalid",
            status=401,
        )
    signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
    presented_sig = parts[2]
    matched = False
    for k in keys:
        expected_sig = hmac.new(k, signing_input, hashlib.sha256).hexdigest()
        if hmac.compare_digest(presented_sig, expected_sig):
            matched = True
    if not matched:
        raise DeliverableTokenError(
            "DELIVERABLE_TOKEN_INVALID",
            soul_code="desktop-token-signature-invalid",
            status=401,
        )

    try:
        padded = parts[1] + ("=" * ((4 - (len(parts[1]) % 4)) % 4))
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, Mapping):
            raise TypeError("not dict")
        tenant_id = UUID(str(parsed["t"]))
        project_id = UUID(str(parsed["p"]))
        file_kind = str(parsed["fk"])
        if file_kind not in {"video", "sagepack"}:
            raise ValueError("bad file_kind")
        exp = int(parsed["exp"])
        current_ts = int(time.time()) if now is None else now
        if current_ts > exp:
            raise DeliverableTokenError(
                "DELIVERABLE_TOKEN_EXPIRED",
                soul_code="desktop-token-expired",
                status=401,
            )
        return DeliverableTokenClaims(
            tenant_id=tenant_id,
            key_id=str(parsed["k"]) if parsed.get("k") is not None else None,
            actor_id=str(parsed["a"]),
            run_id=str(parsed["r"]),
            project_id=project_id,
            artifact_id=str(parsed["art"]),
            file_kind=file_kind,  # type: ignore[arg-type]
            content_hash=str(parsed["h"]),
            exp=exp,
            nonce=str(parsed["n"]),
        )
    except DeliverableTokenError:
        raise
    except (binascii.Error, KeyError, TypeError, ValueError, UnicodeDecodeError) as exc:
        raise DeliverableTokenError(
            "DELIVERABLE_TOKEN_INVALID",
            soul_code="desktop-token-signature-invalid",
            status=401,
        ) from exc
