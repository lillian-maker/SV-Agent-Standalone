"""Default-deny access guard and tenant-bound v2 resource-ticket cookies.

M2-2 builds on the M1-1 guardrail skeleton by mapping M1 access tokens to
explicit tenant UUIDs (no default-tenant fallback) and binding HMAC resource
tickets to both the canonical resource path and the tenant_id (v2; v1 tickets
are rejected as invalid). M2-3 will replace token-map principal resolution
with OIDC JWT Bearer verification and X-Billing-Account enforcement.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, SecretStr
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.problems import ApiProblem, problem_response
from app.domain.tenancy import AuthenticatedPrincipal
from app.settings import Settings, settings

ACCESS_TOKEN_HEADER = "X-Access-Token"
RESOURCE_TICKET_COOKIE_PREFIX = "sv_rt_"
_TICKET_KEY_DOMAIN = b"sv-agent:resource-ticket:v2"
_TICKET_VERSION = "v2"
_MIN_HEX_DIGEST_LEN = 64

EXEMPT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/health/live"),
        ("HEAD", "/health/live"),
        ("GET", "/health/ready"),
        ("HEAD", "/health/ready"),
    }
)

PRODUCTION_DISABLED_DOCS_PATHS: frozenset[str] = frozenset(
    {
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
    }
)

# Closed allowlist for browser-loaded resources that cannot attach custom headers
# (<video>, <a href> downloads). Every entry matches the exact API route path.
_TICKET_RESOURCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/api/v1/scripts/[0-9a-fA-F-]+/versions/[0-9a-fA-F-]+/export$"),
    re.compile(r"^/api/v1/video-projects/[0-9a-fA-F-]+/artifact$"),
    re.compile(r"^/api/v1/video-projects/[0-9a-fA-F-]+/review/bundle$"),
    re.compile(r"^/api/v1/video-projects/[0-9a-fA-F-]+/assets/[0-9a-fA-F-]+/file$"),
    re.compile(r"^/api/v1/video-projects/motion-references/(?!\.)[^/\\?#]+$"),
    re.compile(r"^/api/v1/video-generations/[0-9a-fA-F-]+/artifact$"),
)

router = APIRouter(tags=["auth"])


def _non_blank_secrets(*slots: SecretStr | None) -> tuple[str, ...]:
    values: list[str] = []
    for slot in slots:
        if slot is None:
            continue
        raw = slot.get_secret_value()
        if raw.strip():
            values.append(raw)
    return tuple(values)


def _parse_optional_uuid(raw: str | None) -> UUID | None:
    if raw is None or not raw.strip():
        return None
    try:
        return UUID(raw.strip())
    except ValueError:
        return None


def _parse_token_tenant_map(secret_map: SecretStr | None) -> tuple[tuple[str, UUID | None], ...]:
    if secret_map is None:
        return ()
    raw = secret_map.get_secret_value().strip()
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(parsed, dict):
        return ()
    entries: list[tuple[str, UUID | None]] = []
    for token_key, tenant_value in parsed.items():
        if not isinstance(token_key, str) or not token_key.strip():
            continue
        tenant_uuid = _parse_optional_uuid(
            tenant_value if isinstance(tenant_value, str) else None
        )
        entries.append((token_key, tenant_uuid))
    return tuple(entries)


def _validate_token_tenant_map_strict(secret_map: SecretStr | None) -> int:
    if secret_map is None:
        return 0
    raw = secret_map.get_secret_value().strip()
    if not raw:
        return 0
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            "Production startup blocked: REM_ACCESS_TOKEN_TENANT_MAP must be valid JSON."
        ) from exc
    if not isinstance(parsed, dict):
        raise RuntimeError(  # noqa: TRY004
            "Production startup blocked: REM_ACCESS_TOKEN_TENANT_MAP must be a JSON object."
        )
    count = 0
    for token_key, tenant_value in parsed.items():
        if not isinstance(token_key, str) or not token_key.strip():
            raise RuntimeError(
                "Production startup blocked: REM_ACCESS_TOKEN_TENANT_MAP contains a blank token key."
            )
        if not isinstance(tenant_value, str) or _parse_optional_uuid(tenant_value) is None:
            raise RuntimeError(
                "Production startup blocked: REM_ACCESS_TOKEN_TENANT_MAP contains an invalid tenant UUID."
            )
        count += 1
    return count


def constant_time_token_matches(provided: str | None, *configured_slots: SecretStr | None) -> bool:
    """Verify a presented token against all non-blank slots without short-circuiting."""
    expected_values = _non_blank_secrets(*configured_slots)
    if not expected_values:
        return False
    if provided is None or not provided.strip():
        return False
    provided_bytes = provided.encode("utf-8")
    matched = False
    for expected in expected_values:
        # Evaluate every slot with hmac.compare_digest (no early return).
        slot_match = hmac.compare_digest(provided_bytes, expected.encode("utf-8"))
        matched = matched or slot_match
    return matched


def match_access_token_to_tenant(
    provided: str | None,
    cfg: Settings,
) -> tuple[bool, UUID | None]:
    """Match a presented X-Access-Token to its explicitly configured tenant UUID.

    Evaluates every candidate slot in constant time without short-circuiting.
    Returns ``(matched, tenant_id)``. When ``matched`` is True and ``tenant_id``
    is None, callers MUST fail closed with ``400 ACCOUNT_CONTEXT_REQUIRED``.
    """
    if provided is None or not provided.strip():
        return False, None
    primary_tenant = _parse_optional_uuid(cfg.access_token_tenant_id)
    candidates: list[tuple[str, UUID | None]] = [
        (raw, primary_tenant)
        for raw in _non_blank_secrets(cfg.access_token, cfg.access_token_previous)
    ]
    candidates.extend(_parse_token_tenant_map(cfg.access_token_tenant_map))
    if not candidates:
        return False, None

    provided_bytes = provided.encode("utf-8")
    matched = False
    matched_tenant: UUID | None = None
    for expected_token, tenant_uuid in candidates:
        slot_match = hmac.compare_digest(provided_bytes, expected_token.encode("utf-8"))
        if slot_match and not matched:
            matched_tenant = tenant_uuid
        matched = matched or slot_match
    return matched, matched_tenant


def validate_startup_security(cfg: Settings) -> None:
    """Fail fast in production if required secrets or tenant mappings are absent/invalid."""
    if cfg.environment != "production":
        return
    missing: list[str] = []
    if not _non_blank_secrets(cfg.access_token):
        missing.append("REM_ACCESS_TOKEN")
    if not _non_blank_secrets(cfg.settings_write_token):
        missing.append("REM_SETTINGS_WRITE_TOKEN")
    if not _non_blank_secrets(cfg.credential_encryption_key):
        missing.append("REM_CREDENTIAL_ENCRYPTION_KEY")
    if missing:
        raise RuntimeError(
            "Production startup blocked: missing required secret environment variable(s): "
            + ", ".join(missing)
        )
    if "local-development-only" in cfg.database_url:
        raise RuntimeError(
            "Production startup blocked: REM_DATABASE_URL must not contain a development password."
        )
    has_primary_tenant = False
    if cfg.access_token_tenant_id is not None and cfg.access_token_tenant_id.strip():
        if _parse_optional_uuid(cfg.access_token_tenant_id) is None:
            raise RuntimeError(
                "Production startup blocked: REM_ACCESS_TOKEN_TENANT_ID must be a valid UUID."
            )
        has_primary_tenant = True
    map_count = _validate_token_tenant_map_strict(cfg.access_token_tenant_map)
    if not has_primary_tenant and map_count == 0:
        raise RuntimeError(
            "Production startup blocked: REM_ACCESS_TOKEN_TENANT_ID (or "
            "REM_ACCESS_TOKEN_TENANT_MAP) is required."
        )


def _normalize_resource_path(raw_path: str) -> str | None:
    if not raw_path or not raw_path.startswith("/"):
        return None
    if any(ord(ch) < 32 or ch in {"?", "#", "\\"} for ch in raw_path):
        return None
    if ".." in raw_path.split("/"):
        return None
    stripped = raw_path.rstrip("/")
    if not stripped:
        return None
    if not any(pattern.fullmatch(stripped) for pattern in _TICKET_RESOURCE_PATTERNS):
        return None
    return stripped


def is_ticket_eligible_resource_path(path: str) -> bool:
    return _normalize_resource_path(path) is not None


def _path_digest(canonical_path: str) -> str:
    return hashlib.sha256(canonical_path.encode("utf-8")).hexdigest()


def resource_ticket_cookie_name(canonical_path: str) -> str:
    return f"{RESOURCE_TICKET_COOKIE_PREFIX}{_path_digest(canonical_path)[:8]}"


def _ticket_signing_keys(*slots: SecretStr | None) -> tuple[bytes, ...]:
    keys: list[bytes] = []
    for raw in _non_blank_secrets(*slots):
        keys.append(hmac.new(raw.encode("utf-8"), _TICKET_KEY_DOMAIN, hashlib.sha256).digest())
    return tuple(keys)


def _sign_ticket_payload(signing_key: bytes, payload: str) -> str:
    return hmac.new(signing_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()


def mint_resource_ticket(
    canonical_path: str,
    *,
    tenant_id: UUID,
    now: int | None = None,
    ttl_seconds: int | None = None,
) -> tuple[str, int]:
    """Mint a stateless v2 HMAC-SHA256 ticket bound to (tenant_id, canonical_path)."""
    signing_keys = _ticket_signing_keys(settings.access_token)
    if not signing_keys:
        raise ApiProblem(
            status=503,
            code="ACCESS_GUARD_MISCONFIGURED",
            title="Access guard unavailable",
            detail="The server access credential is not configured.",
        )
    ttl = settings.media_ticket_ttl_seconds if ttl_seconds is None else ttl_seconds
    current_ts = int(time.time()) if now is None else now
    exp = current_ts + ttl
    nonce = secrets.token_hex(12)
    payload = f"{_TICKET_VERSION}.{exp}.{nonce}.{tenant_id}.{_path_digest(canonical_path)}"
    signature = _sign_ticket_payload(signing_keys[0], payload)
    return f"{payload}.{signature}", ttl


def verify_resource_ticket(
    ticket: str,
    *,
    expected_path: str,
    now: int | None = None,
) -> tuple[Literal["ok", "expired", "scope_mismatch", "invalid"], UUID | None]:
    """Verify v2 ticket signature, expiration, tenant UUID, and path binding.

    Legacy v1 tickets (5-part payload / v1 domain) are unconditionally rejected
    as ``invalid`` (TTL was 120 seconds).
    """
    signing_keys = _ticket_signing_keys(settings.access_token, settings.access_token_previous)
    if not signing_keys or not ticket:
        return "invalid", None
    parts = ticket.split(".")
    if len(parts) != 6:
        return "invalid", None
    version, exp_raw, nonce, tenant_raw, signed_path_digest, signature = parts
    if (
        version != _TICKET_VERSION
        or not nonce
        or len(signed_path_digest) != _MIN_HEX_DIGEST_LEN
    ):
        return "invalid", None
    try:
        exp = int(exp_raw)
        tenant_id = UUID(tenant_raw)
    except ValueError:
        return "invalid", None

    payload = f"{version}.{exp_raw}.{nonce}.{tenant_raw}.{signed_path_digest}"
    sig_bytes = signature.encode("utf-8")
    sig_valid = False
    for key in signing_keys:
        expected_sig = _sign_ticket_payload(key, payload).encode("utf-8")
        slot_ok = hmac.compare_digest(sig_bytes, expected_sig)
        sig_valid = sig_valid or slot_ok
    if not sig_valid:
        return "invalid", None

    current_ts = int(time.time()) if now is None else now
    if exp < current_ts:
        return "expired", None

    expected_digest = _path_digest(expected_path)
    if not hmac.compare_digest(signed_path_digest.encode("utf-8"), expected_digest.encode("utf-8")):
        return "scope_mismatch", None
    return "ok", tenant_id


def _has_any_signed_ticket_cookie(request: Request) -> bool:
    for name, value in request.cookies.items():
        if not name.startswith(RESOURCE_TICKET_COOKIE_PREFIX):
            continue
        result, _tenant_id = verify_resource_ticket(value, expected_path=request.url.path)
        if result in {"ok", "scope_mismatch"}:
            return True
    return False


class ResourceTicketInput(BaseModel):
    resource_path: str = Field(min_length=1, max_length=512)


class ResourceTicketOutput(BaseModel):
    resource_path: str
    expires_in_seconds: int


@router.post("/api/v1/auth/resource-tickets", response_model=ResourceTicketOutput)
async def issue_resource_ticket(
    payload: ResourceTicketInput,
    request: Request,
    response: Response,
) -> ResourceTicketOutput:
    principal: AuthenticatedPrincipal | None = getattr(request.state, "auth_principal", None)
    if principal is None or principal.credential_tenant_id is None:
        raise ApiProblem(
            status=400,
            code="ACCOUNT_CONTEXT_REQUIRED",
            title="Account context required",
            detail="A valid tenant context is required to mint a resource ticket.",
        )
    canonical_path = _normalize_resource_path(payload.resource_path)
    if canonical_path is None:
        raise ApiProblem(
            status=400,
            code="RESOURCE_TICKET_PATH_NOT_ALLOWED",
            title="Resource path not allowed",
            detail="The requested path is not eligible for a media resource ticket.",
        )
    ticket, ttl = mint_resource_ticket(
        canonical_path,
        tenant_id=principal.credential_tenant_id,
    )
    forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
    is_https = request.url.scheme == "https" or forwarded_proto == "https"
    response.set_cookie(
        key=resource_ticket_cookie_name(canonical_path),
        value=ticket,
        max_age=ttl,
        httponly=True,
        samesite="strict",
        secure=is_https,
        path="/",
    )
    return ResourceTicketOutput(resource_path=canonical_path, expires_in_seconds=ttl)


class AccessGuardMiddleware:
    """ASGI default-deny guard enforced before route dispatch."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request = Request(scope, receive=receive)
        path = request.url.path
        method = request.method.upper()

        if settings.environment == "production" and path in PRODUCTION_DISABLED_DOCS_PATHS:
            await problem_response(
                request,
                status=404,
                code="NOT_FOUND",
                title="Not found",
                detail="The requested resource does not exist.",
            )(scope, receive, send)
            return

        if (method, path) in EXEMPT_ROUTES:
            await self._app(scope, receive, send)
            return

        presented = request.headers.get(ACCESS_TOKEN_HEADER.lower())
        matched, tenant_id = match_access_token_to_tenant(presented, settings)
        if matched:
            if tenant_id is None:
                await problem_response(
                    request,
                    status=400,
                    code="ACCOUNT_CONTEXT_REQUIRED",
                    title="Account context required",
                    detail="No tenant mapping is configured for the presented access credential.",
                )(scope, receive, send)
                return
            state = scope.setdefault("state", {})
            state["auth_principal"] = AuthenticatedPrincipal(
                actor_id="access_token",
                auth_source="access_token_map",
                credential_tenant_id=tenant_id,
            )
            await self._app(scope, receive, send)
            return

        if method in {"GET", "HEAD"} and is_ticket_eligible_resource_path(path):
            canonical = _normalize_resource_path(path)
            if canonical is not None:
                ticket = request.cookies.get(resource_ticket_cookie_name(canonical))
                if ticket is not None:
                    outcome, ticket_tenant_id = verify_resource_ticket(
                        ticket, expected_path=canonical
                    )
                    if outcome == "ok" and ticket_tenant_id is not None:
                        state = scope.setdefault("state", {})
                        state["auth_principal"] = AuthenticatedPrincipal(
                            actor_id="resource_ticket",
                            auth_source="resource_ticket",
                            credential_tenant_id=ticket_tenant_id,
                        )
                        await self._app(scope, receive, send)
                        return
                    if outcome == "expired":
                        await problem_response(
                            request,
                            status=401,
                            code="RESOURCE_TICKET_EXPIRED",
                            title="Resource ticket expired",
                            detail="The resource ticket has expired. Request a new ticket and retry.",
                        )(scope, receive, send)
                        return
                    if outcome == "scope_mismatch":
                        await problem_response(
                            request,
                            status=403,
                            code="RESOURCE_TICKET_SCOPE_MISMATCH",
                            title="Resource ticket scope mismatch",
                            detail="The resource ticket is not valid for this resource.",
                        )(scope, receive, send)
                        return
                    await problem_response(
                        request,
                        status=401,
                        code="RESOURCE_TICKET_INVALID",
                        title="Resource ticket invalid",
                        detail="The resource ticket is invalid.",
                    )(scope, receive, send)
                    return

                if _has_any_signed_ticket_cookie(request):
                    await problem_response(
                        request,
                        status=403,
                        code="RESOURCE_TICKET_SCOPE_MISMATCH",
                        title="Resource ticket scope mismatch",
                        detail="The resource ticket is not valid for this resource.",
                    )(scope, receive, send)
                    return

        has_header = presented is not None and bool(presented.strip())
        await problem_response(
            request,
            status=401,
            code="ACCESS_TOKEN_INVALID" if has_header else "ACCESS_TOKEN_REQUIRED",
            title="Authentication required",
            detail=(
                "The access credential is invalid."
                if has_header
                else "A valid access credential is required."
            ),
        )(scope, receive, send)
