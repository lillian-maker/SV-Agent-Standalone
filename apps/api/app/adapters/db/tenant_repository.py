from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION
from app.adapters.db.tenant_models import (
    OrgUnitRecord,
    TenantMembershipRecord,
    TenantRecord,
)


class TenantRepository:
    """Commit-free repository for governance tenant tables (system/auth resolution)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_tenant(self, tenant_id: UUID) -> TenantRecord | None:
        return await self._session.scalar(
            select(TenantRecord)
            .where(TenantRecord.id == tenant_id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def get_tenant_by_billing_account(
        self, billing_account_id: UUID
    ) -> TenantRecord | None:
        return await self._session.scalar(
            select(TenantRecord)
            .where(TenantRecord.billing_account_id == billing_account_id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def get_membership(
        self, tenant_id: UUID, user_id: str
    ) -> TenantMembershipRecord | None:
        return await self._session.scalar(
            select(TenantMembershipRecord)
            .where(
                TenantMembershipRecord.tenant_id == tenant_id,
                TenantMembershipRecord.user_id == user_id,
            )
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def get_active_membership(
        self, tenant_id: UUID, user_id: str
    ) -> TenantMembershipRecord | None:
        return await self._session.scalar(
            select(TenantMembershipRecord)
            .where(
                TenantMembershipRecord.tenant_id == tenant_id,
                TenantMembershipRecord.user_id == user_id,
                TenantMembershipRecord.status == "active",
            )
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )

    async def list_active_memberships_with_tenants(
        self, user_id: str
    ) -> list[tuple[TenantMembershipRecord, TenantRecord]]:
        stmt = (
            select(TenantMembershipRecord, TenantRecord)
            .join(TenantRecord, TenantRecord.id == TenantMembershipRecord.tenant_id)
            .where(
                TenantMembershipRecord.user_id == user_id,
                TenantMembershipRecord.status == "active",
                TenantRecord.status == "active",
            )
            .order_by(TenantRecord.created_at.asc(), TenantRecord.id.asc())
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        rows = (await self._session.execute(stmt)).all()
        return [(row[0], row[1]) for row in rows]

    async def revoke_all_memberships_for_user(self, user_id: str) -> int:
        result = await self._session.execute(
            update(TenantMembershipRecord)
            .where(
                TenantMembershipRecord.user_id == user_id,
                TenantMembershipRecord.status != "revoked",
            )
            .values(status="revoked", updated_at=datetime.now(UTC))
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def create_tenant(
        self,
        *,
        tenant_id: UUID,
        kind: str,
        name: str,
        status: str = "active",
        billing_account_id: UUID | None = None,
    ) -> TenantRecord:
        record = TenantRecord(
            id=tenant_id,
            kind=kind,
            name=name,
            status=status,
            billing_account_id=billing_account_id,
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def add_org_unit(
        self,
        *,
        org_unit_id: UUID,
        tenant_id: UUID,
        name: str,
        parent_id: UUID | None = None,
    ) -> OrgUnitRecord:
        record = OrgUnitRecord(
            id=org_unit_id,
            tenant_id=tenant_id,
            parent_id=parent_id,
            name=name,
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def add_membership(
        self,
        *,
        membership_id: UUID,
        tenant_id: UUID,
        user_id: str,
        role: str,
        status: str = "active",
        org_unit_id: UUID | None = None,
    ) -> TenantMembershipRecord:
        record = TenantMembershipRecord(
            id=membership_id,
            tenant_id=tenant_id,
            user_id=user_id,
            role=role,
            status=status,
            org_unit_id=org_unit_id,
        )
        self._session.add(record)
        await self._session.flush()
        return record
