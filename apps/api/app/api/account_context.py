from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.api.problems import ApiProblem
from app.application.account_context import resolve_account_context
from app.domain.tenancy import (
    AccountContext,
    AuthenticatedPrincipal,
    TenantContextError,
)


async def get_account_context(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AsyncIterator[AccountContext]:
    """Resolve and bind the authoritative tenant/account context for a request."""
    principal: AuthenticatedPrincipal | None = getattr(request.state, "auth_principal", None)
    billing_header = request.headers.get("x-billing-account")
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

    request.state.account_context = context
    bind_session_tenant(session, context.tenant_id)
    with tenant_scope(context.tenant_id):
        yield context


AccountContextDependency = Annotated[AccountContext, Depends(get_account_context)]
