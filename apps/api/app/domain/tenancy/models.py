from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

TenantKind = Literal["personal", "organization"]
TenantStatus = Literal["active", "suspended", "archived"]
TenantRole = Literal["owner", "admin", "member", "billing_admin"]
MembershipStatus = Literal["active", "disabled", "revoked"]
AuthSource = Literal["access_token_map", "resource_ticket", "worker_task", "oidc_bearer", "web_session"]


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """Verified identity principal produced by the auth middleware.

    In M2-2, ``credential_tenant_id`` is supplied by explicit credential-to-tenant
    mappings (M1 transition). In M2-3, OIDC Bearer verification will populate
    ``user_id`` and rely on ``X-Billing-Account`` plus ``tenant_memberships``.
    """

    actor_id: str
    auth_source: AuthSource
    credential_tenant_id: UUID | None = None
    user_id: str | None = None
    credential_role: TenantRole | None = None
    scopes: frozenset[str] = frozenset()
    jti: str | None = None
    iat: float | None = None
    billing_account_id_claim: UUID | None = None
    tenant_id_claim: UUID | None = None
    issuer: str | None = None
    subject_hash: str | None = None
    sub_audit_hash: str | None = None
    email_verified: bool = False
    session_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class AccountContext:
    """Resolved tenant and billing-account context for a single request or task."""

    tenant_id: UUID
    tenant_kind: TenantKind
    tenant_name: str
    role: TenantRole | None
    account_id: UUID | None
    user_id: str | None
    auth_source: AuthSource
