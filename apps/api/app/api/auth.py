"""Default-deny access guard and short-lived resource-ticket cookies.

M1 emergency guardrail (TODO-P0-01 / SEC-001 / PROD-008 / SUP-004).
M2 will replace the X-Access-Token verifier inside AccessGuardMiddleware with
OIDC JWT Bearer verification while retaining the middleware skeleton, health
exemptions, production docs lockdown, and resource-ticket cookie mechanism.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, SecretStr
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.problems import ApiProblem, problem_response
from app.settings import Settings, settings

ACCESS_TOKEN_HEADER = "X-Access-Token"
RESOURCE_TICKET_COOKIE_PREFIX = "sv_rt_"
_TICKET_KEY_DOMAIN = b"sv-agent:resource-ticket:v1"
_TICKET_VERSION = "v1"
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


def validate_startup_security(cfg: Settings) -> None:
    """Fail fast in production if required secrets are absent, blank, or dev defaults."""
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
    now: int | None = None,
    ttl_seconds: int | None = None,
) -> tuple[str, int]:
    """Mint a stateless HMAC-SHA256 ticket bound to one canonical resource path."""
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
    payload = f"{_TICKET_VERSION}.{exp}.{nonce}.{_path_digest(canonical_path)}"
    signature = _sign_ticket_payload(signing_keys[0], payload)
    return f"{payload}.{signature}", ttl


def verify_resource_ticket(
    ticket: str,
    *,
    expected_path: str,
    now: int | None = None,
) -> Literal["ok", "expired", "scope_mismatch", "invalid"]:
    """Verify signature, expiration, and path binding in constant time."""
    signing_keys = _ticket_signing_keys(settings.access_token, settings.access_token_previous)
    if not signing_keys or not ticket:
        return "invalid"
    parts = ticket.split(".")
    if len(parts) != 5:
        return "invalid"
    version, exp_raw, nonce, signed_path_digest, signature = parts
    if version != _TICKET_VERSION or not nonce or len(signed_path_digest) != _MIN_HEX_DIGEST_LEN:
        return "invalid"
    try:
        exp = int(exp_raw)
    except ValueError:
        return "invalid"

    payload = f"{version}.{exp_raw}.{nonce}.{signed_path_digest}"
    sig_bytes = signature.encode("utf-8")
    sig_valid = False
    for key in signing_keys:
        expected_sig = _sign_ticket_payload(key, payload).encode("utf-8")
        slot_ok = hmac.compare_digest(sig_bytes, expected_sig)
        sig_valid = sig_valid or slot_ok
    if not sig_valid:
        return "invalid"

    current_ts = int(time.time()) if now is None else now
    if exp < current_ts:
        return "expired"

    expected_digest = _path_digest(expected_path)
    if not hmac.compare_digest(signed_path_digest.encode("utf-8"), expected_digest.encode("utf-8")):
        return "scope_mismatch"
    return "ok"


def _has_any_signed_ticket_cookie(request: Request) -> bool:
    for name, value in request.cookies.items():
        if not name.startswith(RESOURCE_TICKET_COOKIE_PREFIX):
            continue
        result = verify_resource_ticket(value, expected_path=request.url.path)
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
    canonical_path = _normalize_resource_path(payload.resource_path)
    if canonical_path is None:
        raise ApiProblem(
            status=400,
            code="RESOURCE_TICKET_PATH_NOT_ALLOWED",
            title="Resource path not allowed",
            detail="The requested path is not eligible for a media resource ticket.",
        )
    ticket, ttl = mint_resource_ticket(canonical_path)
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
        if constant_time_token_matches(
            presented,
            settings.access_token,
            settings.access_token_previous,
        ):
            await self._app(scope, receive, send)
            return

        if method in {"GET", "HEAD"} and is_ticket_eligible_resource_path(path):
            canonical = _normalize_resource_path(path)
            if canonical is not None:
                ticket = request.cookies.get(resource_ticket_cookie_name(canonical))
                if ticket is not None:
                    outcome = verify_resource_ticket(ticket, expected_path=canonical)
                    if outcome == "ok":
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
