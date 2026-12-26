from __future__ import annotations

from uuid import UUID

import pytest

from app.domain.governance.signoff import (
    compute_signoff_digest,
    validate_signoff_fields,
)
from app.domain.sv_agent.errors import SeparationOfDutiesViolation, SignoffActorInvalid
from tests.contracts.loader import build_validator, load_schema


def _official_validator():
    schema = load_schema("docs/contracts/schemas/sage-governance-signoff-v1.schema.json")
    return build_validator(
        {
            "$schema": schema["$schema"],
            "$defs": schema["$defs"],
            "$ref": "#/$defs/OfficialReviewRecord",
        }
    )


def _valid_gates() -> dict[str, bool]:
    return {
        "schema_valid": True,
        "security_checked": True,
        "tenant_isolated": True,
        "regression_green": True,
        "audit_trail_ready": True,
    }


def test_valid_official_review_record_matches_soul_contract() -> None:
    record = validate_signoff_fields(
        review_number="ORV-20261226-M26-01",
        candidate_slug="scope-replay-sod",
        asset_kind="workflow",
        engine_interface_version="v1.4.0",
        submitted_by="usr-producer-001",
        verified_by="usr-verifier-002",
        decided_by="usr-decider-003",
        gates=_valid_gates(),
        verdict="publish",
        target_kind="sv_task",
        target_id=UUID("00000000-0000-0000-0000-000000000901"),
    )
    validator = _official_validator()
    errors = list(validator.iter_errors(record))
    assert errors == []
    digest = compute_signoff_digest(record)
    assert len(digest) == 64


@pytest.mark.parametrize(
    ("submitted_by", "verified_by", "decided_by"),
    [
        ("usr-a", "usr-a", "usr-c"),
        ("usr-a", "usr-b", "usr-a"),
        ("usr-a", "usr-b", "usr-b"),
        ("usr-a", "usr-a", "usr-a"),
    ],
)
def test_three_way_separation_rejects_any_duplicate_identity(
    submitted_by: str,
    verified_by: str,
    decided_by: str,
) -> None:
    with pytest.raises(SeparationOfDutiesViolation):
        validate_signoff_fields(
            review_number="ORV-20261226-DUP-01",
            candidate_slug="scope-replay-sod",
            asset_kind="workflow",
            engine_interface_version="v1.4.0",
            submitted_by=submitted_by,
            verified_by=verified_by,
            decided_by=decided_by,
            gates=_valid_gates(),
            verdict="publish",
        )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"review_number": "BAD-2026"},
        {"candidate_slug": "Upper_Case"},
        {"asset_kind": "unknown_kind"},
        {"engine_interface_version": "v1"},
        {"verdict": "approved"},
        {"gates": {"g1": True, "g2": True, "g3": True, "g4": True}},
        {"target_kind": "sv_task", "target_id": None},
    ],
)
def test_validate_signoff_fields_rejects_contract_violations(kwargs: dict[str, object]) -> None:
    base: dict[str, object] = {
        "review_number": "ORV-20261226-VAL-01",
        "candidate_slug": "scope-replay-sod",
        "asset_kind": "workflow",
        "engine_interface_version": "v1.4.0",
        "submitted_by": "usr-producer-001",
        "verified_by": "usr-verifier-002",
        "decided_by": "usr-decider-003",
        "gates": _valid_gates(),
        "verdict": "publish",
    }
    base.update(kwargs)
    with pytest.raises((ValueError, SignoffActorInvalid)):
        validate_signoff_fields(**base)  # type: ignore[arg-type]
