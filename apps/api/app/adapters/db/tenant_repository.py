from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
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
