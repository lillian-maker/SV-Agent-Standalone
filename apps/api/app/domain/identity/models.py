from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

DesktopScope = Literal[
    "desktop.commerce.read",
    "desktop.store",
    "desktop.governance.write",
]

DESKTOP_SCOPES: frozenset[str] = frozenset(
    {
        "desktop.commerce.read",
        "desktop.store",
        "desktop.governance.write",
    }
)

AccountContextPolicy = Literal[
    "identity_only_no_account_header",
    "bootstrap_discovery_no_header",
    "required_fail_closed",
]

_E164_FULL_RE = re.compile(r"^\+[0-9]{7,20}$")
_DIGITS_ONLY_RE = re.compile(r"^[0-9]{7,20}$")


def normalize_e164_phone(raw: str | None) -> str | None:
    """Normalize a phone number to +<7..20 digits> E.164 format or return None."""
    if raw is None:
        return None
    cleaned = re.sub(r"[\s().-]", "", raw.strip())
    if not cleaned:
        return None
    if _E164_FULL_RE.fullmatch(cleaned):
        return cleaned
    if _DIGITS_ONLY_RE.fullmatch(cleaned):
        return f"+{cleaned}"
    return None


def parse_scope_claim(raw_scope: Any) -> frozenset[str]:
    """Parse OIDC scope claim (space-delimited string or list of strings)."""
    if isinstance(raw_scope, str):
        return frozenset(part for part in raw_scope.split() if part)
    if isinstance(raw_scope, list) and all(isinstance(item, str) for item in raw_scope):
        return frozenset(item.strip() for item in raw_scope if item.strip())
    return frozenset()


@dataclass(frozen=True, slots=True)
class VerifiedBearerClaims:
    issuer: str
    subject: str
    audience: tuple[str, ...]
    exp: float
    nbf: float | None
    iat: float | None
    jti: str | None
    client_id: str | None
    scopes: frozenset[str]
    email: str | None
    email_verified: bool
    phone_number_e164: str | None
    phone_number_verified: bool
    billing_account_id: UUID | None
    tenant_id: UUID | None
    alg: str
    kid: str


@dataclass(frozen=True, slots=True)
class AuditRequestContext:
    ip_hash: str
    device_hash: str
    ua_hash: str


@dataclass(frozen=True, slots=True)
class ProvisioningResult:
    user_id: str
    created: bool
    linked_existing: bool
    account_id: UUID | None
