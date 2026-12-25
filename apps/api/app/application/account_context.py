from __future__ import annotations

from typing import cast
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_repository import TenantRepository
from app.domain.tenancy import (
    AccountContext,
    AccountContextRequiredError,
    AccountForbiddenError,
    AccountMismatchError,
    AccountUnavailableError,
    AuthenticatedPrincipal,
    TenantKind,
    TenantRole,
)


async def resolve_account_context(
    session: AsyncSession,
    principal: AuthenticatedPrincipal | None,
    *,
    billing_account_header: str | None = None,
) -> AccountContext:
    """Single authoritative account/tenant resolution entrypoint (D-70 / D-86 #24).

    Never falls back to any default or legacy tenant.
    """
    if principal is None:
        raise AccountContextRequiredError("Authenticated principal is required.")

    parsed_billing_id: UUID | None = None
    if billing_account_header is not None and billing_account_header.strip():
        try:
            parsed_billing_id = UUID(billing_account_header.strip())
        except ValueError as exc:
            raise AccountContextRequiredError(
                "X-Billing-Account must be a valid UUID."
            ) from exc

    repo = TenantRepository(session)
    tenant = None
    if principal.credential_tenant_id is not None:
        tenant = await repo.get_tenant(principal.credential_tenant_id)
    elif parsed_billing_id is not None:
        tenant = await repo.get_tenant_by_billing_account(parsed_billing_id)
    else:
        raise AccountContextRequiredError(
            "Explicit tenant or X-Billing-Account context is required."
        )

    if tenant is None or tenant.status != "active":
        raise AccountUnavailableError("The requested tenant account is unavailable.")

    if parsed_billing_id is not None and tenant.billing_account_id != parsed_billing_id:
        raise AccountMismatchError(
            "X-Billing-Account does not match the authenticated tenant."
        )

    role: TenantRole | None = principal.credential_role
    if principal.user_id is not None:
        membership = await repo.get_active_membership(tenant.id, principal.user_id)
        if membership is None:
            raise AccountForbiddenError(
                "The user is not an active member of this tenant."
            )
        role = cast(TenantRole, membership.role)

    return AccountContext(
        tenant_id=tenant.id,
        tenant_kind=cast(TenantKind, tenant.kind),
        tenant_name=tenant.name,
        role=role,
        account_id=tenant.billing_account_id,
        user_id=principal.user_id,
        auth_source=principal.auth_source,
    )
