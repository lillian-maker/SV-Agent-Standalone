"""PostgreSQL-backed idempotency helper for Studio write endpoints (B3 / ADR 0021)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.studio_models import StudioIdempotencyRecord
from app.domain.common.canonical import canonical_digest


class StudioIdempotencyConflictError(Exception):
    code = "IDEMPOTENCY_CONFLICT"


async def lookup_idempotency_record(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    operation: str,
    idempotency_key: str,
    request_payload: Any,
    now: datetime | None = None,
) -> tuple[int, dict[str, Any]] | None:
    current = now or datetime.now(UTC)
    # Serialize concurrent requests sharing the same (tenant, operation, idempotency_key)
    # so the second caller waits for commit and replays the original response without 500.
    await session.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtext(f"studio_idem:{tenant_id}:{operation}:{idempotency_key}")
            )
        )
    )
    await session.execute(
        delete(StudioIdempotencyRecord).where(
            StudioIdempotencyRecord.tenant_id == tenant_id,
            StudioIdempotencyRecord.expires_at <= current,
        )
    )
    digest = canonical_digest(request_payload)
    record = await session.scalar(
        select(StudioIdempotencyRecord).where(
            StudioIdempotencyRecord.tenant_id == tenant_id,
            StudioIdempotencyRecord.operation == operation,
            StudioIdempotencyRecord.idempotency_key == idempotency_key,
        )
    )
    if record is None:
        return None
    if record.request_digest != digest:
        raise StudioIdempotencyConflictError(
            "Idempotency-Key was already used with different request content."
        )
    return int(record.response_status), dict(record.response_body or {})


async def store_idempotency_record(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    operation: str,
    idempotency_key: str,
    request_payload: Any,
    response_status: int,
    response_body: dict[str, Any],
    ttl_hours: int = 24,
    now: datetime | None = None,
) -> None:
    current = now or datetime.now(UTC)
    session.add(
        StudioIdempotencyRecord(
            id=uuid4(),
            tenant_id=tenant_id,
            operation=operation,
            idempotency_key=idempotency_key,
            request_digest=canonical_digest(request_payload),
            response_status=int(response_status),
            response_body=response_body,
            expires_at=current + timedelta(hours=max(1, ttl_hours)),
            created_at=current,
        )
    )
    await session.flush()
