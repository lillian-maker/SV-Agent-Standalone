"""Desktop Bearer v1.2 access guard, scope registry, and v3 resource tickets.

Default-deny identity architecture (M2-3 / TODO-P0-01):
- Primary path: OIDC JWT Bearer via `Authorization: Bearer <jwt>` verified with
  PyJWT (RS256/384/512, ES256/384/512) and SSRF-guarded JWKS cache.
- Every non-exempt route must declare one of the three Desktop scopes:
  `desktop.commerce.read`, `desktop.store`, or `desktop.governance.write`.
  Undeclared routes (including dynamically mounted probe routes) fail closed
  with `403 desktop-token-scope-denied`.
- M1 `X-Access-Token` break-glass is OFF by default
  (`REM_BREAK_GLASS_ACCESS_ENABLED=false`) and emits an immutable
  `identity_audit_events` record on every use when explicitly enabled.
- Browser-loaded media/export routes use v3 HMAC-SHA256 cookies signed by
  `REM_RESOURCE_TICKET_SECRET`, bound to `(tenant_id, user_id, jti, path_digest)`,
  and checked against live revocations and permanent deletion tombstones.
  Legacy v1 and v2 tickets are unconditionally rejected.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.routing import Match
from starlette.types import ASGIApp, Receive, Scope, Send

from app.adapters.db.identity_repository import IdentityRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_repository import TenantRepository
from app.adapters.identity.jwks_client import JwksClient
from app.adapters.identity.rate_limiter import (
    ProvisioningRateLimiter,
    RedisProvisioningRateLimiter,
)
from app.api.problems import ApiProblem, problem_response
from app.application.identity import IdentityService
from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.hashing import (
    hash_device,
    hash_ip,
    hash_user_agent,
    resolve_identity_hash_key,
    sha256_subject_audit_hash,
)
from app.domain.identity.jwt_verifier import (
    decode_and_verify_bearer_jwt,
    preflight_parse_jwt,
)
from app.domain.identity.models import (
    AccountContextPolicy,
    AuditRequestContext,
    DesktopScope,
    VerifiedBearerClaims,
)
from app.domain.identity.version_policy import validate_client_version_headers
from app.domain.identity.web_session import (
    CSRF_HEADER_NAME,
    FORBIDDEN_TICKET_AUDIENCES,
    MIN_WEB_SECRET_BYTES,
    WEB_SESSION_COOKIE_NAME,
    normalize_origin,
    resolve_web_session_secrets,
    resolve_web_ticket_secrets,
    validate_csrf_origin,
)
from app.domain.tenancy import AuthenticatedPrincipal
from app.settings import Settings, settings

AuthChannel = Literal["web_session", "desktop_bearer"]
_DESKTOP_ONLY: frozenset[AuthChannel] = frozenset({"desktop_bearer"})
_WEB_ONLY: frozenset[AuthChannel] = frozenset({"web_session"})
_BOTH_CHANNELS: frozenset[AuthChannel] = frozenset({"web_session", "desktop_bearer"})
_MUTATING_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})

LOGGER = logging.getLogger("uvicorn.error")

ACCESS_TOKEN_HEADER = "X-Access-Token"
BILLING_ACCOUNT_HEADER = "X-Billing-Account"
DESKTOP_VERSION_HEADER = "X-Sage-Desktop-Version"
CONTRACT_EPOCH_HEADER = "X-Sage-Contract-Epoch"
DEVICE_FINGERPRINT_HEADER = "X-Device-Fingerprint"

DESKTOP_ALIAS_PREFIX = "/api/desktop"
DESKTOP_V1_PREFIX = "/api/desktop/v1/"
DESKTOP_V1_PREFIX_BYTES = b"/api/desktop/v1/"
CANONICAL_V1_PREFIX = "/api/v1/"
CANONICAL_V1_PREFIX_BYTES = b"/api/v1/"
_FORBIDDEN_RAW_SUBSTRINGS = (b"//", b"\\", b"\x00", b"%2f", b"%5c", b"%2e", b"%00")

RESOURCE_TICKET_COOKIE_PREFIX = "sv_rt_"
_TICKET_KEY_DOMAIN = b"sv-agent:resource-ticket:v3"
_TICKET_VERSION = "v3"
_BREAK_GLASS_AUTH_SOURCE = "access_token_map"
_MIN_HEX_DIGEST_LEN = 64
_EPHEMERAL_DEV_TICKET_SECRET: bytes = secrets.token_bytes(32)

_GOVERNANCE_ROLES: frozenset[str] = frozenset({"owner", "billing_admin"})

EXEMPT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/health/live"),
        ("HEAD", "/health/live"),
        ("GET", "/health/ready"),
        ("HEAD", "/health/ready"),
    }
)

PUBLIC_OAUTH_METADATA_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/.well-known/oauth-protected-resource"),
        ("HEAD", "/.well-known/oauth-protected-resource"),
        ("GET", "/.well-known/oauth-protected-resource/{subpath:path}"),
        ("HEAD", "/.well-known/oauth-protected-resource/{subpath:path}"),
    }
)

MCP_SELF_GUARDED_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/mcp/v1"),
        ("POST", "/mcp/v1/"),
        ("GET", "/mcp/v1/deliverables/{download_token}"),
        ("OPTIONS", "/mcp/v1"),
        ("OPTIONS", "/mcp/v1/"),
    }
)

METRICS_SELF_GUARDED_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/metrics"),
        ("HEAD", "/metrics"),
    }
)

UPLOAD_SIGNATURE_SELF_GUARDED_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("PUT", "/api/v1/uploads/{upload_id}/content"),
    }
)

WEB_PUBLIC_AUTH_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/v1/auth/login"),
        ("HEAD", "/api/v1/auth/login"),
        ("GET", "/api/v1/auth/callback"),
        ("HEAD", "/api/v1/auth/callback"),
        ("POST", "/api/v1/auth/exchange"),
    }
)


_TRUSTED_PROXY_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def is_https_request(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    if settings.trusted_proxy_hops <= 0:
        return False
    client = request.client
    if client is not None and client.host:
        try:
            peer_ip = ipaddress.ip_address(client.host)
        except ValueError:
            # Non-IP synthetic host (e.g. ASGI testclient) is allowed under tests.
            pass
        else:
            if not any(peer_ip in net for net in _TRUSTED_PROXY_NETWORKS):
                return False
    raw_proto = request.headers.get("x-forwarded-proto", "")
    parts = [p.strip().lower() for p in raw_proto.split(",") if p.strip()]
    if not parts:
        return False
    # Rightmost hop is written by the trusted reverse proxy closest to the API.
    return parts[-1] == "https"


def request_origin_string(request: Request) -> str:
    scheme = "https" if is_https_request(request) else request.url.scheme
    host = request.headers.get("host", "").strip()
    if host:
        return f"{scheme}://{host}"
    return f"{scheme}://{request.url.netloc}"


def is_public_oauth_metadata_route(method: str, path: str) -> bool:
    return method in {"GET", "HEAD"} and (
        path == "/.well-known/oauth-protected-resource"
        or path.startswith("/.well-known/oauth-protected-resource/")
    )

PRODUCTION_DISABLED_DOCS_PATHS: frozenset[str] = frozenset(
    {
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
        "/openapi.json",
    }
)

_TICKET_RESOURCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/api/v1/scripts/[0-9a-fA-F-]+/versions/[0-9a-fA-F-]+/export$"),
    re.compile(r"^/api/v1/video-projects/[0-9a-fA-F-]+/artifact$"),
    re.compile(r"^/api/v1/video-projects/[0-9a-fA-F-]+/review/bundle$"),
    re.compile(r"^/api/v1/video-projects/[0-9a-fA-F-]+/review/sagepack$"),
    re.compile(r"^/api/v1/video-projects/[0-9a-fA-F-]+/delivery-bundle$"),
    re.compile(r"^/api/v1/video-projects/[0-9a-fA-F-]+/assets/[0-9a-fA-F-]+/file$"),
    re.compile(r"^/api/v1/media-assets/[0-9a-fA-F-]+/file$"),
    re.compile(r"^/api/v1/uploads/[0-9a-fA-F-]+/file$"),
    re.compile(r"^/api/v1/video-projects/motion-references/(?!\.)[^/\\?#]+$"),
    re.compile(r"^/api/v1/video-generations/[0-9a-fA-F-]+/artifact$"),
)


@dataclass(frozen=True, slots=True)
class RouteAuthPolicy:
    scope: DesktopScope | None
    account_policy: AccountContextPolicy
    allowed_channels: frozenset[AuthChannel] = _DESKTOP_ONLY
    require_governance_role: bool = False
    # Optional channel-specific override for web sessions (Q3-A).
    # None inherits `require_governance_role`.
    web_require_governance_role: bool | None = None
    # Allow v3 resource-ticket cookie reads on web-only file endpoints (e.g. verified uploads).
    allow_resource_ticket: bool = False


# Complete declarative scope, channel & account-context policy map.
# Web exposure (B1 18 ops + B3 34 ops = 52 contract ops):
# - B1: 3 public web auth routes + 4 web-only session routes + 11 _BOTH_CHANNELS routes
# - B3: 32 web-only Studio/SSE/upload routes + 1 self-guarded PUT /uploads/{id}/content
#   + 1 existing GET /video-projects/{id}/artifact opened to _BOTH_CHANNELS
# Any route missing from this registry fails closed with 403 desktop-token-scope-denied.
ROUTE_AUTH_POLICIES: dict[tuple[str, str], RouteAuthPolicy] = {
    # --- Web session lifecycle (4 web-only routes, B1 / ADR 0018) ---
    ("GET", "/api/v1/auth/csrf"): RouteAuthPolicy(
        None, "identity_only_no_account_header", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/auth/session"): RouteAuthPolicy(
        None, "identity_only_no_account_header", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/auth/tenants/switch"): RouteAuthPolicy(
        None, "identity_only_no_account_header", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/auth/logout"): RouteAuthPolicy(
        None, "identity_only_no_account_header", allowed_channels=_WEB_ONLY
    ),
    # --- Studio Web API, SSE & Direct Uploads (32 web-only routes, B3 / ADR 0021) ---
    ("POST", "/api/v1/studio/intents"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/studio/storyboard-generations"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/storyboard-generations/{job_id}"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/products"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/studio/products"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/products/{product_id}"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/products/{product_id}/facts/batch-status"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/video-projects"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/studio/video-projects"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/video-projects/{project_id}"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/cancel"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/archive"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/unarchive"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/budget-override"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/video-projects/{project_id}/shots"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/shots"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("PUT", "/api/v1/video-projects/{project_id}/shots/order"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/shots/generate-all"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("PATCH", "/api/v1/video-projects/{project_id}/shots/{shot_id}"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("DELETE", "/api/v1/video-projects/{project_id}/shots/{shot_id}"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/shots/{shot_id}/generate"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/shots/{shot_id}/regenerate"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/shots/{shot_id}/cancel"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/video-projects/{project_id}/shots/{shot_id}/versions"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    (
        "GET",
        "/api/v1/video-projects/{project_id}/shots/{shot_id}/versions/{version_number}/media/{media_kind}",
    ): RouteAuthPolicy(None, "required_fail_closed", allowed_channels=_WEB_ONLY),
    ("POST", "/api/v1/video-projects/{project_id}/gates/{gate_key}"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/video-projects/{project_id}/assemble"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/video-projects/{project_id}/events/stream"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/media-assets"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/media-assets/{asset_id}"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/studio/media-assets/{asset_id}/reuse"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/uploads"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/uploads/{upload_id}/file"): RouteAuthPolicy(
        None,
        "required_fail_closed",
        allowed_channels=_WEB_ONLY,
        allow_resource_ticket=True,
    ),
    ("POST", "/api/v1/uploads/{upload_id}/complete"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/credits/estimate"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/metadata"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    # --- Studio B8 Batch Variants, Aspect Derivation & Quotas (9 web-only routes, ADR 0028) ---
    ("POST", "/api/v1/studio/batches/estimate"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/batches"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/studio/batches"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/batches/{batch_id}"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/studio/batches/{batch_id}/cancel"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/studio/batches/{batch_id}/resume"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/batches/{batch_id}/events/stream"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/studio/video-projects/{project_id}/derive-aspect-ratios"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/studio/quotas"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    # --- Studio B9 Avatar & Multilingual Dubbing (5 web-only routes, ADR 0029) ---
    ("GET", "/api/v1/studio/talent-assets"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/products/{product_id}/fact-translations"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/products/{product_id}/fact-translations/generate"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    (
        "POST",
        "/api/v1/products/{product_id}/fact-translations/{translation_id}/confirm",
    ): RouteAuthPolicy(None, "required_fail_closed", allowed_channels=_WEB_ONLY),
    ("POST", "/api/v1/studio/video-projects/{project_id}/derive-locales"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("PUT", "/api/v1/studio/video-projects/{project_id}/ai-disclosure"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    # --- Seller-facing Credits API (3 web-only routes, B4 / AD-6) ---
    ("GET", "/api/v1/credits/balance"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/credits/projects-usage"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/credits/ledger"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    # --- Viral replication runtime (B7 / AD-10, 7 web-only routes) ---
    ("POST", "/api/v1/viral-replications"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/viral-replications"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("GET", "/api/v1/viral-replications/{job_id}"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/viral-replications/{job_id}/decompose"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/viral-replications/{job_id}/contract/freeze"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/viral-replications/{job_id}/adapt"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    ("POST", "/api/v1/viral-replications/{job_id}/create-project"): RouteAuthPolicy(
        None, "required_fail_closed", allowed_channels=_WEB_ONLY
    ),
    # --- Auth lifecycle (4 desktop + resource-tickets both) ---
    ("GET", "/api/v1/auth/me"): RouteAuthPolicy(
        "desktop.commerce.read", "identity_only_no_account_header"
    ),
    ("GET", "/api/v1/auth/accounts"): RouteAuthPolicy(
        "desktop.store", "bootstrap_discovery_no_header"
    ),
    ("POST", "/api/v1/auth/sessions/revoke"): RouteAuthPolicy(
        "desktop.governance.write", "identity_only_no_account_header"
    ),
    ("POST", "/api/v1/auth/account/delete"): RouteAuthPolicy(
        "desktop.governance.write", "identity_only_no_account_header"
    ),
    ("POST", "/api/v1/auth/resource-tickets"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    # --- desktop.commerce.read (38 existing GET business routes) ---
    ("GET", "/api/v1/billing/summary"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/billing/projects-usage"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/billing/ledger/reconciliation"): RouteAuthPolicy(
        "desktop.commerce.read",
        "required_fail_closed",
        require_governance_role=True,
    ),
    ("POST", "/api/v1/diagnostics/bundle"): RouteAuthPolicy(
        "desktop.commerce.read",
        "required_fail_closed",
        require_governance_role=True,
    ),
    ("GET", "/api/v1/creative-patterns"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/jobs/{job_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("GET", "/api/v1/jobs/{job_id}/events"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/product-imports/{job_id}/attempts"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/products"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/products/{product_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/products/{product_id}/snapshots"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/scripts/{script_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/scripts/{script_id}/compare"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/scripts/{script_id}/creative-comparison"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/scripts/{script_id}/versions"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/scripts/{script_id}/versions/{version_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/scripts/{script_id}/versions/{version_id}/export"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    (
        "GET",
        "/api/v1/scripts/{script_id}/versions/{version_id}/storyboard-preflight",
    ): RouteAuthPolicy("desktop.commerce.read", "required_fail_closed"),
    ("GET", "/api/v1/settings/providers"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/settings/providers/tencent_mps/voices"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/storyboards/{storyboard_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("GET", "/api/v1/storyboards/{storyboard_id}/approval"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("GET", "/api/v1/storyboards/{storyboard_id}/preview"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/tasks"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/tasks/{task_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/tasks/{task_id}/artifacts"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/governance/signoffs"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/governance/signoffs/{signoff_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("POST", "/api/v1/embed/claims"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("POST", "/api/v1/embed/claims/{matter_ref}/resolve"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/tasks/{task_id}/matter-replay"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/tasks/{task_id}/replay"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-generations"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-generations/{generation_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-generations/{generation_id}/artifact"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/motion-references/presets"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/motion-references/{filename}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/{project_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/{project_id}/artifact"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("GET", "/api/v1/video-projects/{project_id}/assets/{asset_id}/file"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/{project_id}/budget"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/{project_id}/ledger"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/{project_id}/receipts"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/{project_id}/reconciliations"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/{project_id}/review"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("GET", "/api/v1/video-projects/{project_id}/review/bundle"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/{project_id}/review/sagepack"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/video-projects/{project_id}/delivery-envelope"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("GET", "/api/v1/video-projects/{project_id}/delivery-bundle"): RouteAuthPolicy(
        "desktop.commerce.read",
        "required_fail_closed",
        allowed_channels=_BOTH_CHANNELS,
        allow_resource_ticket=True,
    ),
    ("GET", "/api/v1/video-scenes"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    # --- desktop.store (15 existing business write routes) ---
    ("POST", "/api/v1/product-imports"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("POST", "/api/v1/products"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/products/{product_id}/facts"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("PATCH", "/api/v1/products/{product_id}/facts/{fact_id}"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("POST", "/api/v1/products/{product_id}/promotion-facts"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/products/{product_id}/script-generations"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/scripts/{script_id}/versions/{version_id}/derive"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    (
        "POST",
        "/api/v1/scripts/{script_id}/versions/{version_id}/storyboards",
    ): RouteAuthPolicy("desktop.store", "required_fail_closed"),
    ("POST", "/api/v1/video-generations"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/video-projects"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/video-projects/motion-references"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/video-projects/motion-references/presets"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    (
        "DELETE",
        "/api/v1/video-projects/motion-references/presets/{preset_key}",
    ): RouteAuthPolicy("desktop.store", "required_fail_closed"),
    ("POST", "/api/v1/video-projects/{project_id}/assets"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("PATCH", "/api/v1/video-projects/{project_id}/brief"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/video-projects/{project_id}/duplicate"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("GET", "/api/v1/media-assets"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/media-assets/products"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("GET", "/api/v1/media-assets/{asset_id}"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed"
    ),
    ("GET", "/api/v1/media-assets/{asset_id}/file"): RouteAuthPolicy(
        "desktop.commerce.read", "required_fail_closed", allowed_channels=_BOTH_CHANNELS
    ),
    ("PATCH", "/api/v1/media-assets/{asset_id}"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/media-assets/{asset_id}/archive"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/media-assets/{asset_id}/unarchive"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    ("POST", "/api/v1/video-projects/{project_id}/run-next"): RouteAuthPolicy(
        "desktop.store", "required_fail_closed"
    ),
    # --- desktop.governance.write (10 existing high-privilege write routes) ---
    ("POST", "/api/v1/governance/signoffs"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
    ("PUT", "/api/v1/governance/tenants/quotas"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
    ("DELETE", "/api/v1/settings/providers/{provider_key}"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
    ("PUT", "/api/v1/settings/providers/{provider_key}"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
    ("POST", "/api/v1/settings/providers/{provider_key}/test"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
    ("POST", "/api/v1/storyboards/{storyboard_id}/approval-events"): RouteAuthPolicy(
        "desktop.governance.write",
        "required_fail_closed",
        allowed_channels=_BOTH_CHANNELS,
        require_governance_role=True,
        web_require_governance_role=False,
    ),
    ("POST", "/api/v1/video-projects/{project_id}/approve"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
    ("POST", "/api/v1/video-projects/{project_id}/reconciliations"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
    ("POST", "/api/v1/video-projects/{project_id}/retry-failed"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
    ("POST", "/api/v1/video-projects/{project_id}/review"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
    ("POST", "/api/v1/video-projects/{project_id}/skip"): RouteAuthPolicy(
        "desktop.governance.write", "required_fail_closed", require_governance_role=True
    ),
}

router = APIRouter(tags=["auth"])

_SHARED_JWKS_CACHE: dict[tuple[str, int, float, bool], JwksClient] = {}
_SHARED_RATE_LIMITER: RedisProvisioningRateLimiter | None = None


def get_jwks_client_for_app(app: object) -> JwksClient:
    override = getattr(getattr(app, "state", None), "jwks_client", None)
    if override is not None:
        return override  # type: ignore[no-any-return]
    jwks_uri = (settings.sage_desktop_oidc_jwks_uri or "").strip()
    cache_key = (
        jwks_uri,
        settings.sage_desktop_jwks_cache_ttl_seconds,
        settings.sage_desktop_jwks_timeout_seconds,
        settings.sage_jwks_private_urls_allowed,
    )
    client = _SHARED_JWKS_CACHE.get(cache_key)
    if client is None:
        client = JwksClient(
            jwks_uri=jwks_uri,
            cache_ttl_seconds=settings.sage_desktop_jwks_cache_ttl_seconds,
            timeout_seconds=settings.sage_desktop_jwks_timeout_seconds,
            allow_private_urls=settings.sage_jwks_private_urls_allowed,
        )
        _SHARED_JWKS_CACHE[cache_key] = client
    return client


def get_rate_limiter_for_request(request: Request) -> ProvisioningRateLimiter:
    override = getattr(getattr(request.app, "state", None), "provisioning_rate_limiter", None)
    if override is not None:
        return override  # type: ignore[no-any-return]
    global _SHARED_RATE_LIMITER
    if _SHARED_RATE_LIMITER is None:
        _SHARED_RATE_LIMITER = RedisProvisioningRateLimiter(settings.redis_url)
    return _SHARED_RATE_LIMITER


def extract_client_ip(
    request: Request,
    *,
    trusted_proxy_hops: int | None = None,
) -> str:
    hops = settings.trusted_proxy_hops if trusted_proxy_hops is None else trusted_proxy_hops
    peer_ip = request.client.host if request.client and request.client.host else "unknown"
    if hops <= 0:
        return peer_ip
    parts: list[str] = []
    for header_val in request.headers.getlist("x-forwarded-for"):
        for item in header_val.split(","):
            cleaned = item.strip()
            if cleaned:
                parts.append(cleaned)
    if not parts:
        return peer_ip
    return parts[max(0, len(parts) - hops)]


def build_audit_request_context(request: Request, *, hash_key: bytes) -> AuditRequestContext:
    client_ip = extract_client_ip(request)
    device_fp = request.headers.get(DEVICE_FINGERPRINT_HEADER.lower(), "") or "unknown"
    user_agent = request.headers.get("user-agent", "") or "unknown"
    return AuditRequestContext(
        ip_hash=hash_ip(hash_key, client_ip),
        device_hash=hash_device(hash_key, device_fp),
        ua_hash=hash_user_agent(hash_key, user_agent),
    )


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
    if not expected_values or provided is None or not provided.strip():
        return False
    provided_bytes = provided.encode("utf-8")
    matched = False
    for expected in expected_values:
        slot_match = hmac.compare_digest(provided_bytes, expected.encode("utf-8"))
        matched = matched or slot_match
    return matched


def match_access_token_to_tenant(
    provided: str | None,
    cfg: Settings,
) -> tuple[bool, UUID | None]:
    """Match a break-glass X-Access-Token to its explicit tenant UUID."""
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


def _validate_production_jwks_uri(jwks_uri: str) -> None:
    parsed = urlsplit(jwks_uri.strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise RuntimeError(
            "Production startup blocked: REM_SAGE_DESKTOP_OIDC_JWKS_URI must use https://."
        )
    hostname = parsed.hostname.lower().rstrip(".")
    if hostname == "dev-oidc" or hostname.endswith(".dev-oidc"):
        raise RuntimeError(
            "Production startup blocked: REM_SAGE_DESKTOP_OIDC_JWKS_URI must not point to dev-oidc."
        )


def validate_startup_security(cfg: Settings) -> None:
    """Fail fast in production if required OIDC/ticket/hash secrets or break-glass vars are missing."""
    # Wave-4 live charge protection lock applies in ALL environments (D-87.3 / DEC-M3-02).
    if cfg.store_workflow_live_charge_enabled:
        raise RuntimeError(
            "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED is locked (Wave-4 guard) "
            "and must remain false until formal store-official activation."
        )
    if cfg.environment != "production":
        return

    missing: list[str] = []
    if not _non_blank_secrets(cfg.credential_encryption_key):
        missing.append("REM_CREDENTIAL_ENCRYPTION_KEY")
    if not _non_blank_secrets(cfg.identity_hash_key):
        missing.append("REM_IDENTITY_HASH_KEY")
    if not _non_blank_secrets(cfg.resource_ticket_secret):
        missing.append("REM_RESOURCE_TICKET_SECRET")
    if not _non_blank_secrets(cfg.metrics_scrape_token):
        missing.append("REM_METRICS_SCRAPE_TOKEN")

    if cfg.sage_desktop_oidc_jwks_uri and cfg.sage_desktop_oidc_jwks_uri.strip():
        _validate_production_jwks_uri(cfg.sage_desktop_oidc_jwks_uri)

    if not cfg.break_glass_access_enabled:
        if not (cfg.sage_desktop_oidc_issuer and cfg.sage_desktop_oidc_issuer.strip()):
            missing.append("REM_SAGE_DESKTOP_OIDC_ISSUER")
        if not (cfg.sage_desktop_oidc_jwks_uri and cfg.sage_desktop_oidc_jwks_uri.strip()):
            missing.append("REM_SAGE_DESKTOP_OIDC_JWKS_URI")
        if not (cfg.sage_desktop_oidc_audience and cfg.sage_desktop_oidc_audience.strip()):
            missing.append("REM_SAGE_DESKTOP_OIDC_AUDIENCE")
    else:
        if not _non_blank_secrets(cfg.access_token):
            missing.append("REM_ACCESS_TOKEN")
        if not _non_blank_secrets(cfg.settings_write_token):
            missing.append("REM_SETTINGS_WRITE_TOKEN")

    if missing:
        raise RuntimeError(
            "Production startup blocked: missing required secret environment variable(s): "
            + ", ".join(missing)
        )
    if "local-development-only" in cfg.database_url:
        raise RuntimeError(
            "Production startup blocked: REM_DATABASE_URL must not contain a development password."
        )
    if not urlsplit(cfg.redis_url).password:
        raise RuntimeError(
            "Production startup blocked: REM_REDIS_URL must include authentication credentials."
        )

    if cfg.break_glass_access_enabled:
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
                "REM_ACCESS_TOKEN_TENANT_MAP) is required when break-glass is enabled."
            )

    _validate_production_web_auth(cfg)
    if _non_blank_secrets(cfg.mcp_api_key_map):
        raise RuntimeError(
            "Production startup blocked: REM_MCP_API_KEY_MAP is forbidden in production."
        )
    if cfg.mcp_fake_store_registry_enabled:
        raise RuntimeError(
            "Production startup blocked: REM_MCP_FAKE_STORE_REGISTRY_ENABLED must be false in production."
        )


def _validate_production_https_endpoint(env_name: str, raw_uri: str | None) -> None:
    if not raw_uri or not raw_uri.strip():
        raise RuntimeError(
            f"Production startup blocked: {env_name} must be configured when web auth is enabled."
        )
    parsed = urlsplit(raw_uri.strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise RuntimeError(f"Production startup blocked: {env_name} must use https://.")
    hostname = parsed.hostname.lower().rstrip(".")
    if hostname == "dev-oidc" or hostname.endswith(".dev-oidc"):
        raise RuntimeError(f"Production startup blocked: {env_name} must not point to dev-oidc.")


def _validate_production_web_auth(cfg: Settings) -> None:
    if not cfg.sage_web_auth_enabled and not cfg.web_ticket_auth_enabled:
        return

    web_secrets = resolve_web_session_secrets(cfg)
    if not web_secrets or len(web_secrets[0]) < MIN_WEB_SECRET_BYTES:
        raise RuntimeError(
            "Production startup blocked: REM_WEB_SESSION_SECRET (>= 32 bytes) is required "
            "when web auth or ticket exchange is enabled."
        )

    origins = cfg.parsed_web_allowed_origins()
    if not origins:
        raise RuntimeError(
            "Production startup blocked: REM_WEB_ALLOWED_ORIGINS must be explicitly configured "
            "when web auth or ticket exchange is enabled."
        )
    for raw_origin in origins:
        norm = normalize_origin(raw_origin)
        if norm is None or not norm.startswith("https://"):
            raise RuntimeError(
                "Production startup blocked: REM_WEB_ALLOWED_ORIGINS entries must be valid "
                "https:// origins."
            )

    if cfg.sage_web_auth_enabled:
        for env_name, val in (
            ("REM_SAGE_WEB_OIDC_ISSUER", cfg.sage_web_oidc_issuer),
            ("REM_SAGE_WEB_OIDC_AUTH_ENDPOINT", cfg.sage_web_oidc_auth_endpoint),
            ("REM_SAGE_WEB_OIDC_TOKEN_ENDPOINT", cfg.sage_web_oidc_token_endpoint),
            ("REM_SAGE_WEB_OIDC_JWKS_URI", cfg.sage_web_oidc_jwks_uri),
            ("REM_SAGE_WEB_OIDC_REDIRECT_URI", cfg.sage_web_oidc_redirect_uri),
        ):
            _validate_production_https_endpoint(env_name, val)
        if cfg.sage_web_oidc_end_session_endpoint and cfg.sage_web_oidc_end_session_endpoint.strip():
            _validate_production_https_endpoint(
                "REM_SAGE_WEB_OIDC_END_SESSION_ENDPOINT",
                cfg.sage_web_oidc_end_session_endpoint,
            )
        if not (cfg.sage_web_oidc_client_id and cfg.sage_web_oidc_client_id.strip()):
            raise RuntimeError(
                "Production startup blocked: REM_SAGE_WEB_OIDC_CLIENT_ID is required."
            )
        if not (cfg.sage_web_oidc_audience and cfg.sage_web_oidc_audience.strip()):
            raise RuntimeError(
                "Production startup blocked: REM_SAGE_WEB_OIDC_AUDIENCE is required."
            )
        if not cfg.sage_web_oidc_public_client and not _non_blank_secrets(
            cfg.sage_web_oidc_client_secret
        ):
            raise RuntimeError(
                "Production startup blocked: REM_SAGE_WEB_OIDC_CLIENT_SECRET is required "
                "for confidential web OIDC client."
            )

    if cfg.web_ticket_auth_enabled:
        ticket_secrets = resolve_web_ticket_secrets(cfg)
        if not ticket_secrets or len(ticket_secrets[0]) < MIN_WEB_SECRET_BYTES:
            raise RuntimeError(
                "Production startup blocked: REM_WEB_TICKET_SECRET (>= 32 bytes) is required "
                "when REM_WEB_TICKET_AUTH_ENABLED=true."
            )
        aud = cfg.web_ticket_audience.strip()
        if not aud or aud in FORBIDDEN_TICKET_AUDIENCES:
            raise RuntimeError(
                "Production startup blocked: REM_WEB_TICKET_AUDIENCE must be configured "
                "and must not reuse another workbench audience."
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


def _encode_opt_segment(value: str | None) -> str:
    if not value:
        return "-"
    return base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_opt_segment(segment: str) -> str | None:
    if segment == "-":
        return None
    try:
        padded = segment + ("=" * ((4 - (len(segment) % 4)) % 4))
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def _ticket_signing_keys(cfg: Settings) -> tuple[bytes, ...]:
    raw_slots = _non_blank_secrets(cfg.resource_ticket_secret, cfg.resource_ticket_secret_previous)
    if raw_slots:
        return tuple(
            hmac.new(raw.encode("utf-8"), _TICKET_KEY_DOMAIN, hashlib.sha256).digest()
            for raw in raw_slots
        )
    if cfg.environment == "production":
        return ()
    return (hmac.new(_EPHEMERAL_DEV_TICKET_SECRET, _TICKET_KEY_DOMAIN, hashlib.sha256).digest(),)


def _sign_ticket_payload(signing_key: bytes, payload: str) -> str:
    return hmac.new(signing_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()


@dataclass(frozen=True, slots=True)
class VerifiedTicketData:
    tenant_id: UUID
    user_id: str | None
    jti: str | None
    iat: float


def mint_resource_ticket(
    canonical_path: str,
    *,
    tenant_id: UUID,
    user_id: str | None = None,
    jti: str | None = None,
    now: int | None = None,
    ttl_seconds: int | None = None,
) -> tuple[str, int]:
    """Mint a v3 HMAC-SHA256 ticket bound to (tenant_id, user_id, jti, path_digest)."""
    signing_keys = _ticket_signing_keys(settings)
    if not signing_keys:
        raise ApiProblem(
            status=503,
            code="ACCESS_GUARD_MISCONFIGURED",
            title="Access guard unavailable",
            detail="REM_RESOURCE_TICKET_SECRET is not configured.",
        )
    ttl = settings.media_ticket_ttl_seconds if ttl_seconds is None else ttl_seconds
    current_ts = int(time.time()) if now is None else now
    exp = current_ts + ttl
    nonce = secrets.token_hex(12)
    user_seg = _encode_opt_segment(user_id)
    jti_seg = _encode_opt_segment(jti)
    payload = (
        f"{_TICKET_VERSION}.{exp}.{current_ts}.{nonce}.{tenant_id}."
        f"{user_seg}.{jti_seg}.{_path_digest(canonical_path)}"
    )
    signature = _sign_ticket_payload(signing_keys[0], payload)
    return f"{payload}.{signature}", ttl


def verify_resource_ticket(
    ticket: str,
    *,
    expected_path: str,
    now: int | None = None,
) -> tuple[Literal["ok", "expired", "scope_mismatch", "invalid"], VerifiedTicketData | None]:
    """Verify v3 ticket signature, TTL, tenant UUID, and canonical path.

    Legacy v1 and v2 tickets are unconditionally rejected as `invalid`.
    """
    signing_keys = _ticket_signing_keys(settings)
    if not signing_keys or not ticket:
        return "invalid", None
    parts = ticket.split(".")
    if len(parts) != 9:
        return "invalid", None
    (
        version,
        exp_raw,
        iat_raw,
        nonce,
        tenant_raw,
        user_seg,
        jti_seg,
        signed_path_digest,
        signature,
    ) = parts
    if (
        version != _TICKET_VERSION
        or not nonce
        or len(signed_path_digest) != _MIN_HEX_DIGEST_LEN
    ):
        return "invalid", None
    try:
        exp = int(exp_raw)
        iat = float(iat_raw)
        tenant_id = UUID(tenant_raw)
    except ValueError:
        return "invalid", None

    user_id = _decode_opt_segment(user_seg)
    jti = _decode_opt_segment(jti_seg)
    if user_seg != "-" and user_id is None:
        return "invalid", None
    if jti_seg != "-" and jti is None:
        return "invalid", None

    payload = (
        f"{version}.{exp_raw}.{iat_raw}.{nonce}.{tenant_raw}."
        f"{user_seg}.{jti_seg}.{signed_path_digest}"
    )
    sig_bytes = signature.encode("utf-8")
    sig_valid = False
    for key in signing_keys:
        expected_sig = _sign_ticket_payload(key, payload).encode("utf-8")
        sig_valid = hmac.compare_digest(sig_bytes, expected_sig) or sig_valid
    if not sig_valid:
        return "invalid", None

    current_ts = int(time.time()) if now is None else now
    if exp < current_ts:
        return "expired", None

    expected_digest = _path_digest(expected_path)
    if not hmac.compare_digest(signed_path_digest.encode("utf-8"), expected_digest.encode("utf-8")):
        return "scope_mismatch", None

    return "ok", VerifiedTicketData(
        tenant_id=tenant_id,
        user_id=user_id,
        jti=jti,
        iat=iat,
    )


def _has_any_signed_ticket_cookie(request: Request) -> bool:
    for name, value in request.cookies.items():
        if not name.startswith(RESOURCE_TICKET_COOKIE_PREFIX):
            continue
        result, _data = verify_resource_ticket(value, expected_path=request.url.path)
        if result in {"ok", "scope_mismatch"}:
            return True
    return False


def _extract_bearer_token(request: Request) -> tuple[bool, str | None]:
    auth_values = request.headers.getlist("authorization")
    if not auth_values:
        return False, None
    if len(auth_values) != 1:
        return True, None
    raw = auth_values[0].strip()
    parts = raw.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return True, None
    token = parts[1].strip()
    if not token:
        return True, ""
    return True, token


def _iter_app_routes(routes: object, prefix: str = "") -> list[tuple[object, str]]:
    """Flatten FastAPI/Starlette nested router wrappers to (route, full_path_template)."""
    collected: list[tuple[object, str]] = []
    for route in routes:  # type: ignore[attr-defined]
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            include_ctx = getattr(route, "include_context", None)
            nested_prefix = prefix + (getattr(include_ctx, "prefix", "") or "")
            collected.extend(_iter_app_routes(original_router.routes, nested_prefix))
            continue
        nested = getattr(route, "routes", None)
        if nested is not None:
            collected.extend(_iter_app_routes(nested, prefix))
            continue
        path = getattr(route, "path", None)
        if path:
            collected.append((route, prefix + path))
    return collected


def _match_route_template(app: object, scope: Scope) -> tuple[bool, str | None]:
    """Resolve the matched route path template for scope policy lookup."""
    routes = getattr(app, "routes", ())
    for route, full_path in _iter_app_routes(routes):
        matcher = getattr(route, "matches", None)
        if callable(matcher):
            match, _child = matcher(scope)
            if match == Match.FULL:
                return True, full_path
    return False, None


def lookup_route_policy(method: str, path_template: str | None) -> RouteAuthPolicy | None:
    if path_template is None:
        return None
    norm_method = "GET" if method == "HEAD" else method.upper()
    return ROUTE_AUTH_POLICIES.get((norm_method, path_template))


def check_scope_and_role(
    principal: AuthenticatedPrincipal,
    policy: RouteAuthPolicy,
    *,
    cfg: Settings,
) -> tuple[bool, bool]:
    """Return ``(allowed, used_d71_transition)`` or raise ``IdentityAuthError``."""
    if principal.auth_source == _BREAK_GLASS_AUTH_SOURCE:
        # Explicit break-glass bypasses OIDC scope checks (audited separately).
        return True, False
    if principal.auth_source == "resource_ticket":
        if policy.scope == "desktop.commerce.read" or policy.allow_resource_ticket:
            return True, False
        raise IdentityAuthError(
            status=403,
            code="desktop-token-scope-denied",
            title="Scope denied",
            detail="Resource tickets are restricted to read-only resources.",
        )
    if principal.auth_source == "web_session":
        if "web_session" not in policy.allowed_channels:
            raise IdentityAuthError(
                status=403,
                code="CHANNEL_NOT_ALLOWED",
                title="Channel not allowed",
                detail="This endpoint is not accessible via a web session.",
            )
        return True, False

    if "desktop_bearer" not in policy.allowed_channels:
        raise IdentityAuthError(
            status=403,
            code="CHANNEL_NOT_ALLOWED",
            title="Channel not allowed",
            detail="This endpoint is restricted to web sessions.",
        )

    if policy.scope is None:
        raise IdentityAuthError(
            status=403,
            code="desktop-token-scope-denied",
            title="Scope denied",
            detail="Route does not declare a Desktop scope.",
        )

    if policy.scope in principal.scopes:
        return True, False

    if (
        policy.scope == "desktop.governance.write"
        and cfg.sage_governance_write_transition_enabled
        and "desktop.commerce.read" in principal.scopes
    ):
        return True, True

    raise IdentityAuthError(
        status=403,
        code="desktop-token-scope-denied",
        title="Scope denied",
        detail=f"Token is missing required scope: {policy.scope}.",
    )


async def authenticate_principal_for_request(
    request: Request,
    session: AsyncSession,
) -> AuthenticatedPrincipal:
    """Resolve DB-backed identity, tombstone, revocation & break-glass audit."""
    hash_key = resolve_identity_hash_key(settings)
    identity_service = IdentityService(hash_key=hash_key)
    audit_ctx = build_audit_request_context(request, hash_key=hash_key)

    existing_principal: AuthenticatedPrincipal | None = getattr(
        request.state, "auth_principal", None
    )
    if existing_principal is not None:
        if existing_principal.auth_source == _BREAK_GLASS_AUTH_SOURCE:
            was_in_tx = session.in_transaction()
            if not was_in_tx:
                async with session.begin():
                    await IdentityRepository(session).append_audit_event(
                        event_type="auth.break_glass.used",
                        issuer="break-glass",
                        sub_hash=sha256_subject_audit_hash("break-glass"),
                        email_verified=False,
                        account_id=existing_principal.credential_tenant_id,
                        ip_hash=audit_ctx.ip_hash,
                        device_hash=audit_ctx.device_hash,
                        ua_hash=audit_ctx.ua_hash,
                        decision="linked",
                        reason="break_glass_enabled",
                    )
            else:
                await IdentityRepository(session).append_audit_event(
                    event_type="auth.break_glass.used",
                    issuer="break-glass",
                    sub_hash=sha256_subject_audit_hash("break-glass"),
                    email_verified=False,
                    account_id=existing_principal.credential_tenant_id,
                    ip_hash=audit_ctx.ip_hash,
                    device_hash=audit_ctx.device_hash,
                    ua_hash=audit_ctx.ua_hash,
                    decision="linked",
                    reason="break_glass_enabled",
                )
            return existing_principal

        if existing_principal.auth_source == "resource_ticket":
            ticket_data: VerifiedTicketData | None = getattr(
                request.state, "verified_ticket_data", None
            )
            was_in_tx = session.in_transaction()
            try:
                if ticket_data and ticket_data.jti and ticket_data.jti.startswith("ws:"):
                    from app.application.web_sessions import WebSessionService

                    try:
                        ws_id = UUID(ticket_data.jti[3:])
                    except ValueError as exc:
                        raise IdentityAuthError(
                            status=401,
                            code="RESOURCE_TICKET_INVALID",
                            title="Resource ticket invalid",
                            detail="The resource ticket session binding is invalid.",
                        ) from exc
                    ws_active = await WebSessionService(
                        secrets_list=resolve_web_session_secrets(settings)
                    ).verify_session_active_by_id(session, ws_id)
                    if not ws_active:
                        raise IdentityAuthError(
                            status=401,
                            code="WEB_SESSION_REVOKED",
                            title="Session revoked",
                            detail="The web session backing this media ticket is no longer active.",
                        )
                await identity_service.verify_not_revoked_or_deleted(
                    session,
                    user_id=existing_principal.user_id,
                    issuer=None,
                    subject_hash=None,
                    jti=ticket_data.jti if ticket_data else None,
                    iat=ticket_data.iat if ticket_data else None,
                )
            finally:
                if not was_in_tx and session.in_transaction():
                    await session.rollback()
            return existing_principal

        return existing_principal

    raw_web_sid: str | None = getattr(request.state, "raw_web_session_cookie", None)
    if raw_web_sid is not None:
        from app.application.web_sessions import WebSessionService

        web_service = WebSessionService(
            secrets_list=resolve_web_session_secrets(settings),
            idle_ttl_seconds=settings.web_session_idle_ttl_seconds,
            absolute_ttl_seconds=settings.web_session_absolute_ttl_seconds,
            max_concurrent=settings.web_session_max_concurrent,
        )
        was_in_tx = session.in_transaction()
        try:
            verified_ws = await web_service.verify_session_cookie(session, raw_web_sid)
        except IdentityAuthError:
            if not was_in_tx and session.in_transaction():
                await session.rollback()
            raise
        if not was_in_tx and session.in_transaction():
            # Expunge BEFORE commit/rollback so downstream handlers can read
            # verified_ws.record attributes without triggering lazy IO (MissingGreenlet).
            session.expunge(verified_ws.record)
            if verified_ws.did_touch:
                await session.commit()
            else:
                await session.rollback()

        if request.method.upper() in _MUTATING_METHODS:
            provided_csrf = request.headers.get(CSRF_HEADER_NAME.lower())
            if not web_service.check_csrf_token(verified_ws.record, provided_csrf):
                if not session.in_transaction():
                    async with session.begin():
                        await IdentityRepository(session).append_audit_event(
                            event_type="web.csrf.rejected",
                            issuer=f"web:{verified_ws.record.auth_method}",
                            sub_hash=sha256_subject_audit_hash(verified_ws.record.user_id),
                            email_verified=verified_ws.record.email_masked is not None,
                            account_id=verified_ws.record.current_tenant_id,
                            ip_hash=audit_ctx.ip_hash,
                            device_hash=audit_ctx.device_hash,
                            ua_hash=audit_ctx.ua_hash,
                            decision="refused",
                            reason="csrf_token_invalid",
                        )
                else:
                    await IdentityRepository(session).append_audit_event(
                        event_type="web.csrf.rejected",
                        issuer=f"web:{verified_ws.record.auth_method}",
                        sub_hash=sha256_subject_audit_hash(verified_ws.record.user_id),
                        email_verified=verified_ws.record.email_masked is not None,
                        account_id=verified_ws.record.current_tenant_id,
                        ip_hash=audit_ctx.ip_hash,
                        device_hash=audit_ctx.device_hash,
                        ua_hash=audit_ctx.ua_hash,
                        decision="refused",
                        reason="csrf_token_invalid",
                    )
                raise IdentityAuthError(
                    status=403,
                    code="CSRF_TOKEN_INVALID",
                    title="CSRF verification failed",
                    detail="Missing or invalid CSRF token.",
                )

        request.state.web_session_record = verified_ws.record
        request.state.auth_principal = verified_ws.principal
        return verified_ws.principal

    claims: VerifiedBearerClaims | None = getattr(request.state, "verified_bearer_claims", None)
    if claims is None:
        raise IdentityAuthError(
            status=401,
            code="desktop-bearer-required",
            title="Bearer token required",
            detail="Authorization: Bearer <jwt> is required.",
        )

    rate_limiter = get_rate_limiter_for_request(request)
    was_in_tx = session.in_transaction()
    if was_in_tx:
        principal, _did_write = await identity_service.authenticate_bearer_claims(
            session,
            claims,
            audit_ctx=audit_ctx,
            rate_limiter=rate_limiter,
        )
    else:
        auth_error: IdentityAuthError | None = None
        principal_result: AuthenticatedPrincipal | None = None
        did_write = False
        try:
            principal_result, did_write = await identity_service.authenticate_bearer_claims(
                session,
                claims,
                audit_ctx=audit_ctx,
                rate_limiter=rate_limiter,
            )
        except IdentityAuthError as exc:
            auth_error = exc
            if session.in_transaction():
                # Persist audit events appended before 403/429 refusals.
                await session.commit()
        else:
            if session.in_transaction():
                if did_write:
                    await session.commit()
                else:
                    await session.rollback()
        if auth_error is not None:
            raise auth_error
        assert principal_result is not None
        principal = principal_result

    request.state.auth_principal = principal
    return principal


class AuthMeOutput(BaseModel):
    user_id: str | None
    auth_source: str
    scopes: list[str]
    email_verified: bool


class AuthAccountItem(BaseModel):
    id: str | None
    tenant_id: str
    name: str
    kind: str
    role: str


class AuthAccountsOutput(BaseModel):
    user_id: str
    accounts: list[AuthAccountItem]


class RevokeSessionInput(BaseModel):
    revoke_all: bool = False
    reason: str = Field(default="session_revoked", min_length=1, max_length=64)


class RevokeSessionOutput(BaseModel):
    revocation_id: str
    revoke_all: bool


class DeleteAccountOutput(BaseModel):
    status: str
    reason: str
    revoked_tokens_count: int


class ResourceTicketInput(BaseModel):
    resource_path: str = Field(min_length=1, max_length=512)


class ResourceTicketOutput(BaseModel):
    resource_path: str
    expires_in_seconds: int


async def _require_identity_principal(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthenticatedPrincipal:
    try:
        principal = await authenticate_principal_for_request(request, session)
    except IdentityAuthError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            reason=exc.reason,
            headers=exc.headers,
        ) from exc

    policy: RouteAuthPolicy | None = getattr(request.state, "route_auth_policy", None)
    if policy is None:
        raise ApiProblem(
            status=403,
            code="desktop-token-scope-denied",
            title="Scope denied",
            detail="This endpoint has no declared Desktop scope.",
        )
    try:
        check_scope_and_role(principal, policy, cfg=settings)
    except IdentityAuthError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            reason=exc.reason,
            headers=exc.headers,
        ) from exc
    return principal


@router.get("/api/v1/auth/me", response_model=AuthMeOutput)
async def get_auth_me(
    principal: Annotated[AuthenticatedPrincipal, Depends(_require_identity_principal)],
) -> AuthMeOutput:
    return AuthMeOutput(
        user_id=principal.user_id,
        auth_source=principal.auth_source,
        scopes=sorted(principal.scopes),
        email_verified=principal.email_verified,
    )


@router.get("/api/v1/auth/accounts", response_model=AuthAccountsOutput)
async def list_auth_accounts(
    principal: Annotated[AuthenticatedPrincipal, Depends(_require_identity_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthAccountsOutput:
    if not principal.user_id:
        raise ApiProblem(
            status=400,
            code="ACCOUNT_CONTEXT_REQUIRED",
            title="Account context required",
            detail="Account discovery requires an authenticated user identity.",
        )
    rows = await TenantRepository(session).list_active_memberships_with_tenants(principal.user_id)
    # Materialize fields before rollback (rollback expires ORM attributes in SQLAlchemy).
    accounts = [
        AuthAccountItem(
            id=str(tenant.billing_account_id) if tenant.billing_account_id else None,
            tenant_id=str(tenant.id),
            name=tenant.name,
            kind=tenant.kind,
            role=membership.role,
        )
        for membership, tenant in rows
    ]
    if session.in_transaction():
        await session.rollback()
    return AuthAccountsOutput(user_id=principal.user_id, accounts=accounts)


@router.post("/api/v1/auth/sessions/revoke", response_model=RevokeSessionOutput)
async def revoke_auth_session(
    payload: RevokeSessionInput,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(_require_identity_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> RevokeSessionOutput:
    hash_key = resolve_identity_hash_key(settings)
    audit_ctx = build_audit_request_context(request, hash_key=hash_key)
    service = IdentityService(hash_key=hash_key)
    async with session.begin():
        revocation_id = await service.revoke_session(
            session,
            principal,
            revoke_all=payload.revoke_all,
            reason=payload.reason,
            audit_ctx=audit_ctx,
        )
    return RevokeSessionOutput(
        revocation_id=str(revocation_id),
        revoke_all=payload.revoke_all,
    )


@router.post("/api/v1/auth/account/delete", response_model=DeleteAccountOutput)
async def delete_auth_account(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(_require_identity_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> DeleteAccountOutput:
    hash_key = resolve_identity_hash_key(settings)
    audit_ctx = build_audit_request_context(request, hash_key=hash_key)
    service = IdentityService(hash_key=hash_key)
    try:
        async with session.begin():
            revoked_count = await service.delete_account(
                session,
                principal,
                audit_ctx=audit_ctx,
            )
    except IdentityAuthError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            reason=exc.reason,
            headers=exc.headers,
        ) from exc
    return DeleteAccountOutput(
        status="deleted",
        reason="account_deleted",
        revoked_tokens_count=revoked_count,
    )


async def _require_ticket_account_context(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> object:
    from app.api.account_context import resolve_request_account_context

    return await resolve_request_account_context(request, session)


@router.post("/api/v1/auth/resource-tickets", response_model=ResourceTicketOutput)
async def issue_resource_ticket(
    payload: ResourceTicketInput,
    request: Request,
    response: Response,
    context: Annotated[object, Depends(_require_ticket_account_context)],
) -> ResourceTicketOutput:
    from app.domain.tenancy import AccountContext

    assert isinstance(context, AccountContext)
    principal: AuthenticatedPrincipal | None = getattr(request.state, "auth_principal", None)
    canonical_path = _normalize_resource_path(payload.resource_path)
    if canonical_path is None:
        raise ApiProblem(
            status=400,
            code="RESOURCE_TICKET_PATH_NOT_ALLOWED",
            title="Resource path not allowed",
            detail="The requested path is not eligible for a media resource ticket.",
        )
    ticket_jti: str | None = None
    if principal is not None:
        if principal.auth_source == "web_session" and principal.session_id is not None:
            ticket_jti = f"ws:{principal.session_id}"
        else:
            ticket_jti = principal.jti
    ticket, ttl = mint_resource_ticket(
        canonical_path,
        tenant_id=context.tenant_id,
        user_id=principal.user_id if principal is not None else None,
        jti=ticket_jti,
    )
    is_https = is_https_request(request)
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


def _is_safe_desktop_alias_path(path: str, raw_path: bytes | None) -> bool:
    """Validate `/api/desktop/v1/<suffix>` strictly against traversal & encoding bypasses."""
    if not path.startswith(DESKTOP_V1_PREFIX):
        return False
    suffix = path[len(DESKTOP_V1_PREFIX) :]
    if not suffix or "//" in path or "\\" in path:
        return False
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in path):
        return False
    if any(seg in {".", ".."} for seg in path.split("/")):
        return False

    if raw_path is not None:
        if not raw_path.startswith(DESKTOP_V1_PREFIX_BYTES):
            return False
        raw_suffix = raw_path[len(DESKTOP_V1_PREFIX_BYTES) :]
        if not raw_suffix:
            return False
        lowered = raw_path.lower()
        if any(token in lowered for token in _FORBIDDEN_RAW_SUBSTRINGS):
            return False
        if any(seg in {b".", b".."} for seg in raw_path.split(b"/")):
            return False
    return True


class DesktopPathAliasMiddleware:
    """Outermost ASGI middleware rewriting `/api/desktop/v1/*` -> `/api/v1/*` (DEC-M2-15).

    Records `original_path_prefix = "/api/desktop"` and `original_path` in `scope["state"]`
    for logging and Soul error-envelope selection without duplicating FastAPI routes.
    Non-canonical or traversal paths fail closed with 404 NOT_FOUND.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        raw_path: bytes | None = scope.get("raw_path")
        matches_alias = path.startswith(DESKTOP_ALIAS_PREFIX) or (
            raw_path is not None and raw_path.startswith(b"/api/desktop")
        )
        if not matches_alias:
            await self._app(scope, receive, send)
            return

        if not _is_safe_desktop_alias_path(path, raw_path):
            request = Request(scope, receive=receive)
            await problem_response(
                request,
                status=404,
                code="NOT_FOUND",
                title="Not found",
                detail="The requested resource does not exist.",
            )(scope, receive, send)
            return

        rewritten_scope = dict(scope)
        rewritten_scope["path"] = CANONICAL_V1_PREFIX + path[len(DESKTOP_V1_PREFIX) :]
        if raw_path is not None:
            rewritten_scope["raw_path"] = (
                CANONICAL_V1_PREFIX_BYTES + raw_path[len(DESKTOP_V1_PREFIX_BYTES) :]
            )
        state = scope.setdefault("state", {})
        state["original_path_prefix"] = DESKTOP_ALIAS_PREFIX
        state["original_path"] = path
        rewritten_scope["state"] = state
        await self._app(rewritten_scope, receive, send)


class AccessGuardMiddleware:
    """ASGI default-deny Desktop Bearer guard enforced before route dispatch."""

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

        if is_public_oauth_metadata_route(method, path):
            await self._app(scope, receive, send)
            return

        # `/mcp/v1`, `/mcp/v1/`, and `/mcp/v1/deliverables/*` enforce dedicated fail-closed
        # Bearer-only Store-Key/OIDC auth (and token checks) inside the mcp router.
        if (method, path) in MCP_SELF_GUARDED_ROUTES or (
            method in {"GET", "HEAD"} and path.startswith("/mcp/v1/deliverables/")
        ):
            await self._app(scope, receive, send)
            return

        # `/metrics` enforces dedicated fail-closed scrape-token auth inside metrics router.
        if (method, path) in METRICS_SELF_GUARDED_ROUTES:
            await self._app(scope, receive, send)
            return

        if settings.environment != "production" and path in PRODUCTION_DISABLED_DOCS_PATHS:
            await self._app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        is_desktop_alias = state.get("original_path_prefix") == DESKTOP_ALIAS_PREFIX

        if (method, path) in WEB_PUBLIC_AUTH_ROUTES:
            if is_desktop_alias:
                await problem_response(
                    request,
                    status=403,
                    code="CHANNEL_NOT_ALLOWED",
                    title="Channel not allowed",
                    detail="This endpoint is restricted to web sessions.",
                )(scope, receive, send)
                return
            await self._app(scope, receive, send)
            return

        app_obj = scope.get("app")
        matched_route, matched_path_template = _match_route_template(app_obj, scope)
        if (
            matched_path_template is not None
            and (method, matched_path_template) in UPLOAD_SIGNATURE_SELF_GUARDED_ROUTES
        ):
            if is_desktop_alias:
                await problem_response(
                    request,
                    status=403,
                    code="CHANNEL_NOT_ALLOWED",
                    title="Channel not allowed",
                    detail="This endpoint is restricted to signed web direct uploads.",
                )(scope, receive, send)
                return
            await self._app(scope, receive, send)
            return

        policy = lookup_route_policy(method, matched_path_template)
        state["route_auth_policy"] = policy
        has_auth_header, bearer_token = _extract_bearer_token(request)
        # Tightening (1): /api/desktop/v1/* ignores __Host-sv_session cookie (never rejects it).
        raw_web_cookie = (
            None if is_desktop_alias else request.cookies.get(WEB_SESSION_COOKIE_NAME)
        )
        has_web_cookie = bool(raw_web_cookie and raw_web_cookie.strip())

        # Tightening (2): Direct /api/v1/* rejects ONLY __Host-sv_session + Authorization together.
        # Media ticket cookies (sv_rt_*) are NOT web session credentials and never trigger this.
        if not is_desktop_alias and has_auth_header and has_web_cookie:
            await problem_response(
                request,
                status=400,
                code="AMBIGUOUS_AUTH_CREDENTIALS",
                title="Ambiguous authentication credentials",
                detail="Provide either a web session cookie or a Bearer token, not both.",
            )(scope, receive, send)
            return

        # Desktop alias & unauthenticated non-web requests enforce version headers.
        if is_desktop_alias or not has_web_cookie:
            try:
                validate_client_version_headers(
                    request.headers.get(DESKTOP_VERSION_HEADER.lower()),
                    request.headers.get(CONTRACT_EPOCH_HEADER.lower()),
                    min_desktop_version=settings.sage_min_desktop_version,
                    min_contract_epoch=settings.sage_min_contract_epoch,
                )
            except IdentityAuthError as exc:
                await problem_response(
                    request,
                    status=exc.status,
                    code=exc.code,
                    title=exc.title,
                    detail=exc.detail,
                    reason=exc.reason,
                    headers=exc.headers,
                )(scope, receive, send)
                return

        # 1. Primary desktop path: Authorization: Bearer <jwt>
        if has_auth_header:
            if not bearer_token:
                await problem_response(
                    request,
                    status=401,
                    code="desktop-bearer-required",
                    title="Bearer token required",
                    detail="Authorization header must use the Bearer scheme.",
                )(scope, receive, send)
                return

            if not (
                settings.sage_desktop_oidc_issuer
                and settings.sage_desktop_oidc_issuer.strip()
                and settings.sage_desktop_oidc_jwks_uri
                and settings.sage_desktop_oidc_jwks_uri.strip()
            ):
                await problem_response(
                    request,
                    status=503,
                    code="desktop-auth-unconfigured",
                    title="Desktop auth unconfigured",
                    detail="OIDC issuer or JWKS URI is not configured.",
                )(scope, receive, send)
                return

            try:
                preflight = preflight_parse_jwt(bearer_token)
                jwks_client = get_jwks_client_for_app(app_obj)
                jwk = await jwks_client.get_jwk(preflight.kid)
                claims = decode_and_verify_bearer_jwt(
                    preflight,
                    jwk,
                    expected_issuer=settings.sage_desktop_oidc_issuer.strip(),
                    expected_audience=(settings.sage_desktop_oidc_audience or "").strip(),
                    expected_client_id=(settings.sage_desktop_oidc_client_id or "").strip() or None,
                )
            except IdentityAuthError as exc:
                await problem_response(
                    request,
                    status=exc.status,
                    code=exc.code,
                    title=exc.title,
                    detail=exc.detail,
                    reason=exc.reason,
                    headers=exc.headers,
                )(scope, receive, send)
                return

            if matched_route and policy is None:
                await problem_response(
                    request,
                    status=403,
                    code="desktop-token-scope-denied",
                    title="Scope denied",
                    detail="Route does not declare a required Desktop scope.",
                )(scope, receive, send)
                return

            if policy is not None and "desktop_bearer" not in policy.allowed_channels:
                await problem_response(
                    request,
                    status=403,
                    code="CHANNEL_NOT_ALLOWED",
                    title="Channel not allowed",
                    detail="This endpoint is restricted to web sessions.",
                )(scope, receive, send)
                return

            state["verified_bearer_claims"] = claims
            await self._app(scope, receive, send)
            return

        # 2. Explicit opt-in break-glass M1 X-Access-Token (OFF by default).
        if settings.break_glass_access_enabled:
            presented = request.headers.get(ACCESS_TOKEN_HEADER.lower())
            if presented is not None and presented.strip():
                matched, tenant_id = match_access_token_to_tenant(presented, settings)
                if matched:
                    if tenant_id is None:
                        await problem_response(
                            request,
                            status=400,
                            code="ACCOUNT_CONTEXT_REQUIRED",
                            title="Account context required",
                            detail="No tenant mapping is configured for the break-glass credential.",
                        )(scope, receive, send)
                        return
                    LOGGER.warning(
                        "break-glass X-Access-Token used for %s %s",
                        method,
                        path,
                    )
                    state["auth_principal"] = AuthenticatedPrincipal(
                        actor_id="break_glass",
                        auth_source="access_token_map",
                        credential_tenant_id=tenant_id,
                    )
                    await self._app(scope, receive, send)
                    return
                await problem_response(
                    request,
                    status=401,
                    code="ACCESS_TOKEN_INVALID",
                    title="Authentication required",
                    detail="The break-glass access credential is invalid.",
                )(scope, receive, send)
                return

        # 3. Allowlisted GET/HEAD media/export routes via v3 resource-ticket cookie.
        # Tightening (2): When both matching sv_rt_* ticket and __Host-sv_session are present
        # on a media GET, verify the matching sv_rt_* ticket FIRST; if no matching ticket
        # cookie is present for this path, fall through to __Host-sv_session.
        if method in {"GET", "HEAD"} and is_ticket_eligible_resource_path(path):
            canonical = _normalize_resource_path(path)
            if canonical is not None:
                ticket = request.cookies.get(resource_ticket_cookie_name(canonical))
                if ticket is not None:
                    outcome, ticket_data = verify_resource_ticket(
                        ticket, expected_path=canonical
                    )
                    if outcome == "ok" and ticket_data is not None:
                        state["auth_principal"] = AuthenticatedPrincipal(
                            actor_id=ticket_data.user_id or "resource_ticket",
                            auth_source="resource_ticket",
                            credential_tenant_id=ticket_data.tenant_id,
                            user_id=ticket_data.user_id,
                            jti=ticket_data.jti,
                            iat=ticket_data.iat,
                        )
                        state["verified_ticket_data"] = ticket_data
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

                if not has_web_cookie and _has_any_signed_ticket_cookie(request):
                    await problem_response(
                        request,
                        status=403,
                        code="RESOURCE_TICKET_SCOPE_MISMATCH",
                        title="Resource ticket scope mismatch",
                        detail="The resource ticket is not valid for this resource.",
                    )(scope, receive, send)
                    return

        # 4. Web Studio BFF cookie session (direct /api/v1/* only; skips desktop version headers).
        if has_web_cookie and raw_web_cookie is not None:
            if matched_route and policy is None:
                await problem_response(
                    request,
                    status=403,
                    code="desktop-token-scope-denied",
                    title="Scope denied",
                    detail="Route does not declare an access policy.",
                )(scope, receive, send)
                return
            if policy is not None and "web_session" not in policy.allowed_channels:
                await problem_response(
                    request,
                    status=403,
                    code="CHANNEL_NOT_ALLOWED",
                    title="Channel not allowed",
                    detail="This endpoint is not accessible via a web session.",
                )(scope, receive, send)
                return
            if method in _MUTATING_METHODS:
                try:
                    validate_csrf_origin(
                        origin=request.headers.get("origin"),
                        sec_fetch_site=request.headers.get("sec-fetch-site"),
                        allowed_origins=settings.parsed_web_allowed_origins(),
                        request_origin=request_origin_string(request),
                        require_explicit_origins=settings.environment == "production",
                    )
                except IdentityAuthError as exc:
                    await problem_response(
                        request,
                        status=exc.status,
                        code=exc.code,
                        title=exc.title,
                        detail=exc.detail,
                        reason=exc.reason,
                        headers=exc.headers,
                    )(scope, receive, send)
                    return
            state["raw_web_session_cookie"] = raw_web_cookie
            await self._app(scope, receive, send)
            return

        # Unauthenticated request to a web-only route returns WEB_SESSION_REQUIRED.
        if policy is not None and policy.allowed_channels == _WEB_ONLY:
            await problem_response(
                request,
                status=401,
                code="WEB_SESSION_REQUIRED",
                title="Authentication required",
                detail="Please sign in to continue.",
            )(scope, receive, send)
            return

        await problem_response(
            request,
            status=401,
            code="desktop-bearer-required",
            title="Bearer token required",
            detail="Authorization: Bearer <jwt> is required.",
        )(scope, receive, send)
