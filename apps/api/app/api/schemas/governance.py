from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.domain.governance.signoff import (
    AssetKind,
    GovernanceSignoff,
    SignoffTargetKind,
    SignoffVerdict,
)


class GovernanceSignoffInput(BaseModel):
    """Input payload for creating an immutable three-party governance signoff record."""

    model_config = ConfigDict(extra="forbid")

    review_number: str = Field(min_length=12, max_length=64)
    candidate_slug: str = Field(min_length=1, max_length=128)
    asset_kind: AssetKind
    engine_interface_version: str = Field(min_length=3, max_length=64)
    submitted_by: str = Field(min_length=2, max_length=128)
    verified_by: str = Field(min_length=2, max_length=128)
    gates: dict[str, bool] = Field(min_length=5)
    verdict: SignoffVerdict
    target_kind: SignoffTargetKind | None = None
    target_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=4000)


class GovernanceSignoffOutput(BaseModel):
    """Immutable governance signoff output aligned with the review record contract."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    kind: Literal["official_review_record"] = "official_review_record"
    review_number: str
    candidate_slug: str
    asset_kind: AssetKind
    engine_interface_version: str
    submitted_by: str
    verified_by: str
    decided_by: str
    gates: dict[str, bool]
    verdict: SignoffVerdict
    target_kind: SignoffTargetKind | None
    target_id: UUID | None
    notes: str | None
    canonical_version: str
    record_digest: str
    created_at: datetime


def governance_signoff_output(item: GovernanceSignoff) -> GovernanceSignoffOutput:
    return GovernanceSignoffOutput(
        id=item.id,
        kind="official_review_record",
        review_number=item.review_number,
        candidate_slug=item.candidate_slug,
        asset_kind=item.asset_kind,
        engine_interface_version=item.engine_interface_version,
        submitted_by=item.submitted_by,
        verified_by=item.verified_by,
        decided_by=item.decided_by,
        gates=dict(item.gates),
        verdict=item.verdict,
        target_kind=item.target_kind,
        target_id=item.target_id,
        notes=item.notes,
        canonical_version=item.canonical_version.value,
        record_digest=item.record_digest,
        created_at=item.created_at,
    )
