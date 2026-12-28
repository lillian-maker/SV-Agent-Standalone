"""Commit-free PostgreSQL repositories for MCP credentials, quotes, runs, uploads, appeals, and audit logs."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import (
    SYSTEM_QUERY_EXECUTION_OPTION,
    resolve_session_tenant,
)

from .models import (
    McpApiKeyRecord,
    McpAppealRecord,
    McpAuditEventRecord,
    McpKeyMonthlyUsageRecord,
    McpQuoteRecord,
    McpRunRecord,
    McpUploadRecord,
)


def utc_month_string(now: datetime | None = None) -> str:
    current = (now or datetime.now(UTC)).astimezone(UTC)
    return current.strftime("%Y-%m")


class McpCredentialRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_key_hash(self, key_hash: str) -> McpApiKeyRecord | None:
        return await self._session.scalar(
            select(McpApiKeyRecord)
            .where(McpApiKeyRecord.key_hash == key_hash)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def get_by_key_id_system(self, key_id: str) -> McpApiKeyRecord | None:
        return await self._session.scalar(
            select(McpApiKeyRecord)
            .where(McpApiKeyRecord.key_id == key_id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def add_key(self, record: McpApiKeyRecord) -> McpApiKeyRecord:
        self._session.add(record)
        await self._session.flush()
        return record

    async def revoke_key(
        self,
        key_id: str,
        *,
        reason: str,
        now: datetime | None = None,
    ) -> McpApiKeyRecord | None:
        rec = await self.get_by_key_id_system(key_id)
        if rec is None:
            return None
        current = now or datetime.now(UTC)
        if rec.revoked_at is None:
            rec.revoked_at = current
            rec.revoked_reason = reason[:128]
            rec.updated_at = current
            await self._session.flush()
        return rec

    async def list_keys_for_tenant(self, tenant_id: UUID) -> list[McpApiKeyRecord]:
        rows = await self._session.scalars(
            select(McpApiKeyRecord)
            .where(McpApiKeyRecord.tenant_id == tenant_id)
            .order_by(McpApiKeyRecord.created_at.desc())
        )
        return list(rows)


class McpQuoteRunRepository:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def add_upload(self, record: McpUploadRecord) -> McpUploadRecord:
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_upload(self, file_id: str) -> McpUploadRecord | None:
        return await self._session.scalar(
            select(McpUploadRecord).where(
                McpUploadRecord.tenant_id == self._tenant_id,
                McpUploadRecord.file_id == file_id,
            )
        )

    async def list_uploads(self, file_ids: list[str]) -> list[McpUploadRecord]:
        if not file_ids:
            return []
        rows = await self._session.scalars(
            select(McpUploadRecord).where(
                McpUploadRecord.tenant_id == self._tenant_id,
                McpUploadRecord.file_id.in_(file_ids),
            )
        )
        return list(rows)

    async def add_quote(self, record: McpQuoteRecord) -> McpQuoteRecord:
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_quote_for_update(self, quote_id: str) -> McpQuoteRecord | None:
        return await self._session.scalar(
            select(McpQuoteRecord)
            .where(
                McpQuoteRecord.tenant_id == self._tenant_id,
                McpQuoteRecord.quote_id == quote_id,
            )
            .with_for_update()
        )

    async def add_run(self, record: McpRunRecord) -> McpRunRecord:
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_run(self, run_id: str, *, for_update: bool = False) -> McpRunRecord | None:
        stmt = select(McpRunRecord).where(
            McpRunRecord.tenant_id == self._tenant_id,
            McpRunRecord.run_id == run_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return await self._session.scalar(stmt)

    async def list_in_flight_runs(self) -> list[McpRunRecord]:
        rows = await self._session.scalars(
            select(McpRunRecord).where(
                McpRunRecord.tenant_id == self._tenant_id,
                McpRunRecord.status.in_(
                    ("queued", "running", "waiting_user", "awaiting_acceptance")
                ),
            )
        )
        return list(rows)

    async def get_key_monthly_usage(self, key_id: str, utc_month: str) -> int:
        row = await self._session.scalar(
            select(McpKeyMonthlyUsageRecord).where(
                McpKeyMonthlyUsageRecord.tenant_id == self._tenant_id,
                McpKeyMonthlyUsageRecord.key_id == key_id,
                McpKeyMonthlyUsageRecord.utc_month == utc_month,
            )
        )
        if row is None:
            return 0
        return int(row.reserved_credits) + int(row.settled_credits)

    async def reserve_key_monthly_usage(
        self,
        *,
        key_id: str,
        utc_month: str,
        credits: int,
        now: datetime | None = None,
    ) -> int:
        if credits <= 0:
            return await self.get_key_monthly_usage(key_id, utc_month)
        current = now or datetime.now(UTC)
        stmt = (
            pg_insert(McpKeyMonthlyUsageRecord)
            .values(
                id=uuid4(),
                tenant_id=self._tenant_id,
                key_id=key_id,
                utc_month=utc_month,
                reserved_credits=credits,
                settled_credits=0,
                updated_at=current,
            )
            .on_conflict_do_update(
                constraint="uq_mcp_key_monthly_usage_key_month",
                set_={
                    "reserved_credits": McpKeyMonthlyUsageRecord.reserved_credits + credits,
                    "updated_at": current,
                },
            )
            .returning(
                McpKeyMonthlyUsageRecord.reserved_credits
                + McpKeyMonthlyUsageRecord.settled_credits
            )
        )
        total = await self._session.scalar(stmt)
        await self._session.flush()
        return int(total or credits)


class McpAppealRepository:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def get_for_run(self, run_id: str, *, for_update: bool = False) -> McpAppealRecord | None:
        stmt = select(McpAppealRecord).where(
            McpAppealRecord.tenant_id == self._tenant_id,
            McpAppealRecord.run_id == run_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return await self._session.scalar(stmt)

    async def get_by_id_system(
        self, appeal_id: str, *, for_update: bool = False
    ) -> McpAppealRecord | None:
        stmt = (
            select(McpAppealRecord)
            .where(McpAppealRecord.appeal_id == appeal_id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        if for_update:
            stmt = stmt.with_for_update()
        return await self._session.scalar(stmt)

    async def add_appeal(self, record: McpAppealRecord) -> McpAppealRecord:
        self._session.add(record)
        await self._session.flush()
        return record


async def append_mcp_audit_event(
    session: AsyncSession,
    *,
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
    ip_hash: str | None,
    occurred_at: datetime | None = None,
) -> McpAuditEventRecord:
    record = McpAuditEventRecord(
        id=uuid4(),
        request_id=request_id[:128],
        actor_id=actor_id[:255] if actor_id else None,
        credential_path=credential_path,
        credential_id=credential_id[:128] if credential_id else None,
        purpose=purpose[:32] if purpose else None,
        account_id=account_id,
        tenant_id=tenant_id,
        action=action[:64],
        workflow_slug=workflow_slug[:64] if workflow_slug else None,
        run_id=run_id[:64] if run_id else None,
        http_status=int(http_status),
        result=result,
        error_code=error_code[:64] if error_code else None,
        ip_hash=ip_hash[:64] if ip_hash else None,
        occurred_at=occurred_at or datetime.now(UTC),
    )
    session.add(record)
    await session.flush()
    return record


async def find_expired_unappealed_runs(
    session: AsyncSession,
    *,
    now: datetime,
    limit: int = 100,
) -> list[McpRunRecord]:
    stmt = (
        select(McpRunRecord)
        .where(
            McpRunRecord.status == "awaiting_acceptance",
            McpRunRecord.appeal_deadline.is_not(None),
            McpRunRecord.appeal_deadline <= now,
        )
        .order_by(McpRunRecord.appeal_deadline.asc())
        .limit(limit)
        .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        .with_for_update(skip_locked=True)
    )
    return list(await session.scalars(stmt))


async def mark_run_auto_accepted(
    session: AsyncSession,
    *,
    run_id: str,
    now: datetime,
) -> int:
    stmt = (
        update(McpRunRecord)
        .where(
            McpRunRecord.run_id == run_id,
            McpRunRecord.status == "awaiting_acceptance",
        )
        .values(
            status="accepted",
            accepted_at=now,
            accepted_by_actor_id="system:appeal_window_expired",
            updated_at=now,
        )
        .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
    )
    res: Any = await session.execute(stmt)
    return int(res.rowcount or 0)
