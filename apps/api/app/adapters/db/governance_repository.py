from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.governance_models import GovernanceSignoffRecord
from app.adapters.db.identity_models import IdentityUserRecord
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.tenant_models import TenantMembershipRecord
from app.domain.common.canonical import CanonicalJsonVersion
from app.domain.governance.signoff import (
    AssetKind,
    GovernanceSignoff,
    SignoffTargetKind,
    SignoffVerdict,
)


def _to_entity(row: GovernanceSignoffRecord) -> GovernanceSignoff:
    return GovernanceSignoff(
        id=row.id,
        tenant_id=row.tenant_id,
        review_number=row.review_number,
        candidate_slug=row.candidate_slug,
        asset_kind=row.asset_kind,  # type: ignore[arg-type]
        engine_interface_version=row.engine_interface_version,
        submitted_by=row.submitted_by,
        verified_by=row.verified_by,
        decided_by=row.decided_by,
        gates={str(k): bool(v) for k, v in row.gates.items()},
        verdict=row.verdict,  # type: ignore[arg-type]
        record_digest=row.record_digest,
        canonical_version=CanonicalJsonVersion(row.canonical_version),
        created_at=row.created_at,
        target_kind=row.target_kind,  # type: ignore[arg-type]
        target_id=row.target_id,
        notes=row.notes,
    )


class GovernanceSignoffRepository:
    """Commit-free tenant-scoped repository for immutable governance signoff records."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def is_active_tenant_member(self, user_id: str) -> bool:
        """Return True iff *user_id* is an active IdentityUser with active membership here."""
        found = await self._session.scalar(
            select(TenantMembershipRecord.id)
            .join(
                IdentityUserRecord,
                IdentityUserRecord.id == TenantMembershipRecord.user_id,
            )
            .where(
                TenantMembershipRecord.tenant_id == self._tenant_id,
                TenantMembershipRecord.user_id == user_id,
                TenantMembershipRecord.status == "active",
                IdentityUserRecord.status == "active",
                IdentityUserRecord.is_active.is_(True),
            )
            .limit(1)
        )
        return found is not None

    async def exists_review_number(self, review_number: str) -> bool:
        found = await self._session.scalar(
            select(GovernanceSignoffRecord.id)
            .where(
                GovernanceSignoffRecord.tenant_id == self._tenant_id,
                GovernanceSignoffRecord.review_number == review_number,
            )
            .limit(1)
        )
        return found is not None

    async def add(
        self,
        *,
        signoff_id: UUID,
        review_number: str,
        candidate_slug: str,
        asset_kind: AssetKind,
        engine_interface_version: str,
        submitted_by: str,
        verified_by: str,
        decided_by: str,
        gates: dict[str, bool],
        verdict: SignoffVerdict,
        record_digest: str,
        target_kind: SignoffTargetKind | None = None,
        target_id: UUID | None = None,
        notes: str | None = None,
    ) -> GovernanceSignoff:
        row = GovernanceSignoffRecord(
            id=signoff_id,
            tenant_id=self._tenant_id,
            review_number=review_number,
            candidate_slug=candidate_slug,
            asset_kind=asset_kind,
            engine_interface_version=engine_interface_version,
            target_kind=target_kind,
            target_id=target_id,
            submitted_by=submitted_by,
            verified_by=verified_by,
            decided_by=decided_by,
            gates=dict(gates),
            verdict=verdict,
            notes=notes,
            canonical_version=CanonicalJsonVersion.STRICT_V2.value,
            record_digest=record_digest,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return _to_entity(row)

    async def get(self, signoff_id: UUID) -> GovernanceSignoff | None:
        row = await self._session.scalar(
            select(GovernanceSignoffRecord).where(
                GovernanceSignoffRecord.id == signoff_id,
                GovernanceSignoffRecord.tenant_id == self._tenant_id,
            )
        )
        return _to_entity(row) if row is not None else None

    async def list_recent(self, *, limit: int = 50) -> tuple[GovernanceSignoff, ...]:
        rows = (
            await self._session.scalars(
                select(GovernanceSignoffRecord)
                .where(GovernanceSignoffRecord.tenant_id == self._tenant_id)
                .order_by(
                    GovernanceSignoffRecord.created_at.desc(),
                    GovernanceSignoffRecord.id.desc(),
                )
                .limit(limit)
            )
        ).all()
        return tuple(_to_entity(row) for row in rows)
