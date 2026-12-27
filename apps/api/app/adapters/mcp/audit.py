"""Independent-transaction audit writer for all `/mcp/v1` calls and deliverable downloads."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.identity.hashing import hash_ip, resolve_identity_hash_key
from app.settings import Settings

from .repository import append_mcp_audit_event


async def commit_mcp_audit_event(
    session: object,
    *,
    cfg: Settings,
    request_id: str,
    actor_id: str | None,
    credential_path: str,
    credential_id: str | None,
    purpose: str | None,
    account_id: UUID | None,
    tenant_id: UUID | None,
    action: str,
    workflow_slug: str | None,
    run_id: str | None,
    http_status: int,
    result: str,
    error_code: str | None,
    client_ip: str | None,
) -> None:
    """Persist one append-only audit row in a dedicated transaction.

    Rolling back an unsuccessful business transaction happens BEFORE this runs so failed,
    refused, rate-limited, and revoked requests ALWAYS leave an immutable audit trail.
    """
    if not isinstance(session, AsyncSession):
        return
    if session.in_transaction():
        # Safety net if caller left an aborted transaction around.
        await session.rollback()

    hash_key = resolve_identity_hash_key(cfg)
    ip_digest = hash_ip(hash_key, client_ip) if client_ip else None
    async with session.begin():
        await append_mcp_audit_event(
            session,
            request_id=request_id,
            actor_id=actor_id,
            credential_path=credential_path,
            credential_id=credential_id,
            purpose=purpose,
            account_id=account_id,
            tenant_id=tenant_id,
            action=action,
            workflow_slug=workflow_slug,
            run_id=run_id,
            http_status=http_status,
            result=result,
            error_code=error_code,
            ip_hash=ip_digest,
            occurred_at=datetime.now(UTC),
        )
