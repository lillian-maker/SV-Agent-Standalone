from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from app.domain.common.canonical import CanonicalJsonVersion, canonical_digest
from app.domain.sv_agent.errors import SeparationOfDutiesViolation, SignoffActorInvalid

AssetKind = Literal[
    "workflow",
    "workbench",
    "skill",
    "knowledge_base",
    "extension_package",
    "tool_service",
]
SignoffVerdict = Literal["publish", "reject", "needs_rework"]
SignoffTargetKind = Literal["video_project", "sv_task", "supply_candidate"]

ASSET_KINDS: frozenset[str] = frozenset(
    {"workflow", "workbench", "skill", "knowledge_base", "extension_package", "tool_service"}
)
SIGNOFF_VERDICTS: frozenset[str] = frozenset({"publish", "reject", "needs_rework"})
TARGET_KINDS: frozenset[str] = frozenset({"video_project", "sv_task", "supply_candidate"})

REVIEW_NUMBER_RE = re.compile(r"^ORV-\d{8}-[A-Z0-9-]+$")
CANDIDATE_SLUG_RE = re.compile(r"^[a-z0-9-]+$")


def assert_three_way_separation(
    *,
    submitted_by: str,
    verified_by: str,
    decided_by: str,
) -> None:
    """Enforce INV-08 pairwise distinctness across producer, verifier, and decider."""
    for name, value in (
        ("submitted_by", submitted_by),
        ("verified_by", verified_by),
        ("decided_by", decided_by),
    ):
        if not isinstance(value, str) or len(value.strip()) < 2:
            raise SignoffActorInvalid(f"{name} must be a valid non-empty user identifier")
    if len({submitted_by, verified_by, decided_by}) != 3:
        raise SeparationOfDutiesViolation(
            "submitted_by, verified_by, and decided_by must be three distinct identities"
        )


def assert_two_way_separation(
    *,
    producer: str,
    reviewer: str,
) -> None:
    """Enforce INV-08 non-self-review between producer and reviewer."""
    if producer and reviewer and producer == reviewer:
        raise SeparationOfDutiesViolation(
            "producer and reviewer must be distinct identities"
        )


@dataclass(frozen=True, slots=True)
class GovernanceSignoff:
    id: UUID
    tenant_id: UUID
    review_number: str
    candidate_slug: str
    asset_kind: AssetKind
    engine_interface_version: str
    submitted_by: str
    verified_by: str
    decided_by: str
    gates: dict[str, bool]
    verdict: SignoffVerdict
    record_digest: str
    canonical_version: CanonicalJsonVersion
    created_at: datetime
    target_kind: SignoffTargetKind | None = None
    target_id: UUID | None = None
    notes: str | None = None

    def to_official_review_record(self) -> dict[str, Any]:
        """Serialize strictly to sage-governance-signoff-v1 OfficialReviewRecord shape."""
        return {
            "kind": "official_review_record",
            "review_number": self.review_number,
            "candidate_slug": self.candidate_slug,
            "asset_kind": self.asset_kind,
            "engine_interface_version": self.engine_interface_version,
            "submitted_by": self.submitted_by,
            "verified_by": self.verified_by,
            "decided_by": self.decided_by,
            "gates": dict(self.gates),
            "verdict": self.verdict,
        }


def validate_signoff_fields(
    *,
    review_number: str,
    candidate_slug: str,
    asset_kind: str,
    engine_interface_version: str,
    submitted_by: str,
    verified_by: str,
    decided_by: str,
    gates: dict[str, bool],
    verdict: str,
    target_kind: str | None = None,
    target_id: UUID | None = None,
) -> dict[str, Any]:
    if not REVIEW_NUMBER_RE.fullmatch(review_number):
        raise ValueError("review_number does not match required format")
    if not CANDIDATE_SLUG_RE.fullmatch(candidate_slug):
        raise ValueError("candidate_slug must be lowercase alphanumeric and hyphens")
    if asset_kind not in ASSET_KINDS:
        raise ValueError("asset_kind is invalid")
    if len(engine_interface_version.strip()) < 3:
        raise ValueError("engine_interface_version must be at least 3 characters")
    if verdict not in SIGNOFF_VERDICTS:
        raise ValueError("verdict is invalid")
    if (target_kind is None) != (target_id is None):
        raise ValueError("target_kind and target_id must be provided together")
    if target_kind is not None and target_kind not in TARGET_KINDS:
        raise ValueError("target_kind is invalid")
    if not isinstance(gates, dict) or len(gates) < 5 or not all(
        isinstance(k, str) and bool(k) and isinstance(v, bool) for k, v in gates.items()
    ):
        raise ValueError("gates must contain at least 5 boolean gate entries")
    assert_three_way_separation(
        submitted_by=submitted_by,
        verified_by=verified_by,
        decided_by=decided_by,
    )
    return {
        "kind": "official_review_record",
        "review_number": review_number,
        "candidate_slug": candidate_slug,
        "asset_kind": asset_kind,
        "engine_interface_version": engine_interface_version,
        "submitted_by": submitted_by,
        "verified_by": verified_by,
        "decided_by": decided_by,
        "gates": dict(gates),
        "verdict": verdict,
    }


def compute_signoff_digest(official_record: dict[str, Any]) -> str:
    return canonical_digest(official_record, version=CanonicalJsonVersion.STRICT_V2)
