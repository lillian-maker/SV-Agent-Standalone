from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Literal

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.identity_repository import IdentityRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.api.auth import (
    BILLING_ACCOUNT_HEADER,
    ROUTE_AUTH_POLICIES,
    RouteAuthPolicy,
    authenticate_principal_for_request,
    build_audit_request_context,
    check_scope_and_role,
)
from app.api.problems import ApiProblem
from app.application.account_context import resolve_account_context
from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.hashing import (
    resolve_identity_hash_key,
    sha256_subject_audit_hash,
)
from app.domain.tenancy import (
    AccountContext,
    AuthenticatedPrincipal,
    TenantContextError,
)
from app.settings import Settings, settings

_GOVERNANCE_ROLES: frozenset[str] = frozenset({"owner", "billing_admin"})
SettingsWriteAccessMode = Literal["oidc_governance", "settings_token_required", "forbidden"]


def is_governance_role_allowed(
    principal: AuthenticatedPrincipal,
    context: AccountContext,
    policy: RouteAuthPolicy,
) -> bool:
    """Single source of truth for governance-role checks."""
    if principal.auth_source not in {"oidc_bearer", "web_session"}:
        return True
    required = (
        policy.web_require_governance_role
        if principal.auth_source == "web_session"
        and policy.web_require_governance_role is not None
        else policy.require_governance_role
    )
    if not required:
        return True
    return context.role in _GOVERNANCE_ROLES


def evaluate_settings_write_access(
    principal: AuthenticatedPrincipal | None,
    context: AccountContext | None,
    *,
    cfg: Settings = settings,
) -> tuple[SettingsWriteAccessMode, bool]:
    """Compute settings write access mode using the exact PUT/DELETE/POST test policy."""
    if principal is None or context is None:
        return "forbidden", False
    write_policy = ROUTE_AUTH_POLICIES[("PUT", "/api/v1/settings/providers/{provider_key}")]
    try:
        check_scope_and_role(principal, write_policy, cfg=cfg)
    except IdentityAuthError:
        return "forbidden", False
    if not is_governance_role_allowed(principal, context, write_policy):
        return "forbidden", False
    if principal.auth_source == "oidc_bearer":
        return "oidc_governance", True
    return "settings_token_required", True


async def resolve_request_account_context(
    request: Request,
    session: AsyncSession,
) -> AccountContext:
    """Authenticate, enforce Desktop scope & governance role, and resolve AccountContext."""
    policy: RouteAuthPolicy | None = getattr(request.state, "route_auth_policy", None)
    if policy is None:
        raise ApiProblem(
            status=403,
            code="desktop-token-scope-denied",
            title="Scope denied",
            detail="This endpoint has no declared Desktop scope.",
        )

    try:
        principal = await authenticate_principal_for_request(request, session)
        _allowed, used_transition = check_scope_and_role(principal, policy, cfg=settings)
    except IdentityAuthError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            reason=exc.reason,
            headers=exc.headers,
        ) from exc

    # Web sessions strictly derive tenant from session.current_tenant_id (never client header).
    billing_header = (
        None
        if principal.auth_source == "web_session"
        else request.headers.get(BILLING_ACCOUNT_HEADER.lower())
    )
    was_in_tx = session.in_transaction()
    try:
        context = await resolve_account_context(
            session,
            principal,
            billing_account_header=billing_header,
        )
    except TenantContextError as exc:
        if not was_in_tx and session.in_transaction():
            await session.rollback()
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=str(exc),
        ) from exc
    if not was_in_tx and session.in_transaction():
        # End the read-only lookup autobegin so route handlers can open session.begin().
        await session.rollback()

    if not is_governance_role_allowed(principal, context, policy):
        raise ApiProblem(
            status=403,
            code="ROLE_FORBIDDEN",
            title="Role forbidden",
            detail="Governance writes require owner or billing_admin role.",
        )

    if used_transition:
        hash_key = resolve_identity_hash_key(settings)
        audit_ctx = build_audit_request_context(request, hash_key=hash_key)
        if not session.in_transaction():
            async with session.begin():
                await IdentityRepository(session).append_audit_event(
                    event_type="desktop.governance.transition_scope_used",
                    issuer=principal.issuer or "internal",
                    sub_hash=principal.sub_audit_hash
                    or sha256_subject_audit_hash(principal.actor_id),
                    email_verified=principal.email_verified,
                    account_id=context.account_id,
                    ip_hash=audit_ctx.ip_hash,
                    device_hash=audit_ctx.device_hash,
                    ua_hash=audit_ctx.ua_hash,
                    decision="linked",
                    reason="d71_transition_commerce_read",
                )
        else:
            await IdentityRepository(session).append_audit_event(
                event_type="desktop.governance.transition_scope_used",
                issuer=principal.issuer or "internal",
                sub_hash=principal.sub_audit_hash
                or sha256_subject_audit_hash(principal.actor_id),
                email_verified=principal.email_verified,
                account_id=context.account_id,
                ip_hash=audit_ctx.ip_hash,
                device_hash=audit_ctx.device_hash,
                ua_hash=audit_ctx.ua_hash,
                decision="linked",
                reason="d71_transition_commerce_read",
            )

    request.state.account_context = context
    return context


async def get_account_context(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AsyncIterator[AccountContext]:
    """Resolve and bind the authoritative tenant/account context for a request."""
    context = await resolve_request_account_context(request, session)
    bind_session_tenant(session, context.tenant_id)
    with tenant_scope(context.tenant_id):
        yield context


AccountContextDependency = Annotated[AccountContext, Depends(get_account_context)]
