"""Seed the local SV-Agent development database with one realistic needs-decision Task.

The SV-Agent UI (Mission Control, Evidence & Artifacts, Approval & Replay) is
read-only and has only ever rendered empty or error states locally. This
fixture writes one coherent Task whose active Run awaits a human decision on a
frozen ReplicationContract, so populated-state visual verification is possible.

Usage:
    rtk uv run --project apps/api python tools/seed_sv_agent_dev_fixture.py

Safety:
    The script refuses to run unless the resolved database host is localhost,
    127.0.0.1, or the docker service name `postgres`, and it refuses known test
    database names. It never targets a remote database.

Idempotency:
    All fixture rows use fixed UUIDs under the 25000000-... namespace and fully
    deterministic content. The sv_ ledger tables and product_snapshots are
    append-only by trigger, so each run verifies existing fixture rows column
    by column and inserts only what is missing. A re-run that finds the exact
    fixture already present inserts nothing. If an existing fixture row
    diverges, the script stops with an explicit error instead of fighting the
    append-only guards.

The database URL resolves in this order:
    1. SV_AGENT_FIXTURE_DATABASE_URL
    2. REM_DATABASE_URL
    3. The infra docker-compose dev database on the host:
       postgresql+asyncpg://reverse_engineer_mode:local-development-only@
       localhost:55450/reverse_engineer_mode
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.adapters.db.models import (
    ProductFactRecord,
    ProductSnapshotRecord,
    ProductSourceRecord,
)
from app.adapters.db.sv_agent_models import (
    SvApprovalRequestRecord,
    SvArtifactRecord,
    SvDecisionEventRecord,
    SvRunPlanRecord,
    SvRunRecord,
    SvRuntimeLineageLinkRecord,
    SvTaskEventRecord,
    SvTaskRecord,
    SvTaskRevisionRecord,
    SvToolRunEventRecord,
    SvToolRunRecord,
)
from app.application.sv_agent.approval_replay import ApprovalReplayWorkspace
from app.application.sv_agent.evidence_workspace import EvidenceArtifactWorkspace
from app.application.sv_agent.mission_control import MissionControl
from app.application.sv_agent.task_inbox import TaskInbox
from app.domain.common.canonical import canonical_digest
from app.domain.sv_agent.artifact_contracts import bind_artifact_digest
from app.domain.sv_agent.entities import (
    GoalTrack,
    PerformanceWindow,
    RightsState,
    TargetPlatform,
    Task,
    TaskBrief,
)
from sqlalchemy.engine.url import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

DEFAULT_DATABASE_URL = (
    "postgresql+asyncpg://reverse_engineer_mode:local-development-only@"
    "localhost:55450/reverse_engineer_mode"
)
_ALLOWED_HOSTS = {"localhost", "127.0.0.1", "postgres"}
_REFUSED_DATABASE_MARKERS = ("rem_test", "_test")


def _uuid(suffix: int) -> UUID:
    return UUID(f"25000000-0000-0000-0000-{suffix:012d}")


TASK_ID = _uuid(1)
RUN_ID = _uuid(101)
RUN_PLAN_ID = _uuid(102)
REFERENCE_ID = _uuid(201)
DECOMPOSITION_ID = _uuid(202)
HYPOTHESIS_ID = _uuid(203)
PLAN_ARTIFACT_ID = _uuid(204)
FACT_MAP_ID = _uuid(205)
CONTRACT_ID = _uuid(206)
FACT_APPROVAL_ID = _uuid(301)
CONTRACT_APPROVAL_ID = _uuid(302)
TOOL_RUN_IDS = (_uuid(401), _uuid(402), _uuid(403))
LINEAGE_IDS = (_uuid(501), _uuid(502), _uuid(503))
PRODUCT_SOURCE_ID = _uuid(601)
PRODUCT_SNAPSHOT_ID = _uuid(602)
PRODUCT_FACT_ID = _uuid(603)

TASK_REVISION = 1
RUN_REVISION = 6

CREATED = datetime(2026, 11, 9, 16, 0, tzinfo=UTC)


def _at(minute: int) -> datetime:
    return CREATED + timedelta(minutes=minute)


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _resolve_database_url() -> str:
    return (
        os.environ.get("SV_AGENT_FIXTURE_DATABASE_URL")
        or os.environ.get("REM_DATABASE_URL")
        or DEFAULT_DATABASE_URL
    )


def _assert_local_dev_database(raw_url: str) -> None:
    parsed = make_url(raw_url)
    host = (parsed.host or "").lower()
    database = (parsed.database or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise SystemExit(
            f"refusing to seed: host {host!r} is not one of {sorted(_ALLOWED_HOSTS)}; "
            "this fixture only writes to a local development database"
        )
    if any(marker in database for marker in _REFUSED_DATABASE_MARKERS):
        raise SystemExit(
            f"refusing to seed: database {database!r} looks like a test database; "
            "seed the dev database (reverse_engineer_mode) instead"
        )


def _task() -> Task:
    return Task.new(
        TaskBrief.create(
            goal_track=GoalTrack.BRAND_VOICE_SOCIAL_RESONANCE,
            decision_question="Which baby reaction mechanism should Momcozy test first?",
            subject="Momcozy baby reaction story",
            platform=TargetPlatform.TIKTOK,
            market="US",
            language="en-US",
            performance_window=PerformanceWindow(
                start=date(2026, 10, 1),
                end=date(2026, 10, 20),
                timezone="America/Los_Angeles",
            ),
            stop_condition="Stop before provider execution or publication.",
            initial_rights_state=RightsState.ANALYSIS_ONLY,
        ),
        id=TASK_ID,
        created_at=CREATED,
    )


SNAPSHOT_DIGEST = canonical_digest(
    {
        "fixture": "seed_sv_agent_dev_fixture",
        "title": "Momcozy hands-free wearable breast pump",
    }
)

_SUBJECT_LIMITATIONS = ["Subject scope remains bounded."]


def _subject_exact() -> dict[str, Any]:
    return {
        "state": "exact_snapshot",
        "product_snapshot_id": str(PRODUCT_SNAPSHOT_ID),
        "product_snapshot_digest": SNAPSHOT_DIGEST,
        "market": "US",
        "locale": "en-US",
        "limitations": list(_SUBJECT_LIMITATIONS),
    }


def _source_ref(kind: str) -> list[dict[str, Any]]:
    return [
        {
            "source_ref": "bounded-source-001",
            "source_kind": kind,
            "source_digest": "a" * 64,
        }
    ]


def _envelope(
    *,
    artifact_id: UUID,
    artifact_type: str,
    version: int,
    status: str,
    input_refs: list[dict[str, Any]],
    subject_binding: dict[str, Any],
    source_kind: str,
    created_at: datetime,
) -> dict[str, Any]:
    return {
        "schema_version": f"sv.{artifact_type.replace('_', '-')}.v1",
        "artifact_id": str(artifact_id),
        "artifact_type": artifact_type,
        "task_ref": str(TASK_ID),
        "run_ref": str(RUN_ID),
        "version": version,
        "status": status,
        "input_refs": input_refs,
        "source_refs": _source_ref(source_kind),
        "subject_binding": subject_binding,
        "content_digest": "0" * 64,
        "evidence_level": "inference",
        "proof_level": "local",
        "limitations": ["Local evidence only."],
        "created_at": _iso(created_at),
        "supersedes_artifact_id": None,
    }


def _ref(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact_id": payload["artifact_id"],
        "artifact_type": payload["artifact_type"],
        "task_ref": payload["task_ref"],
        "run_ref": payload["run_ref"],
        "version": payload["version"],
        "content_digest": payload["content_digest"],
    }


_EXECUTION_BUDGET: dict[str, Any] = {
    "max_variants": 1,
    "max_iterations": 2,
    "max_duration_seconds": 30,
    "stop_on_violation": True,
}
_STOP_CONDITIONS = ["Stop on a contract violation."]
_ACCEPTANCE_GATES = ["Human approval is required."]
_CHANGED_DIMENSION = "experience point of view"


def _build_artifacts() -> dict[str, dict[str, Any]]:
    reference = bind_artifact_digest(
        _envelope(
            artifact_id=REFERENCE_ID,
            artifact_type="reference_bundle",
            version=1,
            status="validated",
            input_refs=[],
            subject_binding=_subject_exact(),
            source_kind="public_url",
            created_at=_at(5),
        )
        | {
            "reference_id": "reference-001",
            "source_locator": "https://example.test/video/001",
            "source_digest": "b" * 64,
            "platform": "tiktok",
            "performance_window": {
                "start": "2026-10-01",
                "end": "2026-10-20",
                "timezone": "America/Los_Angeles",
            },
            "captured_at": _iso(_at(5)),
            "rights_state": "analysis_only",
            "playability_state": "playable",
            "candidate_state": "candidate",
            "observations": [
                {
                    "observation_ref": "views-001",
                    "metric": "views",
                    "state": "observed",
                    "value": 1_800_000,
                    "unit": "count",
                    "source_refs": ["bounded-source-001"],
                },
                {
                    "observation_ref": "completion-001",
                    "metric": "completion_rate",
                    "state": "observed",
                    "value": 0.42,
                    "unit": "ratio",
                    "source_refs": ["bounded-source-001"],
                },
                {
                    "observation_ref": "retention-001",
                    "metric": "retention_curve",
                    "state": "not_reported",
                    "value": None,
                    "unit": None,
                    "source_refs": ["bounded-source-001"],
                },
            ],
        }
    )
    decomposition = bind_artifact_digest(
        _envelope(
            artifact_id=DECOMPOSITION_ID,
            artifact_type="decomposition_map",
            version=1,
            status="validated",
            input_refs=[_ref(reference)],
            subject_binding=_subject_exact(),
            source_kind="human_observation",
            created_at=_at(12),
        )
        | {
            "reference_bundle_ref": _ref(reference),
            "timeline": [
                {
                    "start_seconds": 0,
                    "end_seconds": 2.5,
                    "dimension": "hook",
                    "observation": "The opening withholds the baby reaction.",
                    "availability": "observed",
                    "source_refs": ["bounded-source-001"],
                },
                {
                    "start_seconds": 2.5,
                    "end_seconds": 6.0,
                    "dimension": "experience_cue",
                    "observation": "The caregiver point of view carries the reveal.",
                    "availability": "observed",
                    "source_refs": ["bounded-source-001"],
                },
            ],
            "primary_mechanism": "experience-pov",
            "secondary_mechanisms": [],
            "mechanism_observations": {
                "mechanism": "experience-pov",
                "cues": [
                    {
                        "cue_type": "pov",
                        "start_seconds": 0,
                        "end_seconds": 2.5,
                        "observable_function": "withhold the reveal through the caregiver view",
                        "surface_expression": "handheld shot over the caregiver shoulder",
                        "replaceable_fields": ["setting", "performer"],
                        "availability": "observed",
                        "source_refs": ["bounded-source-001"],
                    }
                ],
            },
            "unsupported_claims": [],
            "unknowns": ["Retention is not reported."],
        }
    )
    hypothesis = bind_artifact_digest(
        _envelope(
            artifact_id=HYPOTHESIS_ID,
            artifact_type="pattern_hypothesis",
            version=1,
            status="validated",
            input_refs=[_ref(decomposition)],
            subject_binding=_subject_exact(),
            source_kind="human_observation",
            created_at=_at(18),
        )
        | {
            "decomposition_map_ref": _ref(decomposition),
            "primary_mechanism": "experience-pov",
            "hypothesis": (
                "A caregiver point of view that delays the baby reaction reveal "
                "may lift opening retention for the Momcozy story."
            ),
            "invariant_elements": ["withhold the opening outcome"],
            "replaceable_elements": ["setting", "performer"],
            "prohibited_elements": ["copying creator identity"],
            "adaptation_constraints": ["Preserve Product Truth boundaries."],
            "evidence_scope": ["One bounded local reference."],
            "unknowns": ["No retention curve is available."],
        }
    )
    plan = bind_artifact_digest(
        _envelope(
            artifact_id=PLAN_ARTIFACT_ID,
            artifact_type="replication_plan",
            version=1,
            status="validated",
            input_refs=[_ref(hypothesis), _ref(reference)],
            subject_binding=_subject_exact(),
            source_kind="human_observation",
            created_at=_at(24),
        )
        | {
            "pattern_hypothesis_ref": _ref(hypothesis),
            "control_reference_ref": _ref(reference),
            "primary_mechanism": "experience-pov",
            "selected_component": "experience_pov",
            "control_id": "control-001",
            "variant_id": "variant-001",
            "changed_dimension": _CHANGED_DIMENSION,
            "frozen_components": [],
            "target_platform": "tiktok",
            "target_duration_seconds": 20,
            "execution_budget": dict(_EXECUTION_BUDGET),
            "stop_conditions": list(_STOP_CONDITIONS),
            "acceptance_gates": list(_ACCEPTANCE_GATES),
            "rights_state": "analysis_only",
            "requires_human_approval": True,
        }
    )
    fact_map = bind_artifact_digest(
        _envelope(
            artifact_id=FACT_MAP_ID,
            artifact_type="fact_map",
            version=1,
            status="approved",
            input_refs=[_ref(plan)],
            subject_binding=_subject_exact(),
            source_kind="product_truth",
            created_at=_at(30),
        )
        | {
            "replication_plan_ref": _ref(plan),
            "claim_scope": "product_claims",
            "product_snapshot_id": str(PRODUCT_SNAPSHOT_ID),
            "product_snapshot_digest": SNAPSHOT_DIGEST,
            "claim_mappings": [
                {
                    "claim_id": "bound-claim-1",
                    "claim_text": "The pump fits inside a nursing bra for hands-free use.",
                    "disposition": "bind",
                    "fact_id": str(PRODUCT_FACT_ID),
                    "fact_status": "confirmed",
                    "evidence_refs": ["fact-evidence-1"],
                    "reason": None,
                }
            ],
            "selected_fact_ids": [str(PRODUCT_FACT_ID)],
            "excluded_fact_ids": [],
            "unsupported_claims": [],
        }
    )
    contract = bind_artifact_digest(
        _envelope(
            artifact_id=CONTRACT_ID,
            artifact_type="replication_contract",
            version=1,
            status="awaiting_approval",
            input_refs=[_ref(plan), _ref(fact_map), _ref(decomposition)],
            subject_binding=_subject_exact(),
            source_kind="human_observation",
            created_at=_at(55),
        )
        | {
            "replication_plan_ref": _ref(plan),
            "fact_map_ref": _ref(fact_map),
            "decomposition_map_ref": _ref(decomposition),
            "primary_mechanism": "experience-pov",
            "selected_component": "experience_pov",
            "frozen_components": [],
            "claim_scope": "product_claims",
            "control_id": "control-001",
            "variant_id": "variant-001",
            "changed_dimension": _CHANGED_DIMENSION,
            "frozen_configuration": {
                "language": "en-US",
                "market": "US",
                "platform": "tiktok",
                "duration_seconds": 20,
                "model": "document-only",
                "material_scope": ["target-assets-only"],
                "execution_budget": dict(_EXECUTION_BUDGET),
            },
            "selected_fact_ids": [str(PRODUCT_FACT_ID)],
            "excluded_fact_ids": [],
            "stop_conditions": list(_STOP_CONDITIONS),
            "acceptance_gates": list(_ACCEPTANCE_GATES),
            "rights_state": "analysis_only",
            "approval_ref": "approval-contract-001",
            "immutable": True,
        }
    )
    reference_draft = bind_artifact_digest(
        _envelope(
            artifact_id=REFERENCE_ID,
            artifact_type="reference_bundle",
            version=2,
            status="draft",
            input_refs=[],
            subject_binding={
                "state": "unresolved",
                "product_snapshot_id": None,
                "product_snapshot_digest": None,
                "market": "US",
                "locale": "en-US",
                "limitations": list(_SUBJECT_LIMITATIONS),
            },
            source_kind="public_url",
            created_at=_at(72),
        )
        | {
            "reference_id": "reference-002",
            "source_locator": "https://example.test/video/002",
            "source_digest": "c" * 64,
            "platform": "tiktok",
            "performance_window": {
                "start": "2026-10-01",
                "end": "2026-10-20",
                "timezone": "America/Los_Angeles",
            },
            "captured_at": _iso(_at(72)),
            "rights_state": "analysis_only",
            "playability_state": "unknown",
            "candidate_state": "unknown",
            "observations": [
                {
                    "observation_ref": "views-002",
                    "metric": "views",
                    "state": "unknown",
                    "value": None,
                    "unit": None,
                    "source_refs": ["bounded-source-001"],
                }
            ],
        }
    )
    return {
        "reference": reference,
        "decomposition": decomposition,
        "hypothesis": hypothesis,
        "plan": plan,
        "fact_map": fact_map,
        "contract": contract,
        "reference_draft": reference_draft,
    }


def _artifact_record(
    payload: dict[str, Any], *, run_revision: int, created_at: datetime
) -> SvArtifactRecord:
    return SvArtifactRecord(
        artifact_id=UUID(str(payload["artifact_id"])),
        version=int(payload["version"]),
        task_id=TASK_ID,
        task_revision=TASK_REVISION,
        run_id=RUN_ID,
        run_revision=run_revision,
        artifact_type=str(payload["artifact_type"]),
        schema_version=str(payload["schema_version"]),
        status=str(payload["status"]),
        evidence_level=str(payload["evidence_level"]),
        proof_level=str(payload["proof_level"]),
        payload=payload,
        payload_digest=canonical_digest(payload),
        input_refs=list(payload["input_refs"]),
        created_at=created_at,
    )


def _run_plan(brief_digest: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    input_refs = [
        {
            "kind": "task_brief",
            "ref": f"task-brief:{TASK_ID}",
            "version": TASK_REVISION,
            "digest": brief_digest,
        },
        {
            "kind": "route_evidence",
            "ref": "decomposition_map:route-candidate",
            "version": 1,
            "digest": "1" * 64,
        },
        {
            "kind": "fact_scope_evidence",
            "ref": "fact-scope:product-claims",
            "version": 1,
            "digest": "2" * 64,
        },
        {
            "kind": "catalog",
            "ref": "workflow-catalog:static",
            "version": 1,
            "digest": "d" * 64,
        },
    ]
    payload: dict[str, Any] = {
        "schema_version": "sv-run-plan/v1",
        "task_id": str(TASK_ID),
        "task_revision": TASK_REVISION,
        "run_id": str(RUN_ID),
        "run_revision": RUN_REVISION,
        "version": 1,
        "workflow_name": "viral-replication.experience-pov",
        "workflow_version": "1.0.0",
        "capability_catalog_version": "1.0.0",
        "capability_catalog_digest": "d" * 64,
        "primary_mechanism": "experience-pov",
        "creative_dimension": "experience_pov",
        "steps": [
            {
                "step_id": "inspect-reference",
                "order": 1,
                "capability_name": "planning.viral.reference-intake",
                "capability_version": "1.0.0",
                "execution_mode": "planning_only",
                "guards": [],
            },
            {
                "step_id": "decompose-content",
                "order": 2,
                "capability_name": "planning.viral.content-decomposition",
                "capability_version": "1.0.0",
                "execution_mode": "planning_only",
                "guards": [],
            },
            {
                "step_id": "freeze-contract",
                "order": 3,
                "capability_name": "planning.viral.experience-pov",
                "capability_version": "1.0.0",
                "execution_mode": "planning_only",
                "guards": [],
            },
        ],
        "input_refs": input_refs,
        "limitations": ["No render, publish, rights, or commercial approval."],
    }
    return payload, input_refs


def _task_event(
    suffix: int,
    event_type: str,
    *,
    run_revision: int | None,
    payload: dict[str, Any],
    initiated_by: tuple[str, str] = ("agent", "sv-agent"),
) -> SvTaskEventRecord:
    return SvTaskEventRecord(
        id=_uuid(suffix),
        event_type=event_type,
        task_id=TASK_ID,
        run_id=RUN_ID if run_revision is not None else None,
        task_revision=TASK_REVISION,
        run_revision=run_revision,
        payload=payload,
        payload_digest=canonical_digest(payload),
        initiated_by_kind=initiated_by[0],
        initiated_by_ref=initiated_by[1],
        executed_by_kind="agent",
        executed_by_ref="sv-agent",
        causation_receipt_id=None,
    )


async def _add_or_verify(session: AsyncSession, *records: Any) -> tuple[int, int]:
    created = 0
    verified = 0
    for record in records:
        mapper = record.__mapper__
        key = tuple(getattr(record, column.name) for column in mapper.primary_key)
        existing = await session.get(mapper.class_, key[0] if len(key) == 1 else key)
        if existing is None:
            session.add(record)
            created += 1
            continue
        for column in mapper.columns:
            expected = getattr(record, column.name)
            if expected is None:
                continue
            current = getattr(existing, column.name)
            if current != expected:
                raise SystemExit(
                    f"divergent fixture row in {mapper.local_table.name} pk={key}: "
                    f"column {column.name} is {current!r}, expected {expected!r}; "
                    "the append-only guards refuse to rewrite it. "
                    "Reset the dev database or point SV_AGENT_FIXTURE_DATABASE_URL "
                    "at a fresh local database."
                )
        verified += 1
    await session.flush()
    return created, verified


async def _seed(session: AsyncSession) -> dict[str, dict[str, int]]:
    task = _task()
    brief_digest = canonical_digest(task.brief)
    artifacts = _build_artifacts()
    plan_payload, plan_input_refs = _run_plan(brief_digest)
    plan_digest = canonical_digest(plan_payload)
    contract_digest = canonical_digest(artifacts["contract"])
    fact_map_digest = canonical_digest(artifacts["fact_map"])
    reference_digest = canonical_digest(artifacts["reference"])
    fact_request_digest = canonical_digest(
        {"gate": "fact", "artifact_id": str(FACT_MAP_ID), "fixture": str(TASK_ID)}
    )
    contract_request_digest = canonical_digest(
        {
            "gate": "replication_contract",
            "artifact_id": str(CONTRACT_ID),
            "fixture": str(TASK_ID),
        }
    )

    counts: dict[str, dict[str, int]] = {}

    async def add(model: str, *records: Any) -> None:
        created, verified = await _add_or_verify(session, *records)
        entry = counts.setdefault(model, {"created": 0, "verified": 0})
        entry["created"] += created
        entry["verified"] += verified

    await add(
        "product_sources",
        ProductSourceRecord(
            id=PRODUCT_SOURCE_ID,
            source_type="manual",
            source_url=None,
            retrieved_at=_at(1),
            content_digest="e" * 64,
            raw_payload={},
            parse_status="succeeded",
            error_code=None,
        ),
    )
    await add(
        "product_snapshots",
        ProductSnapshotRecord(
            id=PRODUCT_SNAPSHOT_ID,
            source_id=PRODUCT_SOURCE_ID,
            title="Momcozy hands-free wearable breast pump",
            description=None,
            category_path=[],
            images=[],
            price_amount=None,
            price_currency=None,
            canonical_digest=SNAPSHOT_DIGEST,
            created_at=_at(1),
        ),
    )
    await add(
        "product_facts",
        ProductFactRecord(
            id=PRODUCT_FACT_ID,
            snapshot_id=PRODUCT_SNAPSHOT_ID,
            claim_type="feature",
            claim="The pump fits inside a nursing bra for hands-free use.",
            value={"text": "The pump fits inside a nursing bra for hands-free use."},
            evidence_kind="user_assertion",
            evidence_locator="manual-form",
            evidence_excerpt="The pump fits inside a nursing bra for hands-free use.",
            confidence=Decimal("1.0000"),
            status="confirmed",
            updated_at=_at(2),
            operation_key=None,
            operation_input_digest=None,
        ),
    )
    await add(
        "sv_tasks",
        SvTaskRecord(
            id=task.id,
            current_revision=task.revision,
            active_run_id=RUN_ID,
            summary={
                "goal_track": task.brief.goal_track.value,
                "platform": task.brief.platform.value,
                "subject": task.brief.subject,
            },
            created_at=task.created_at,
            updated_at=task.updated_at,
        ),
    )
    await add(
        "sv_task_revisions",
        SvTaskRevisionRecord(
            task_id=task.id,
            revision=task.revision,
            goal_track=task.brief.goal_track.value,
            decision_question=task.brief.decision_question,
            subject=task.brief.subject,
            platform=task.brief.platform.value,
            market=task.brief.market,
            language=task.brief.language,
            performance_start=task.brief.performance_window.start,
            performance_end=task.brief.performance_window.end,
            performance_timezone=task.brief.performance_window.timezone,
            stop_condition=task.brief.stop_condition,
            initial_rights_state=task.brief.initial_rights_state.value,
            brief_digest=brief_digest,
            created_at=task.created_at,
        ),
    )
    await add(
        "sv_runs",
        SvRunRecord(
            id=RUN_ID,
            task_id=TASK_ID,
            task_revision=TASK_REVISION,
            revision=RUN_REVISION,
            state="awaiting_approval",
            primary_mechanism="experience-pov",
            creative_dimension="experience_pov",
            created_at=_at(3),
            updated_at=_at(75),
        ),
    )
    await add(
        "sv_run_plans",
        SvRunPlanRecord(
            id=RUN_PLAN_ID,
            run_id=RUN_ID,
            version=1,
            task_id=TASK_ID,
            task_revision=TASK_REVISION,
            run_revision=RUN_REVISION,
            workflow_name="viral-replication.experience-pov",
            workflow_version="1.0.0",
            capability_catalog_version="1.0.0",
            plan_payload=plan_payload,
            plan_digest=plan_digest,
            input_refs=plan_input_refs,
            created_at=_at(50),
        ),
    )
    await add(
        "sv_artifacts",
        _artifact_record(artifacts["reference"], run_revision=1, created_at=_at(5)),
        _artifact_record(
            artifacts["decomposition"], run_revision=2, created_at=_at(12)
        ),
        _artifact_record(artifacts["hypothesis"], run_revision=3, created_at=_at(18)),
        _artifact_record(artifacts["plan"], run_revision=4, created_at=_at(24)),
        _artifact_record(artifacts["fact_map"], run_revision=5, created_at=_at(30)),
        _artifact_record(
            artifacts["contract"], run_revision=RUN_REVISION, created_at=_at(55)
        ),
        _artifact_record(
            artifacts["reference_draft"], run_revision=5, created_at=_at(72)
        ),
    )
    verification_payload = {"verification": "exact-runtime-binding"}
    verification_digest = canonical_digest(verification_payload)
    await add(
        "sv_runtime_lineage_links",
        SvRuntimeLineageLinkRecord(
            id=LINEAGE_IDS[0],
            task_id=TASK_ID,
            task_revision=TASK_REVISION,
            run_id=RUN_ID,
            run_revision=RUN_REVISION,
            source_ref_type="run_plan",
            source_ref_id=str(RUN_PLAN_ID),
            source_version=1,
            source_digest=plan_digest,
            target_ref_type="replication_contract",
            target_ref_id=str(CONTRACT_ID),
            target_version=1,
            target_digest=contract_digest,
            relation_type="derived_from",
            verifier_name="seed-sv-agent-dev-fixture",
            verifier_version="1.0.0",
            verification_payload=verification_payload,
            verification_digest=verification_digest,
            created_at=_at(56),
        ),
        SvRuntimeLineageLinkRecord(
            id=LINEAGE_IDS[1],
            task_id=TASK_ID,
            task_revision=TASK_REVISION,
            run_id=RUN_ID,
            run_revision=RUN_REVISION,
            source_ref_type="reference_bundle",
            source_ref_id=str(REFERENCE_ID),
            source_version=1,
            source_digest=reference_digest,
            target_ref_type="replication_contract",
            target_ref_id=str(CONTRACT_ID),
            target_version=1,
            target_digest=contract_digest,
            relation_type="derived_from",
            verifier_name="seed-sv-agent-dev-fixture",
            verifier_version="1.0.0",
            verification_payload=verification_payload,
            verification_digest=verification_digest,
            created_at=_at(57),
        ),
        SvRuntimeLineageLinkRecord(
            id=LINEAGE_IDS[2],
            task_id=TASK_ID,
            task_revision=TASK_REVISION,
            run_id=RUN_ID,
            run_revision=RUN_REVISION,
            source_ref_type="fact_map",
            source_ref_id=str(FACT_MAP_ID),
            source_version=1,
            source_digest=fact_map_digest,
            target_ref_type="replication_contract",
            target_ref_id=str(CONTRACT_ID),
            target_version=1,
            target_digest=contract_digest,
            relation_type="derived_from",
            verifier_name="seed-sv-agent-dev-fixture",
            verifier_version="1.0.0",
            verification_payload=verification_payload,
            verification_digest=verification_digest,
            created_at=_at(58),
        ),
    )
    await add(
        "sv_approval_requests",
        SvApprovalRequestRecord(
            id=FACT_APPROVAL_ID,
            request_version=1,
            request_digest=fact_request_digest,
            task_id=TASK_ID,
            task_revision=TASK_REVISION,
            run_id=RUN_ID,
            run_revision=5,
            gate_kind="fact",
            artifact_type="fact_map",
            artifact_id=str(FACT_MAP_ID),
            artifact_version=1,
            artifact_digest=fact_map_digest,
            precondition_digest=canonical_digest({"precondition": "plan validated"}),
            predicted_effects=[{"effect": "allow contract freeze"}],
            explicit_non_effects=[{"effect": "publish or render media"}],
            evidence_summary={"status": "confirmed facts only"},
            limitations=[{"code": "local_review_only"}],
            stale_if=[{"field": "artifact_digest"}],
            created_at=_at(35),
        ),
        SvApprovalRequestRecord(
            id=CONTRACT_APPROVAL_ID,
            request_version=1,
            request_digest=contract_request_digest,
            task_id=TASK_ID,
            task_revision=TASK_REVISION,
            run_id=RUN_ID,
            run_revision=RUN_REVISION,
            gate_kind="replication_contract",
            artifact_type="replication_contract",
            artifact_id=str(CONTRACT_ID),
            artifact_version=1,
            artifact_digest=contract_digest,
            precondition_digest=canonical_digest(
                {"precondition": "fact gate approved"}
            ),
            predicted_effects=[{"effect": "allow adaptation planning"}],
            explicit_non_effects=[{"effect": "publish or render media"}],
            evidence_summary={"status": "bounded local evidence"},
            limitations=[
                {"code": "local_review_only"},
                {"message": "Human review is required before adaptation."},
            ],
            stale_if=[{"field": "artifact_digest"}],
            created_at=_at(60),
        ),
    )
    tool_specs = (
        (
            TOOL_RUN_IDS[0],
            "product_truth.inspect",
            "Inspect the bound Product Truth facts.",
            "0" * 64,
            _at(61),
        ),
        (
            TOOL_RUN_IDS[1],
            "viral.reference_intake",
            "Capture bounded reference observations.",
            "1" * 64,
            _at(63),
        ),
        (
            TOOL_RUN_IDS[2],
            "replication.contract_audit",
            "Recheck the frozen contract bindings.",
            "2" * 64,
            _at(65),
        ),
    )
    for tool_id, tool_name, intent, input_digest, started in tool_specs:
        await add(
            "sv_tool_runs",
            SvToolRunRecord(
                id=tool_id,
                task_id=TASK_ID,
                task_revision=TASK_REVISION,
                run_id=RUN_ID,
                run_revision=RUN_REVISION,
                revision=1,
                tool_name=tool_name,
                tool_version="1.0.0",
                intent_summary=intent,
                input_digest=input_digest,
                effect_class="read",
                approval_request_id=None,
                approval_request_version=None,
                idempotency_key=None,
                attempt_token=1,
                status="completed",
                artifact_refs=[],
                stable_error_code=None,
                recovery_action=None,
                started_at=started,
                finished_at=started.replace(minute=started.minute + 1),
                created_at=started,
                updated_at=started.replace(minute=started.minute + 1),
            ),
        )

    def artifact_event(
        suffix: int, payload: dict[str, Any], run_revision: int
    ) -> SvTaskEventRecord:
        return _task_event(
            suffix,
            "artifact.recorded.v1",
            run_revision=run_revision,
            payload={
                "artifact_id": str(payload["artifact_id"]),
                "artifact_type": str(payload["artifact_type"]),
                "version": int(payload["version"]),
                "digest": canonical_digest(payload),
            },
        )

    await add(
        "sv_task_events",
        _task_event(
            1001,
            "task.created.v1",
            run_revision=None,
            payload={"task_revision": TASK_REVISION},
            initiated_by=("human", "local-reviewer"),
        ),
        _task_event(
            1002,
            "run.created.v1",
            run_revision=1,
            payload={"run_revision": 1, "state": "planning"},
        ),
        _task_event(
            1003,
            "run.replication_axis_selected.v1",
            run_revision=1,
            payload={
                "primary_mechanism": "experience-pov",
                "creative_dimension": "experience_pov",
            },
        ),
        artifact_event(1004, artifacts["reference"], 1),
        artifact_event(1005, artifacts["decomposition"], 2),
        artifact_event(1006, artifacts["hypothesis"], 3),
        artifact_event(1007, artifacts["plan"], 4),
        artifact_event(1008, artifacts["fact_map"], 5),
        _task_event(
            1009,
            "approval.requested.v1",
            run_revision=5,
            payload={
                "approval_request_id": str(FACT_APPROVAL_ID),
                "request_version": 1,
                "request_digest": fact_request_digest,
            },
        ),
    )
    decision_payload = {
        "approval_request_id": str(FACT_APPROVAL_ID),
        "decision": "approve",
    }
    await add(
        "sv_decision_events",
        SvDecisionEventRecord(
            id=_uuid(3001),
            event_type="human_decision.recorded.v1",
            approval_request_id=FACT_APPROVAL_ID,
            approval_request_version=1,
            request_digest=fact_request_digest,
            task_id=TASK_ID,
            task_revision=TASK_REVISION,
            run_id=RUN_ID,
            run_revision=5,
            decision="approve",
            rationale="Fact binding reviewed and approved for local analysis.",
            payload=decision_payload,
            payload_digest=canonical_digest(decision_payload),
            decided_by_kind="human",
            decided_by_ref="local-reviewer",
        ),
    )
    await add(
        "sv_task_events",
        artifact_event(1010, artifacts["reference_draft"], 5),
        _task_event(
            1011,
            "run.plan_recorded.v1",
            run_revision=RUN_REVISION,
            payload={
                "run_plan_id": str(RUN_PLAN_ID),
                "version": 1,
                "digest": plan_digest,
            },
        ),
        artifact_event(1012, artifacts["contract"], RUN_REVISION),
        _task_event(
            1013,
            "runtime_lineage.verified.v1",
            run_revision=RUN_REVISION,
            payload={"relation_type": "derived_from", "target": "replication_contract"},
        ),
        _task_event(
            1014,
            "approval.requested.v1",
            run_revision=RUN_REVISION,
            payload={
                "approval_request_id": str(CONTRACT_APPROVAL_ID),
                "request_version": 1,
                "request_digest": contract_request_digest,
            },
        ),
        _task_event(
            1015,
            "run.state_transitioned.v1",
            run_revision=RUN_REVISION,
            payload={"state": "awaiting_approval"},
        ),
    )
    for index, (tool_id, tool_name, _, input_digest, started) in enumerate(tool_specs):
        tool_payload: dict[str, Any] = {
            "artifact_refs": [],
            "attempt_token": 1,
            "input_digest": input_digest,
            "recovery_action": None,
            "result_digest": f"{9 - index:064x}",
            "revision": 1,
            "stable_error_code": None,
            "status": "completed",
            "tool_name": tool_name,
            "tool_run_id": str(tool_id),
            "tool_version": "1.0.0",
        }
        await add(
            "sv_tool_run_events",
            SvToolRunEventRecord(
                id=_uuid(2001 + index),
                event_type="tool_run.completed.v1",
                tool_run_id=tool_id,
                task_id=TASK_ID,
                task_revision=TASK_REVISION,
                run_id=RUN_ID,
                run_revision=RUN_REVISION,
                attempt_token=1,
                payload=tool_payload,
                payload_digest=canonical_digest(tool_payload),
                initiated_by_kind="agent",
                initiated_by_ref="sv-agent",
                executed_by_kind="agent",
                executed_by_ref="sv-agent",
            ),
        )
    return counts


async def _verify(session: AsyncSession) -> None:
    inbox = await TaskInbox(session).inspect()
    item = next((entry for entry in inbox.items if entry.task_id == TASK_ID), None)
    if item is None:
        raise SystemExit(
            "verification failed: fixture task is missing from the task inbox"
        )
    print("\n[inbox] /api/v1/sv-agent/tasks")
    print(f"  lane={item.lane.value} ordering_reason={item.ordering_reason.value}")
    print(
        f"  pending_decision_count={item.pending_decision_count} "
        f"pending_gate_kinds={[gate.value for gate in item.pending_gate_kinds]}"
    )

    mission = await MissionControl(session).inspect(TASK_ID)
    print("\n[mission control] /api/v1/sv-agent/tasks/{task_id}")
    assert mission.run is not None
    print(
        f"  run_state={mission.run.state.value} run_revision={mission.run.run_revision}"
    )
    print(f"  current_stage={mission.current_stage.value}")
    print(f"  blockers={[blocker.code for blocker in mission.blockers]}")
    print(
        f"  next_safe_action={mission.next_safe_action.kind} "
        f"reason_code={mission.next_safe_action.reason_code}"
    )
    assert mission.plan is not None and mission.current_artifact is not None
    print(f"  plan={mission.plan.ref} steps={len(mission.plan.steps)}")
    print(
        f"  current_artifact={mission.current_artifact.ref} "
        f"status={mission.current_artifact.status.value}"
    )
    print(
        f"  tool_runs={len(mission.tool_runs)} truncated={mission.tool_runs_truncated}"
    )

    evidence = await EvidenceArtifactWorkspace(session).inspect(TASK_ID)
    print("\n[evidence & artifacts] /api/v1/sv-agent/tasks/{task_id}/artifacts")
    print(
        f"  graph_state={evidence.graph.state} nodes={len(evidence.graph.nodes)} "
        f"edges={len(evidence.graph.edges)}"
    )
    for node in evidence.graph.nodes:
        print(
            f"    {node.artifact_type.value} v{node.version} "
            f"status={node.status.value} conclusion={node.is_conclusion}"
        )
    for plane in evidence.evidence_planes:
        print(f"  plane {plane.kind.value}: {plane.state.value} ({plane.public_code})")

    replay = await ApprovalReplayWorkspace(session).inspect(TASK_ID)
    print("\n[approval & replay] /api/v1/sv-agent/tasks/{task_id}/replay")
    print(
        f"  summary pending={replay.summary.pending} decided={replay.summary.decided} "
        f"stale={replay.summary.stale} decision_available={replay.decision_available}"
    )
    for approval in replay.approvals:
        print(
            f"    gate={approval.gate_kind.value} target={approval.target_artifact_type.value} "
            f"v{approval.target_version} decision_state={approval.decision_state.value} "
            f"scope_state={approval.scope_state.value}"
        )
    print(f"  timeline entries={len(replay.timeline.entries)}")
    for entry in replay.timeline.entries:
        print(f"    seq={entry.event_sequence} {entry.kind.value}: {entry.summary}")


async def main() -> None:
    url = _resolve_database_url()
    _assert_local_dev_database(url)
    parsed = make_url(url)
    print(f"target database: {parsed.host}:{parsed.port}/{parsed.database}")

    engine = create_async_engine(url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session, session.begin():
            counts = await _seed(session)
        print("\nfixture rows (created this run vs verified already present):")
        for table, entry in sorted(counts.items()):
            print(f"  {table}: created={entry['created']} verified={entry['verified']}")
        total_created = sum(entry["created"] for entry in counts.values())
        total_verified = sum(entry["verified"] for entry in counts.values())
        print(f"  total: created={total_created} verified={total_verified}")
        async with session_factory() as session:
            await _verify(session)
    finally:
        await engine.dispose()
    print("\nfixture seeded and verified.")


if __name__ == "__main__":
    asyncio.run(main())
