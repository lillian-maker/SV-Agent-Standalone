"""Web Studio BFF authentication routes (B1 / ADR 0018).

Routes implemented (7 new operations under `/api/v1/auth/*`):
- Public / ticket entrypoints (no session cookie required):
  - `GET  /api/v1/auth/login`     (Authorization Code + PKCE S256 redirect)
  - `GET  /api/v1/auth/callback`  (state + nonce + ID token verification -> cookie)
  - `POST /api/v1/auth/exchange`  (D13 one-time launch ticket, disabled by default)
- Authenticated `web_session` routes:
  - `GET  /api/v1/auth/csrf`
  - `GET  /api/v1/auth/session`
  - `POST /api/v1/auth/tenants/switch`  (CSRF + session rotation)
  - `POST /api/v1/auth/logout`          (CSRF + optional all_devices)
"""

from __future__ import annotations

import logging
import re
import secrets
import time
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.identity_repository import IdentityRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_repository import TenantRepository
from app.adapters.db.web_session_models import WebSessionRecord
from app.adapters.db.web_session_repository import WebSessionRepository
from app.adapters.identity.jwks_client import JwksClient
from app.adapters.identity.oidc_token_client import WebOidcTokenClient
from app.adapters.identity.web_rate_limiter import (
    RedisWebAuthRateLimiter,
    WebAuthEndpoint,
    WebAuthRateLimiter,
)
from app.api.auth import (
    _require_identity_principal,
    build_audit_request_context,
    get_rate_limiter_for_request,
    is_https_request,
    request_origin_string,
)
from app.api.problems import ApiProblem
from app.application.identity import IdentityService
from app.application.web_sessions import WebSessionService
from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.hashing import (
    resolve_identity_hash_key,
    sha256_subject_audit_hash,
)
from app.domain.identity.web_session import (
    CSRF_HEADER_NAME,
    OIDC_TX_TTL_SECONDS,
    WEB_OIDC_TX_COOKIE_NAME,
    WEB_SESSION_COOKIE_NAME,
    OidcTxPayload,
    decode_and_verify_web_id_token,
    generate_pkce_pair,
    hash_launch_ticket_jti,
    mask_email,
    open_oidc_tx_cookie,
    parse_and_verify_d13_ticket,
    resolve_web_session_secrets,
    resolve_web_ticket_secrets,
    seal_oidc_tx_cookie,
    validate_csrf_origin,
    validate_return_to,
)
from app.domain.tenancy import AuthenticatedPrincipal
from app.settings import settings

router = APIRouter(tags=["auth_session"])
LOGGER = logging.getLogger(__name__)

_SHARED_WEB_JWKS_CACHE: dict[tuple[str, float, bool], JwksClient] = {}
_SHARED_WEB_TOKEN_CACHE: dict[tuple[str, str, bool, float, bool], WebOidcTokenClient] = {}
_SHARED_WEB_RATE_LIMITER: RedisWebAuthRateLimiter | None = None


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _raise_problem(exc: IdentityAuthError) -> ApiProblem:
    return ApiProblem(
        status=exc.status,
        code=exc.code,
        title=exc.title,
        detail=exc.detail,
        reason=exc.reason,
        headers=exc.headers,
    )


def get_web_jwks_client_for_app(app: object) -> JwksClient:
    override = getattr(getattr(app, "state", None), "web_jwks_client", None)
    if override is not None:
        return override  # type: ignore[no-any-return]
    jwks_uri = (settings.sage_web_oidc_jwks_uri or "").strip()
    cache_key = (
        jwks_uri,
        settings.sage_web_oidc_timeout_seconds,
        settings.sage_web_oidc_private_urls_allowed,
    )
    client = _SHARED_WEB_JWKS_CACHE.get(cache_key)
    if client is None:
        client = JwksClient(
            jwks_uri=jwks_uri,
            cache_ttl_seconds=300,
            timeout_seconds=settings.sage_web_oidc_timeout_seconds,
            allow_private_urls=settings.sage_web_oidc_private_urls_allowed,
        )
        _SHARED_WEB_JWKS_CACHE[cache_key] = client
    return client


def get_web_token_client_for_app(app: object) -> WebOidcTokenClient:
    override = getattr(getattr(app, "state", None), "web_oidc_token_client", None)
    if override is not None:
        return override  # type: ignore[no-any-return]
    token_endpoint = (settings.sage_web_oidc_token_endpoint or "").strip()
    client_id = (settings.sage_web_oidc_client_id or "").strip()
    public_client = settings.sage_web_oidc_public_client
    client_secret = (
        settings.sage_web_oidc_client_secret.get_secret_value()
        if settings.sage_web_oidc_client_secret is not None
        else None
    )
    cache_key = (
        token_endpoint,
        client_id,
        public_client,
        settings.sage_web_oidc_timeout_seconds,
        settings.sage_web_oidc_private_urls_allowed,
    )
    client = _SHARED_WEB_TOKEN_CACHE.get(cache_key)
    if client is None:
        client = WebOidcTokenClient(
            token_endpoint=token_endpoint,
            client_id=client_id,
            client_secret=client_secret,
            public_client=public_client,
            timeout_seconds=settings.sage_web_oidc_timeout_seconds,
            allow_private_urls=settings.sage_web_oidc_private_urls_allowed,
        )
        _SHARED_WEB_TOKEN_CACHE[cache_key] = client
    return client


def get_web_rate_limiter_for_request(request: Request) -> WebAuthRateLimiter:
    override = getattr(getattr(request.app, "state", None), "web_auth_rate_limiter", None)
    if override is not None:
        return override  # type: ignore[no-any-return]
    global _SHARED_WEB_RATE_LIMITER
    if _SHARED_WEB_RATE_LIMITER is None:
        _SHARED_WEB_RATE_LIMITER = RedisWebAuthRateLimiter(settings.redis_url)
    return _SHARED_WEB_RATE_LIMITER


def _web_session_service() -> WebSessionService:
    return WebSessionService(
        secrets_list=resolve_web_session_secrets(settings),
        idle_ttl_seconds=settings.web_session_idle_ttl_seconds,
        absolute_ttl_seconds=settings.web_session_absolute_ttl_seconds,
        max_concurrent=settings.web_session_max_concurrent,
    )


def _ensure_web_auth_configured() -> None:
    if not settings.sage_web_auth_enabled:
        raise ApiProblem(
            status=503,
            code="WEB_AUTH_DISABLED",
            title="Web sign-in disabled",
            detail="Web sign-in is disabled in this environment.",
        )
    required = (
        settings.sage_web_oidc_issuer,
        settings.sage_web_oidc_auth_endpoint,
        settings.sage_web_oidc_token_endpoint,
        settings.sage_web_oidc_jwks_uri,
        settings.sage_web_oidc_client_id,
        settings.sage_web_oidc_audience,
        settings.sage_web_oidc_redirect_uri,
    )
    if any(not (val and val.strip()) for val in required):
        raise ApiProblem(
            status=503,
            code="WEB_AUTH_DISABLED",
            title="Web sign-in unconfigured",
            detail="Web sign-in OIDC configuration is incomplete.",
        )


def _ensure_https(request: Request) -> None:
    if not is_https_request(request):
        raise ApiProblem(
            status=400,
            code="HTTPS_REQUIRED",
            title="HTTPS required",
            detail="Web authentication endpoints require HTTPS.",
        )


async def _enforce_rate_limit(
    request: Request,
    endpoint: WebAuthEndpoint,
) -> None:
    hash_key = resolve_identity_hash_key(settings)
    audit_ctx = build_audit_request_context(request, hash_key=hash_key)
    try:
        decision = await get_web_rate_limiter_for_request(request).check_and_consume(
            endpoint, audit_ctx.ip_hash
        )
    except Exception as exc:
        LOGGER.warning(
            "web auth rate limiter unavailable endpoint=%s error_type=%s",
            endpoint,
            type(exc).__name__,
        )
        raise ApiProblem(
            status=503,
            code="AUTH_RATE_LIMITER_UNAVAILABLE",
            title="Authentication service temporarily unavailable",
            detail="Authentication protection is temporarily unavailable. Please try again shortly.",
            headers={"Retry-After": "30"},
        ) from exc
    if not decision.allowed:
        raise ApiProblem(
            status=429,
            code="AUTH_RATE_LIMITED",
            title="Too many authentication requests",
            detail="Too many authentication attempts. Please try again later.",
            headers={"Retry-After": str(decision.retry_after_seconds or 60)},
        )


def _set_session_cookie(response: Response, raw_sid: str) -> None:
    response.set_cookie(
        key=WEB_SESSION_COOKIE_NAME,
        value=raw_sid,
        max_age=settings.web_session_absolute_ttl_seconds,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )


def _clear_cookie(response: Response, name: str) -> None:
    response.set_cookie(
        key=name,
        value="",
        max_age=0,
        expires=0,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


_AUTH_ERROR_CODE_RE = re.compile(r"[^a-z0-9_]+")


def _parse_accept_q(accept: str, target: str) -> float | None:
    for raw_part in accept.split(","):
        part = raw_part.strip().lower()
        if not part:
            continue
        segs = [s.strip() for s in part.split(";")]
        if segs[0] != target:
            continue
        q = 1.0
        for param in segs[1:]:
            if param.startswith("q="):
                try:
                    q = float(param[2:])
                except ValueError:
                    q = 0.0
        return q
    return None


def _is_browser_navigation_request(request: Request) -> bool:
    """Detect browser top-level navigation requests vs programmatic JSON API calls (F-ACC-012)."""
    if request.headers.get("sec-fetch-mode", "").strip().lower() == "navigate":
        return True
    if request.headers.get("sec-fetch-dest", "").strip().lower() == "document":
        return True
    accept = request.headers.get("accept", "")
    if not accept:
        return False
    html_q = _parse_accept_q(accept, "text/html")
    if html_q is None or html_q <= 0.0:
        return False
    json_q = _parse_accept_q(accept, "application/json")
    return json_q is None or html_q >= json_q


def _callback_error_response(
    request: Request,
    *,
    status: int,
    code: str,
    title: str,
    detail: str,
    headers: dict[str, str] | None = None,
) -> RedirectResponse:
    if _is_browser_navigation_request(request):
        safe_code = _AUTH_ERROR_CODE_RE.sub("_", code.strip().lower()).strip("_")
        if not safe_code:
            safe_code = "oidc_callback_failed"
        resp = RedirectResponse(
            url=f"/login?{urlencode({'auth_error': safe_code})}",
            status_code=302,
        )
        _no_store(resp)
        _clear_cookie(resp, WEB_OIDC_TX_COOKIE_NAME)
        return resp
    raise ApiProblem(
        status=status,
        code=code,
        title=title,
        detail=detail,
        headers=headers,
    )


async def _build_session_info(
    session: AsyncSession,
    record: WebSessionRecord,
) -> SessionInfoOutput:
    rows = await TenantRepository(session).list_active_memberships_with_tenants(
        record.user_id
    )
    tenants = [
        TenantSummary(
            tenant_id=str(tenant.id),
            name=tenant.name,
            kind=tenant.kind,
            role=membership.role,
        )
        for membership, tenant in rows
    ]
    active = next(
        (item for item in tenants if item.tenant_id == str(record.current_tenant_id)),
        None,
    )
    if active is None:
        raise ApiProblem(
            status=403,
            code="ACCOUNT_UNAVAILABLE",
            title="Workspace unavailable",
            detail="The active workspace is no longer accessible.",
        )
    return SessionInfoOutput(
        user_id=record.user_id,
        display_name=record.display_name,
        email_masked=record.email_masked,
        active_tenant=active,
        tenants=tenants,
        expires_at=_utc_iso(record.absolute_expires_at),
    )


class TenantSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    name: str
    kind: str
    role: str


class SessionInfoOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    display_name: str
    email_masked: str | None
    active_tenant: TenantSummary
    tenants: list[TenantSummary]
    expires_at: str


class TicketExchangeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket: str = Field(min_length=16)


class CsrfTokenOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    csrf_token: str
    header_name: str
    expires_at: str


class TenantSwitchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID


class LogoutInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    all_devices: bool = False


class LogoutOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logged_out: bool
    redirect_url: str | None


@router.get(
    "/api/v1/auth/login",
    status_code=302,
    response_class=RedirectResponse,
    responses={
        302: {
            "description": "Redirect to identity service authorization endpoint",
            "headers": {
                "Location": {
                    "description": "OIDC authorization endpoint URL with PKCE S256 parameters",
                    "schema": {"type": "string", "format": "uri"},
                }
            },
        },
        400: {"description": "HTTPS required or invalid return_to"},
        429: {"description": "Too many authentication requests"},
        503: {"description": "Web sign-in disabled or unconfigured"},
    },
)
async def start_web_login(
    request: Request,
    return_to: Annotated[str | None, Query(max_length=512)] = None,
) -> RedirectResponse:
    _ensure_web_auth_configured()
    _ensure_https(request)
    await _enforce_rate_limit(request, "login")
    try:
        safe_return_to = validate_return_to(return_to)
    except IdentityAuthError as exc:
        raise _raise_problem(exc) from exc

    session_secrets = resolve_web_session_secrets(settings)
    if not session_secrets:
        raise ApiProblem(
            status=503,
            code="WEB_AUTH_DISABLED",
            title="Web sign-in unconfigured",
            detail="Web session secret is not configured.",
        )

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier, code_challenge = generate_pkce_pair()
    tx_cookie = seal_oidc_tx_cookie(
        session_secrets[0],
        OidcTxPayload(
            state=state,
            nonce=nonce,
            code_verifier=code_verifier,
            return_to=safe_return_to,
            exp=int(time.time()) + OIDC_TX_TTL_SECONDS,
        ),
    )

    query = urlencode(
        {
            "response_type": "code",
            "client_id": (settings.sage_web_oidc_client_id or "").strip(),
            "redirect_uri": (settings.sage_web_oidc_redirect_uri or "").strip(),
            "scope": settings.sage_web_oidc_scopes.strip() or "openid profile email",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    auth_endpoint = (settings.sage_web_oidc_auth_endpoint or "").strip()
    sep = "&" if "?" in auth_endpoint else "?"
    resp = RedirectResponse(url=f"{auth_endpoint}{sep}{query}", status_code=302)
    _no_store(resp)
    resp.set_cookie(
        key=WEB_OIDC_TX_COOKIE_NAME,
        value=tx_cookie,
        max_age=OIDC_TX_TTL_SECONDS,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return resp


@router.get(
    "/api/v1/auth/callback",
    status_code=302,
    response_class=RedirectResponse,
    responses={
        302: {
            "description": "Login succeeded; session cookie rotated and issued",
            "headers": {
                "Location": {
                    "description": "Validated same-origin relative return_to path",
                    "schema": {"type": "string"},
                }
            },
        },
        400: {"description": "HTTPS required"},
        401: {"description": "State, nonce, code, or ID token verification failed"},
        429: {"description": "Too many authentication requests"},
        503: {"description": "Web sign-in disabled or upstream unavailable"},
    },
)
async def handle_web_login_callback(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    code: Annotated[str | None, Query(min_length=1)] = None,
    state: Annotated[str | None, Query(min_length=1)] = None,
) -> RedirectResponse:
    try:
        _ensure_web_auth_configured()
        _ensure_https(request)
        await _enforce_rate_limit(request, "callback")
    except ApiProblem as exc:
        return _callback_error_response(
            request,
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            headers=exc.headers,
        )

    if not code or not state:
        return _callback_error_response(
            request,
            status=401,
            code="OIDC_STATE_MISMATCH",
            title="Sign-in verification failed",
            detail="Missing authorization code or state.",
        )

    session_secrets = resolve_web_session_secrets(settings)
    tx_raw = request.cookies.get(WEB_OIDC_TX_COOKIE_NAME)
    tx = open_oidc_tx_cookie(session_secrets, tx_raw)
    if tx is None or not secrets.compare_digest(tx.state.encode("utf-8"), state.encode("utf-8")):
        return _callback_error_response(
            request,
            status=401,
            code="OIDC_STATE_MISMATCH",
            title="Sign-in verification failed",
            detail="Sign-in state expired or did not match. Please try signing in again.",
        )

    hash_key = resolve_identity_hash_key(settings)
    audit_ctx = build_audit_request_context(request, hash_key=hash_key)
    token_client = get_web_token_client_for_app(request.app)
    jwks_client = get_web_jwks_client_for_app(request.app)

    try:
        id_token = await token_client.exchange_code_for_id_token(
            code=code,
            redirect_uri=(settings.sage_web_oidc_redirect_uri or "").strip(),
            code_verifier=tx.code_verifier,
        )
        from app.domain.identity.jwt_verifier import preflight_parse_jwt

        preflight = preflight_parse_jwt(id_token)
        jwk = await jwks_client.get_jwk(preflight.kid)
        claims = decode_and_verify_web_id_token(
            id_token,
            jwk,
            expected_issuer=(settings.sage_web_oidc_issuer or "").strip(),
            expected_audience=(settings.sage_web_oidc_audience or "").strip(),
            expected_client_id=(settings.sage_web_oidc_client_id or "").strip(),
            expected_nonce=tx.nonce,
        )
    except IdentityAuthError as exc:
        async with session.begin():
            await IdentityRepository(session).append_audit_event(
                event_type="web.session.login_failed",
                issuer=(settings.sage_web_oidc_issuer or "web-oidc").strip(),
                sub_hash=sha256_subject_audit_hash("login_failed"),
                email_verified=False,
                account_id=None,
                ip_hash=audit_ctx.ip_hash,
                device_hash=audit_ctx.device_hash,
                ua_hash=audit_ctx.ua_hash,
                decision="refused",
                reason=exc.code[:64],
            )
        mapped_code = (
            exc.code
            if exc.code
            in {
                "OIDC_NONCE_MISMATCH",
                "OIDC_CODE_EXCHANGE_FAILED",
                "OIDC_UPSTREAM_UNAVAILABLE",
                "OIDC_TOKEN_INVALID",
            }
            else "OIDC_TOKEN_INVALID"
        )
        status = 503 if mapped_code == "OIDC_UPSTREAM_UNAVAILABLE" else 401
        return _callback_error_response(
            request,
            status=status,
            code=mapped_code,
            title=exc.title,
            detail=exc.detail,
        )

    identity_service = IdentityService(hash_key=hash_key)
    web_service = _web_session_service()
    rate_limiter = get_rate_limiter_for_request(request)

    try:
        async with session.begin():
            user_id, tenant_id, _did_write = (
                await identity_service.authenticate_web_oidc_claims(
                    session,
                    claims,
                    audit_ctx=audit_ctx,
                    rate_limiter=rate_limiter,
                )
            )
            created = await web_service.create_session(
                session,
                user_id=user_id,
                current_tenant_id=tenant_id,
                display_name=claims.display_name,
                email_masked=mask_email(claims.email) if claims.email_verified else None,
                auth_method="oidc_pkce",
                audit_ctx=audit_ctx,
            )
    except IdentityAuthError as exc:
        return _callback_error_response(
            request,
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            headers=exc.headers,
        )

    resp = RedirectResponse(url=tx.return_to, status_code=302)
    _no_store(resp)
    _set_session_cookie(resp, created.raw_session_id)
    _clear_cookie(resp, WEB_OIDC_TX_COOKIE_NAME)
    return resp


async def _require_exchange_preconditions(request: Request) -> None:
    if not settings.web_ticket_auth_enabled:
        raise ApiProblem(
            status=503,
            code="TICKET_AUTH_DISABLED",
            title="Launch ticket sign-in disabled",
            detail="One-time ticket exchange is disabled on this environment.",
        )
    _ensure_https(request)
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise ApiProblem(
            status=415,
            code="TICKET_CONTENT_TYPE_INVALID",
            title="Unsupported media type",
            detail="Content-Type must be application/json.",
        )


@router.post("/api/v1/auth/exchange", response_model=SessionInfoOutput)
async def exchange_launch_ticket(
    payload: TicketExchangeInput,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    _pre: Annotated[None, Depends(_require_exchange_preconditions)],
) -> SessionInfoOutput:
    del _pre
    try:
        validate_csrf_origin(
            origin=request.headers.get("origin"),
            sec_fetch_site=request.headers.get("sec-fetch-site"),
            allowed_origins=settings.parsed_web_allowed_origins(),
            request_origin=request_origin_string(request),
            require_explicit_origins=settings.environment == "production",
        )
    except IdentityAuthError as exc:
        raise _raise_problem(exc) from exc

    await _enforce_rate_limit(request, "exchange")

    ticket_secrets = resolve_web_ticket_secrets(settings)
    try:
        ticket = parse_and_verify_d13_ticket(
            payload.ticket,
            secrets_list=ticket_secrets,
            expected_issuer=settings.web_ticket_issuer.strip(),
            expected_audience=settings.web_ticket_audience.strip(),
            max_ttl_seconds=settings.web_ticket_max_ttl_seconds,
        )
    except IdentityAuthError as exc:
        raise _raise_problem(exc) from exc

    hash_key = resolve_identity_hash_key(settings)
    audit_ctx = build_audit_request_context(request, hash_key=hash_key)
    identity_service = IdentityService(hash_key=hash_key)
    web_service = _web_session_service()
    rate_limiter = get_rate_limiter_for_request(request)
    jti_hash = hash_launch_ticket_jti(
        ticket_secrets[0],
        issuer=ticket.issuer,
        audience=ticket.audience,
        jti=ticket.jti,
    )
    now = datetime.now(UTC)
    ticket_exp_dt = datetime.fromtimestamp(ticket.exp, tz=UTC)

    try:
        async with session.begin():
            user_id, tenant_id, _did_write = (
                await identity_service.resolve_or_provision_launch_ticket_identity(
                    session,
                    ticket,
                    audit_ctx=audit_ctx,
                    rate_limiter=rate_limiter,
                )
            )
            try:
                async with session.begin_nested():
                    await WebSessionRepository(session).record_ticket_redemption(
                        issuer=ticket.issuer,
                        audience=ticket.audience,
                        jti_hash=jti_hash,
                        user_id=user_id,
                        tenant_id=tenant_id,
                        ticket_expires_at=ticket_exp_dt,
                        redeemed_at=now,
                    )
            except IntegrityError as exc:
                raise IdentityAuthError(
                    status=401,
                    code="TICKET_ALREADY_USED",
                    title="Launch ticket already used",
                    detail="This one-time launch ticket has already been redeemed.",
                ) from exc

            created = await web_service.create_session(
                session,
                user_id=user_id,
                current_tenant_id=tenant_id,
                display_name=ticket.acct_name or "Sage Member",
                email_masked=None,
                auth_method="launch_ticket",
                audit_ctx=audit_ctx,
                now=now,
            )
            info = await _build_session_info(session, created.record)
    except IdentityAuthError as exc:
        raise _raise_problem(exc) from exc

    _no_store(response)
    _set_session_cookie(response, created.raw_session_id)
    return info


@router.get("/api/v1/auth/csrf", response_model=CsrfTokenOutput)
async def get_csrf_token(
    request: Request,
    response: Response,
    principal: Annotated[AuthenticatedPrincipal, Depends(_require_identity_principal)],
) -> CsrfTokenOutput:
    del principal
    record: WebSessionRecord | None = getattr(request.state, "web_session_record", None)
    if record is None:
        raise ApiProblem(
            status=401,
            code="WEB_SESSION_REQUIRED",
            title="Authentication required",
            detail="Please sign in to continue.",
        )
    token = _web_session_service().get_csrf_token_for_session(record)
    _no_store(response)
    return CsrfTokenOutput(
        csrf_token=token,
        header_name=CSRF_HEADER_NAME,
        expires_at=_utc_iso(record.idle_expires_at),
    )


@router.get("/api/v1/auth/session", response_model=SessionInfoOutput)
async def get_web_session(
    request: Request,
    response: Response,
    principal: Annotated[AuthenticatedPrincipal, Depends(_require_identity_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SessionInfoOutput:
    del principal
    record: WebSessionRecord | None = getattr(request.state, "web_session_record", None)
    if record is None:
        raise ApiProblem(
            status=401,
            code="WEB_SESSION_REQUIRED",
            title="Authentication required",
            detail="Please sign in to continue.",
        )
    info = await _build_session_info(session, record)
    if session.in_transaction():
        await session.rollback()
    _no_store(response)
    return info


@router.post("/api/v1/auth/tenants/switch", response_model=SessionInfoOutput)
async def switch_active_tenant(
    payload: TenantSwitchInput,
    request: Request,
    response: Response,
    principal: Annotated[AuthenticatedPrincipal, Depends(_require_identity_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SessionInfoOutput:
    del principal
    record: WebSessionRecord | None = getattr(request.state, "web_session_record", None)
    if record is None:
        raise ApiProblem(
            status=401,
            code="WEB_SESSION_REQUIRED",
            title="Authentication required",
            detail="Please sign in to continue.",
        )
    hash_key = resolve_identity_hash_key(settings)
    audit_ctx = build_audit_request_context(request, hash_key=hash_key)
    try:
        async with session.begin():
            rotated = await _web_session_service().switch_tenant_and_rotate(
                session,
                current_session=record,
                target_tenant_id=payload.tenant_id,
                audit_ctx=audit_ctx,
            )
            info = await _build_session_info(session, rotated.record)
    except IdentityAuthError as exc:
        raise _raise_problem(exc) from exc

    _no_store(response)
    _set_session_cookie(response, rotated.raw_session_id)
    return info


@router.post("/api/v1/auth/logout", response_model=LogoutOutput)
async def web_logout(
    request: Request,
    response: Response,
    principal: Annotated[AuthenticatedPrincipal, Depends(_require_identity_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    payload: Annotated[LogoutInput | None, Body()] = None,
) -> LogoutOutput:
    del principal
    record: WebSessionRecord | None = getattr(request.state, "web_session_record", None)
    if record is None:
        raise ApiProblem(
            status=401,
            code="WEB_SESSION_REQUIRED",
            title="Authentication required",
            detail="Please sign in to continue.",
        )
    all_devices = payload.all_devices if payload is not None else False
    hash_key = resolve_identity_hash_key(settings)
    audit_ctx = build_audit_request_context(request, hash_key=hash_key)
    async with session.begin():
        await _web_session_service().logout(
            session,
            current_session=record,
            all_devices=all_devices,
            audit_ctx=audit_ctx,
        )
    _no_store(response)
    _clear_cookie(response, WEB_SESSION_COOKIE_NAME)
    end_session = (settings.sage_web_oidc_end_session_endpoint or "").strip() or None
    return LogoutOutput(logged_out=True, redirect_url=end_session)
