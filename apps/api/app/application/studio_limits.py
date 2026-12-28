"""PostgreSQL-backed tenant rate limits, project concurrency caps, and SSE leases (B3 / ADR 0021)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.studio_models import (
    TenantRateLimitWindowRecord,
    TenantSseConnectionRecord,
)
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord
from app.domain.video.projects import VideoProjectStatus

BUCKET_STUDIO_WRITE = "studio_write"
BUCKET_STUDIO_HIGH_COST = "studio_high_cost"
BUCKET_UPLOADS = "uploads"


@dataclass(frozen=True, slots=True)
class RateLimitExceededError(Exception):
    code: str
    detail: str
    retry_after_seconds: int


async def enforce_tenant_rate_limit(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    bucket_key: str,
    limit: int,
    window_seconds: int = 60,
    now: datetime | None = None,
) -> None:
    """Atomically increment the per-tenant PostgreSQL fixed-window counter.

    Safe across multiple API instances with zero Redis dependency.
    Opportunistically removes expired windows for the same tenant to keep
    the table bounded.
    """
    current = now or datetime.now(UTC)
    epoch = int(current.timestamp())
    window_start_epoch = (epoch // window_seconds) * window_seconds
    window_start = datetime.fromtimestamp(window_start_epoch, tz=UTC)
    window_end = window_start + timedelta(seconds=window_seconds)
    expires_at = window_end + timedelta(seconds=window_seconds)

    # Opportunistic bounded expiry cleanup scoped to this tenant.
    await session.execute(
        delete(TenantRateLimitWindowRecord).where(
            TenantRateLimitWindowRecord.tenant_id == tenant_id,
            TenantRateLimitWindowRecord.expires_at <= current,
        )
    )

    stmt = (
        pg_insert(TenantRateLimitWindowRecord)
        .values(
            tenant_id=tenant_id,
            bucket_key=bucket_key,
            window_start=window_start,
            count=1,
            expires_at=expires_at,
        )
        .on_conflict_do_update(
            index_elements=[
                TenantRateLimitWindowRecord.tenant_id,
                TenantRateLimitWindowRecord.bucket_key,
                TenantRateLimitWindowRecord.window_start,
            ],
            set_={"count": TenantRateLimitWindowRecord.count + 1},
        )
        .returning(TenantRateLimitWindowRecord.count)
    )
    count = int(await session.scalar(stmt) or 1)
    if count > limit:
        retry_after = max(1, math.ceil((window_end - current).total_seconds()))
        raise RateLimitExceededError(
            code="STUDIO_RATE_LIMITED",
            detail=f"Rate limit exceeded for {bucket_key} ({limit}/{window_seconds}s).",
            retry_after_seconds=retry_after,
        )


async def enforce_tenant_rate_limit_committed(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    bucket_key: str,
    limit: int,
    window_seconds: int = 60,
    now: datetime | None = None,
) -> None:
    """Increment and commit the fixed-window rate limit counter BEFORE business logic.

    Ensures 404/409/422/domain failures never roll back the consumed quota while
    keeping idempotency records inside the caller's business transaction.
    """
    if session.in_transaction():
        # Should never happen at route entry; fail closed cleanly by rolling back read autobegin.
        await session.rollback()
    async with session.begin():
        await enforce_tenant_rate_limit(
            session,
            tenant_id=tenant_id,
            bucket_key=bucket_key,
            limit=limit,
            window_seconds=window_seconds,
            now=now,
        )


async def enforce_concurrent_project_limit(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    max_concurrent_projects: int,
    exclude_project_id: UUID | None = None,
) -> None:
    """Enforce max concurrently running projects per tenant under an advisory xact lock."""
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"studio_proj:{tenant_id}")))
    )
    active_shot_projects = (
        select(VideoProjectShotVersionRecord.project_id)
        .join(
            VideoProjectRecord,
            VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
        )
        .where(
            VideoProjectRecord.tenant_id == tenant_id,
            or_(
                VideoProjectShotVersionRecord.status == "generating",
                and_(
                    VideoProjectShotVersionRecord.status == "pending",
                    VideoProjectRecord.batch_id.is_(None),
                ),
            ),
        )
        .distinct()
    )
    conditions = [
        VideoProjectRecord.tenant_id == tenant_id,
        VideoProjectRecord.archived_at.is_(None),
        VideoProjectRecord.cancelled_at.is_(None),
        (
            (VideoProjectRecord.status == VideoProjectStatus.RUNNING.value)
            | VideoProjectRecord.id.in_(active_shot_projects)
        ),
    ]
    if exclude_project_id is not None:
        conditions.append(VideoProjectRecord.id != exclude_project_id)
    active_count = int(
        await session.scalar(
            select(func.count(func.distinct(VideoProjectRecord.id))).where(*conditions)
        )
        or 0
    )
    if active_count >= max_concurrent_projects:
        raise RateLimitExceededError(
            code="CONCURRENT_PROJECT_LIMIT_REACHED",
            detail=(
                f"Tenant already has {active_count} running projects "
                f"(limit {max_concurrent_projects})."
            ),
            retry_after_seconds=10,
        )


async def acquire_sse_connection_lease(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID | None = None,
    batch_id: UUID | None = None,
    session_id: UUID,
    client_ip_hash: str,
    max_concurrent: int,
    ttl_seconds: float,
    now: datetime | None = None,
) -> UUID:
    """Reserve a tenant-scoped SSE connection slot in PostgreSQL (project XOR batch)."""
    if (project_id is None) == (batch_id is None):
        raise ValueError("Exactly one of project_id or batch_id must be provided for SSE lease.")
    current = now or datetime.now(UTC)
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"studio_sse:{tenant_id}")))
    )
    await session.execute(
        delete(TenantSseConnectionRecord).where(
            TenantSseConnectionRecord.tenant_id == tenant_id,
            TenantSseConnectionRecord.expires_at <= current,
        )
    )
    # B8 batch SSE contract: at most 1 active stream lease per batch.
    if batch_id is not None:
        batch_active = int(
            await session.scalar(
                select(func.count(TenantSseConnectionRecord.id)).where(
                    TenantSseConnectionRecord.tenant_id == tenant_id,
                    TenantSseConnectionRecord.batch_id == batch_id,
                    TenantSseConnectionRecord.expires_at > current,
                )
            )
            or 0
        )
        if batch_active >= 1:
            raise RateLimitExceededError(
                code="RATE_LIMITED",
                detail="Only 1 concurrent progress stream is allowed per batch.",
                retry_after_seconds=15,
            )
    active_count = int(
        await session.scalar(
            select(func.count(TenantSseConnectionRecord.id)).where(
                TenantSseConnectionRecord.tenant_id == tenant_id,
                TenantSseConnectionRecord.expires_at > current,
            )
        )
        or 0
    )
    if active_count >= max_concurrent:
        raise RateLimitExceededError(
            code="RATE_LIMITED",
            detail=(
                f"Maximum concurrent progress streams ({max_concurrent}) "
                "reached for this workspace."
            ),
            retry_after_seconds=15,
        )
    lease_id = uuid4()
    expires_at = current + timedelta(seconds=max(5.0, ttl_seconds))
    session.add(
        TenantSseConnectionRecord(
            id=lease_id,
            tenant_id=tenant_id,
            project_id=project_id,
            batch_id=batch_id,
            session_id=session_id,
            client_ip_hash=client_ip_hash,
            connected_at=current,
            heartbeat_at=current,
            expires_at=expires_at,
        )
    )
    await session.flush()
    return lease_id


async def refresh_sse_connection_lease(
    session: AsyncSession,
    *,
    lease_id: UUID,
    tenant_id: UUID,
    ttl_seconds: float,
    now: datetime | None = None,
) -> None:
    current = now or datetime.now(UTC)
    expires_at = current + timedelta(seconds=max(5.0, ttl_seconds))
    await session.execute(
        text(
            "UPDATE tenant_sse_connections "
            "SET heartbeat_at = :now, expires_at = :exp "
            "WHERE id = :lease_id AND tenant_id = :tenant_id"
        ),
        {"now": current, "exp": expires_at, "lease_id": lease_id, "tenant_id": tenant_id},
    )


async def release_sse_connection_lease(
    session: AsyncSession,
    *,
    lease_id: UUID,
    tenant_id: UUID,
) -> None:
    await session.execute(
        delete(TenantSseConnectionRecord).where(
            TenantSseConnectionRecord.id == lease_id,
            TenantSseConnectionRecord.tenant_id == tenant_id,
        )
    )
