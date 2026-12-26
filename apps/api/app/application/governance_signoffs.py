from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.governance_repository import GovernanceSignoffRepository
from app.domain.governance.signoff import (
    AssetKind,
    GovernanceSignoff,
    SignoffTargetKind,
    SignoffVerdict,
    compute_signoff_digest,
    validate_signoff_fields,
)
from app.domain.sv_agent.errors import (
    IdempotencyConflict,
    SignoffActorInvalid,
    SignoffNotFound,
)


@dataclass(frozen=True, slots=True)
class CreateGovernanceSignoffCommand:
    review_number: str
    candidate_slug: str
    asset_kind: AssetKind
    engine_interface_version: str
    submitted_by: str
    verified_by: str
    decided_by: str
    gates: dict[str, bool]
    verdict: SignoffVerdict
    target_kind: SignoffTargetKind | None = None
    target_id: UUID | None = None
    notes: str | None = None


class GovernanceSignoffService:
    """Application service enforcing INV-08 and M2-3 identity membership validation."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self._repository = GovernanceSignoffRepository(session, tenant_id=tenant_id)

    async def create(self, command: CreateGovernanceSignoffCommand) -> GovernanceSignoff:
        submitted_by = command.submitted_by.strip()
        verified_by = command.verified_by.strip()
        decided_by = command.decided_by.strip()

        official_record = validate_signoff_fields(
            review_number=command.review_number,
            candidate_slug=command.candidate_slug,
            asset_kind=command.asset_kind,
            engine_interface_version=command.engine_interface_version,
            submitted_by=submitted_by,
            verified_by=verified_by,
            decided_by=decided_by,
            gates=command.gates,
            verdict=command.verdict,
            target_kind=command.target_kind,
            target_id=command.target_id,
        )

        # Constraint #1: submitted_by and verified_by MUST be real active members of this tenant.
        for label, actor_id in (
            ("submitted_by", submitted_by),
            ("verified_by", verified_by),
            ("decided_by", decided_by),
        ):
            if not await self._repository.is_active_tenant_member(actor_id):
                raise SignoffActorInvalid(
                    f"{label} must be an active identity member of the current tenant"
                )

        if await self._repository.exists_review_number(command.review_number):
            raise IdempotencyConflict("A signoff record with this review_number already exists.")

        record_digest = compute_signoff_digest(official_record)
        return await self._repository.add(
            signoff_id=uuid4(),
            review_number=command.review_number,
            candidate_slug=command.candidate_slug,
            asset_kind=command.asset_kind,
            engine_interface_version=command.engine_interface_version,
            submitted_by=submitted_by,
            verified_by=verified_by,
            decided_by=decided_by,
            gates=command.gates,
            verdict=command.verdict,
            record_digest=record_digest,
            target_kind=command.target_kind,
            target_id=command.target_id,
            notes=command.notes.strip() if command.notes else None,
        )

    async def get(self, signoff_id: UUID) -> GovernanceSignoff:
        signoff = await self._repository.get(signoff_id)
        if signoff is None:
            raise SignoffNotFound("The requested signoff record does not exist.")
        return signoff

    async def list_recent(self, *, limit: int = 50) -> tuple[GovernanceSignoff, ...]:
        return await self._repository.list_recent(limit=limit)
