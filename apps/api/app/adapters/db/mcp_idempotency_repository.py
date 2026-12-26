"""Commit-free PostgreSQL repository for tenant-scoped MCP idempotency records (CF-01)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, null, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.mcp_idempotency_models import McpIdempotencyRecord
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.domain.common.safe_projection import assert_safe_projection_value


class McpIdempotencyRepository:
    """Tenant-isolated atomic pre-claim repository for `sage_run` idempotency."""

    async def delete_expired_key(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        idempotency_key: str,
        now: datetime,
    ) -> None:
        resolved_tenant = resolve_session_tenant(session, tenant_id)
        await session.execute(
            delete(McpIdempotencyRecord).where(
                McpIdempotencyRecord.tenant_id == resolved_tenant,
                McpIdempotencyRecord.idempotency_key == idempotency_key,
                McpIdempotencyRecord.expires_at <= now,
            )
        )

    async def try_claim(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        idempotency_key: str,
        quote_id: str,
        now: datetime,
        expires_at: datetime,
    ) -> UUID | None:
        resolved_tenant = resolve_session_tenant(session, tenant_id)
        stmt = (
            pg_insert(McpIdempotencyRecord)
            .values(
                id=uuid4(),
                tenant_id=resolved_tenant,
                idempotency_key=idempotency_key,
                quote_id=quote_id,
                status="pending",
                run_id=None,
                response_payload=null(),
                created_at=now,
                updated_at=now,
                expires_at=expires_at,
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "idempotency_key"],
            )
            .returning(McpIdempotencyRecord.id)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_key(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        idempotency_key: str,
    ) -> McpIdempotencyRecord | None:
        resolved_tenant = resolve_session_tenant(session, tenant_id)
        stmt = (
            select(McpIdempotencyRecord)
            .where(
                McpIdempotencyRecord.tenant_id == resolved_tenant,
                McpIdempotencyRecord.idempotency_key == idempotency_key,
            )
            .execution_options(populate_existing=True)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def mark_completed(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        record_id: UUID,
        run_id: str,
        response_payload: dict[str, Any],
        now: datetime,
    ) -> None:
        resolved_tenant = resolve_session_tenant(session, tenant_id)
        assert_safe_projection_value(
            response_payload,
            message="MCP idempotency response_payload contains sensitive value",
        )
        await session.execute(
            update(McpIdempotencyRecord)
            .where(
                McpIdempotencyRecord.id == record_id,
                McpIdempotencyRecord.tenant_id == resolved_tenant,
                McpIdempotencyRecord.status == "pending",
            )
            .values(
                status="completed",
                run_id=run_id,
                response_payload=dict(response_payload),
                updated_at=now,
            )
        )

    async def release_pending(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        record_id: UUID,
    ) -> None:
        resolved_tenant = resolve_session_tenant(session, tenant_id)
        await session.execute(
            delete(McpIdempotencyRecord).where(
                McpIdempotencyRecord.id == record_id,
                McpIdempotencyRecord.tenant_id == resolved_tenant,
                McpIdempotencyRecord.status == "pending",
            )
        )
