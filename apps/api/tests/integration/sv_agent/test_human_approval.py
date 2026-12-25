import asyncio
import os
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.db.sv_agent_models import (
    SvApprovalRequestRecord,
    SvArtifactRecord,
    SvCommandReceiptRecord,
    SvDecisionEventRecord,
    SvRunRecord,
    SvTaskEventRecord,
    SvTaskRecord,
    SvTaskRevisionRecord,
)
from app.application.sv_agent.approval_replay import ApprovalReplayWorkspace
from app.application.sv_agent.human_approval import (
    LOCAL_AUTHORITY_VERSION,
    LOCAL_REVIEW_POLICY_VERSION,
    AuthorityKind,
    AuthorityScope,
    HumanApproval,
    HumanDecisionCommand,
    TaskTurn,
    VerifiedHumanCall,
    approval_precondition_digest,
)
from app.domain.common.canonical import canonical_digest
from app.domain.sv_agent.artifact_contracts import bind_artifact_digest
from app.domain.sv_agent.errors import (
    ActorUnauthorized,
    ApprovalAlreadyDecided,
    ApprovalStale,
    AuthorizationUnavailable,
    HumanActorRequired,
    IdempotencyConflict,
    JournalIntegrityError,
    RunRevisionConflict,
    TaskNotFound,
    TaskRevisionConflict,
)
from app.domain.sv_agent.planning import ApprovalHandle
from app.domain.sv_agent.runtime_records import (
    ActorKind,
    ActorStamp,
    ApprovalDecision,
    ApprovalGateKind,
    ArtifactType,
    DecisionEventType,
    TaskEventType,
)
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID

TASK_ID = UUID("41000000-0000-0000-0000-000000000001")
RUN_ID = UUID("41000000-0000-0000-0000-000000000002")
ARTIFACT_ID = UUID("41000000-0000-0000-0000-000000000003")
APPROVAL_ID = UUID("41000000-0000-0000-0000-000000000004")
APPROVAL_EVENT_ID = UUID("41000000-0000-0000-0000-000000000005")
REQUEST_DIGEST = "a" * 64
CREATED_AT = datetime(2026, 10, 22, 8, 0, tzinfo=UTC)


class FixedAuthorityVerifier:
    def __init__(self, *, verified: bool = True) -> None:
        self.verified = verified
        self.calls: list[tuple[HumanDecisionCommand, VerifiedHumanCall]] = []

    async def verify_human_call(
        self,
        *,
        command: HumanDecisionCommand,
        human: VerifiedHumanCall,
    ) -> bool:
        self.calls.append((command, human))
        return self.verified


def _service(
    session: AsyncSession,
    *,
    authority_verifier: FixedAuthorityVerifier | None = None,
) -> HumanApproval:
    return HumanApproval(
        session,
        authority_verifier=authority_verifier or FixedAuthorityVerifier(),
    )


def _canonical_replication_contract_payload(
    *,
    task_id: UUID,
    run_id: UUID,
    artifact_id: UUID,
    created_at: datetime,
    status: str = "awaiting_approval",
) -> dict[str, object]:
    def artifact_ref(artifact_type: str, index: int) -> dict[str, object]:
        return {
            "artifact_id": f"{artifact_type}-{index}",
            "artifact_type": artifact_type,
            "task_ref": str(task_id),
            "run_ref": str(run_id),
            "version": 1,
            "content_digest": f"{index:064x}",
        }

    replication_plan_ref = artifact_ref("replication_plan", 1)
    fact_map_ref = artifact_ref("fact_map", 2)
    decomposition_map_ref = artifact_ref("decomposition_map", 3)
    return bind_artifact_digest(
        {
            "schema_version": "sv.replication-contract.v1",
            "artifact_id": str(artifact_id),
            "artifact_type": "replication_contract",
            "task_ref": str(task_id),
            "run_ref": str(run_id),
            "version": 1,
            "status": status,
            "input_refs": [replication_plan_ref, fact_map_ref, decomposition_map_ref],
            "source_refs": [],
            "subject_binding": {
                "state": "not_applicable",
                "product_snapshot_id": None,
                "product_snapshot_digest": None,
                "market": None,
                "locale": None,
                "limitations": ["No product claims are in scope."],
            },
            "content_digest": "0" * 64,
            "evidence_level": "fact",
            "proof_level": "local",
            "limitations": ["Local evidence only."],
            "created_at": created_at.isoformat().replace("+00:00", "Z"),
            "supersedes_artifact_id": None,
            "replication_plan_ref": replication_plan_ref,
            "fact_map_ref": fact_map_ref,
            "decomposition_map_ref": decomposition_map_ref,
            "primary_mechanism": "experience-pov",
            "selected_component": "experience_pov",
            "frozen_components": [],
            "claim_scope": "no_product_claims",
            "control_id": "control-001",
            "variant_id": "variant-001",
            "changed_dimension": "experience point of view",
            "frozen_configuration": {
                "language": "en-US",
                "market": "US",
                "platform": "tiktok",
                "duration_seconds": 20,
                "model": "document-only",
                "material_scope": ["target-assets-only"],
                "execution_budget": {
                    "max_variants": 1,
                    "max_iterations": 2,
                    "max_duration_seconds": 30,
                    "stop_on_violation": True,
                },
            },
            "selected_fact_ids": [],
            "excluded_fact_ids": [],
            "stop_conditions": ["Stop on contract violation."],
            "acceptance_gates": ["Human approval is required."],
            "rights_state": "analysis_only",
            "approval_ref": "approval-001",
            "immutable": True,
        }
    )


def _handle(
    *,
    task_id: UUID = TASK_ID,
    run_id: UUID = RUN_ID,
    artifact_id: UUID = ARTIFACT_ID,
    approval_id: UUID = APPROVAL_ID,
    request_digest: str = REQUEST_DIGEST,
    precondition_digest: str | None = None,
    artifact_status: str = "awaiting_approval",
) -> ApprovalHandle:
    artifact_payload = _canonical_replication_contract_payload(
        task_id=task_id,
        run_id=run_id,
        artifact_id=artifact_id,
        created_at=CREATED_AT,
        status=artifact_status,
    )
    artifact_digest = canonical_digest(artifact_payload)
    return ApprovalHandle(
        approval_request_id=approval_id,
        request_version=1,
        request_digest=request_digest,
        task_id=task_id,
        task_revision=1,
        run_id=run_id,
        run_revision=2,
        gate_kind=ApprovalGateKind.REPLICATION_CONTRACT,
        artifact_type=ArtifactType.REPLICATION_CONTRACT,
        artifact_id=str(artifact_id),
        artifact_version=1,
        artifact_digest=artifact_digest,
        precondition_digest=(
            precondition_digest
            if precondition_digest is not None
            else approval_precondition_digest(artifact_digest)
        ),
    )


def _human() -> VerifiedHumanCall:
    return VerifiedHumanCall(
        actor=ActorStamp(kind=ActorKind.HUMAN, ref="local-reviewer"),
        authority_kind=AuthorityKind.LOCAL_EXPLICIT_CONFIRMATION,
        authority_version=LOCAL_AUTHORITY_VERSION,
        policy_version=LOCAL_REVIEW_POLICY_VERSION,
        authority_scope=AuthorityScope.LOCAL_REVIEW_ONLY,
    )


async def _seed_pending_approval(
    session: AsyncSession,
    *,
    task_id: UUID = TASK_ID,
    run_id: UUID = RUN_ID,
    artifact_id: UUID = ARTIFACT_ID,
    approval_id: UUID = APPROVAL_ID,
    approval_event_id: UUID = APPROVAL_EVENT_ID,
    request_digest: str = REQUEST_DIGEST,
    precondition_digest: str | None = None,
    gate_kind: ApprovalGateKind = ApprovalGateKind.REPLICATION_CONTRACT,
    artifact_status: str = "awaiting_approval",
    run_state: str = "awaiting_approval",
    artifact_payload_override: dict[str, object] | None = None,
    stale_if: Sequence[Mapping[str, object]] = ({"field": "artifact_digest"},),
    include_approval_event: bool = True,
) -> None:
    created_at = CREATED_AT
    artifact_payload = (
        artifact_payload_override
        if artifact_payload_override is not None
        else _canonical_replication_contract_payload(
            task_id=task_id,
            run_id=run_id,
            artifact_id=artifact_id,
            created_at=created_at,
            status=artifact_status,
        )
    )
    artifact_digest = canonical_digest(artifact_payload)
    raw_input_refs = artifact_payload.get("input_refs")
    artifact_input_refs = list(raw_input_refs) if isinstance(raw_input_refs, list) else []
    bound_precondition_digest = (
        precondition_digest
        if precondition_digest is not None
        else approval_precondition_digest(artifact_digest)
    )
    session.add(
        SvTaskRecord(
            id=task_id,
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            current_revision=1,
            active_run_id=run_id,
            summary={"subject": "Momcozy baby reaction story"},
            created_at=created_at,
            updated_at=created_at,
        )
    )
    session.add(
        SvTaskRevisionRecord(
            task_id=task_id,
            revision=1,
            goal_track="brand_voice_social_resonance",
            decision_question="Is this replication contract ready for local review?",
            subject="Momcozy baby reaction story",
            platform="tiktok",
            market="US",
            language="en-US",
            performance_start=date(2026, 10, 1),
            performance_end=date(2026, 10, 21),
            performance_timezone="America/Los_Angeles",
            stop_condition="Stop before provider execution or publication.",
            initial_rights_state="analysis_only",
            brief_digest="c" * 64,
            created_at=created_at,
        )
    )
    await session.flush()
    session.add(
        SvRunRecord(
            id=run_id,
            task_id=task_id,
            task_revision=1,
            revision=2,
            state=run_state,
            primary_mechanism="experience-pov",
            creative_dimension="experience_pov",
            created_at=created_at,
            updated_at=created_at,
        )
    )
    await session.flush()
    session.add(
        SvArtifactRecord(
            artifact_id=artifact_id,
            version=1,
            task_id=task_id,
            task_revision=1,
            run_id=run_id,
            run_revision=2,
            artifact_type=ArtifactType.REPLICATION_CONTRACT.value,
            schema_version="sv.replication-contract.v1",
            status=artifact_status,
            evidence_level="fact",
            proof_level="local",
            payload=artifact_payload,
            payload_digest=artifact_digest,
            input_refs=artifact_input_refs,
            created_at=created_at,
        )
    )
    session.add(
        SvApprovalRequestRecord(
            id=approval_id,
            request_version=1,
            request_digest=request_digest,
            task_id=task_id,
            task_revision=1,
            run_id=run_id,
            run_revision=2,
            gate_kind=gate_kind.value,
            artifact_type=ArtifactType.REPLICATION_CONTRACT.value,
            artifact_id=str(artifact_id),
            artifact_version=1,
            artifact_digest=artifact_digest,
            precondition_digest=bound_precondition_digest,
            predicted_effects=[{"effect": "allow_next_read_only_stage"}],
            explicit_non_effects=[{"effect": "publish"}],
            evidence_summary={"status": "bounded"},
            limitations=[{"code": "local_review_only"}],
            stale_if=[dict(item) for item in stale_if],
            created_at=created_at,
        )
    )
    await session.flush()
    approval_event_payload = {
        "approval_request_id": str(approval_id),
        "request_version": 1,
        "request_digest": request_digest,
    }
    if include_approval_event:
        session.add(
            SvTaskEventRecord(
                id=approval_event_id,
                event_type=TaskEventType.APPROVAL_REQUESTED.value,
                task_id=task_id,
                run_id=run_id,
                task_revision=1,
                run_revision=2,
                payload=approval_event_payload,
                payload_digest=canonical_digest(approval_event_payload),
                initiated_by_kind=ActorKind.AGENT.value,
                initiated_by_ref="sv-agent",
                executed_by_kind=ActorKind.AGENT.value,
                executed_by_ref="sv-agent",
                causation_receipt_id=None,
            )
        )
    await session.flush()


async def _decision_write_counts(session: AsyncSession) -> tuple[int, int]:
    decisions = await session.scalar(select(func.count()).select_from(SvDecisionEventRecord))
    receipts = await session.scalar(select(func.count()).select_from(SvCommandReceiptRecord))
    assert decisions is not None
    assert receipts is not None
    return decisions, receipts


async def test_decide_records_one_bound_human_decision_and_receipt(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    authority_verifier = FixedAuthorityVerifier()
    service = _service(db_session, authority_verifier=authority_verifier)

    result = await service.decide(
        HumanDecisionCommand(
            handle=_handle(),
            expected_task_revision=1,
            decision=ApprovalDecision.APPROVE,
            rationale="Approved for local review only.",
            idempotency_key="approve-contract-v1",
        ),
        _human(),
    )

    assert result.task_id == TASK_ID
    assert result.task_revision == 1
    assert result.run_id == RUN_ID
    assert result.run_revision == 2
    assert result.approval_request_id == APPROVAL_ID
    assert result.approval_request_version == 1
    assert result.decision is ApprovalDecision.APPROVE
    assert result.event_sequence >= 1
    assert result.replayed is False
    assert authority_verifier.calls == [
        (
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                rationale="Approved for local review only.",
                idempotency_key="approve-contract-v1",
            ),
            _human(),
        )
    ]

    decision = await db_session.scalar(select(SvDecisionEventRecord))
    assert decision is not None
    assert decision.event_type == DecisionEventType.HUMAN_DECISION_RECORDED.value
    assert decision.approval_request_id == APPROVAL_ID
    assert decision.approval_request_version == 1
    assert decision.request_digest == REQUEST_DIGEST
    assert decision.task_id == TASK_ID
    assert decision.task_revision == 1
    assert decision.run_id == RUN_ID
    assert decision.run_revision == 2
    assert decision.decision == ApprovalDecision.APPROVE.value
    assert decision.rationale == "Approved for local review only."
    assert decision.payload == {
        "approval_request_id": str(APPROVAL_ID),
        "decision": ApprovalDecision.APPROVE.value,
    }
    assert decision.payload_digest == canonical_digest(decision.payload)
    assert decision.decided_by_kind == ActorKind.HUMAN.value
    assert decision.decided_by_ref == "local-reviewer"

    assert await db_session.scalar(select(func.count()).select_from(SvDecisionEventRecord)) == 1
    assert await db_session.scalar(select(func.count()).select_from(SvCommandReceiptRecord)) == 1
    assert await db_session.scalar(select(func.count()).select_from(SvTaskRecord)) == 1
    assert await db_session.scalar(select(func.count()).select_from(SvRunRecord)) == 1
    assert await db_session.scalar(select(func.count()).select_from(SvArtifactRecord)) == 1
    assert await db_session.scalar(select(func.count()).select_from(SvApprovalRequestRecord)) == 1


@pytest.mark.parametrize("decision", list(ApprovalDecision))
async def test_each_decision_is_accepted_by_the_factual_approval_replay(
    db_session: AsyncSession,
    decision: ApprovalDecision,
) -> None:
    await _seed_pending_approval(db_session)
    await _service(db_session).decide(
        HumanDecisionCommand(
            handle=_handle(),
            expected_task_revision=1,
            decision=decision,
            idempotency_key=f"{decision.value}-for-replay",
        ),
        _human(),
    )

    projection = await ApprovalReplayWorkspace(db_session).inspect(TASK_ID)

    assert len(projection.approvals) == 1
    approval = projection.approvals[0]
    assert approval.decision_state.value == "decided"
    assert approval.scope_state.value == "current"
    assert approval.decision is decision
    assert projection.timeline.entries[-1].kind.value == "decision"


async def test_decide_replays_the_same_receipt_without_rechecking_stale_state(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    authority_verifier = FixedAuthorityVerifier()
    service = _service(db_session, authority_verifier=authority_verifier)
    command = HumanDecisionCommand(
        handle=_handle(),
        expected_task_revision=1,
        decision=ApprovalDecision.APPROVE,
        rationale="Approved for local review only.",
        idempotency_key="approve-contract-replay",
    )

    first = await service.decide(command, _human())
    replayed = await service.decide(command, _human())

    assert first.replayed is False
    assert replayed == TaskTurn(
        task_id=first.task_id,
        task_revision=first.task_revision,
        run_id=first.run_id,
        run_revision=first.run_revision,
        approval_request_id=first.approval_request_id,
        approval_request_version=first.approval_request_version,
        decision=first.decision,
        event_sequence=first.event_sequence,
        replayed=True,
    )
    assert len(authority_verifier.calls) == 2
    assert await db_session.scalar(select(func.count()).select_from(SvDecisionEventRecord)) == 1
    assert await db_session.scalar(select(func.count()).select_from(SvCommandReceiptRecord)) == 1


async def test_decide_rejects_a_reused_key_with_a_different_server_digest(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    service = _service(db_session)
    command = HumanDecisionCommand(
        handle=_handle(),
        expected_task_revision=1,
        decision=ApprovalDecision.APPROVE,
        rationale="Approved for local review only.",
        idempotency_key="approve-contract-conflict",
    )
    await service.decide(command, _human())

    with pytest.raises(IdempotencyConflict) as exc_info:
        await service.decide(
            replace(command, decision=ApprovalDecision.REJECT),
            _human(),
        )

    assert exc_info.value.code == "IDEMPOTENCY_CONFLICT"
    assert await db_session.scalar(select(func.count()).select_from(SvDecisionEventRecord)) == 1
    assert await db_session.scalar(select(func.count()).select_from(SvCommandReceiptRecord)) == 1


async def test_decide_rejects_agent_impersonation_before_any_write(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    service = _service(db_session)
    agent_call = replace(
        _human(),
        actor=ActorStamp(kind=ActorKind.AGENT, ref="sv-agent"),
    )

    with pytest.raises(HumanActorRequired) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="agent-cannot-approve",
            ),
            agent_call,
        )

    assert exc_info.value.code == "HUMAN_ACTOR_REQUIRED"
    assert await db_session.scalar(select(func.count()).select_from(SvDecisionEventRecord)) == 0
    assert await db_session.scalar(select(func.count()).select_from(SvCommandReceiptRecord)) == 0


async def test_decide_fails_closed_without_a_verified_human_adapter(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    service = HumanApproval(db_session)

    with pytest.raises(AuthorizationUnavailable) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="unverified-human",
            ),
            cast(Any, ActorStamp(kind=ActorKind.HUMAN, ref="unverified")),
        )

    assert exc_info.value.code == "AUTHORIZATION_UNAVAILABLE"
    assert await db_session.scalar(select(func.count()).select_from(SvDecisionEventRecord)) == 0
    assert await db_session.scalar(select(func.count()).select_from(SvCommandReceiptRecord)) == 0


async def test_decide_rejects_service_identity_for_a_human_decision(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    service = _service(db_session)
    service_call = replace(_human(), authority_kind=AuthorityKind.SERVICE_IDENTITY)

    with pytest.raises(ActorUnauthorized) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="service-cannot-approve",
            ),
            service_call,
        )

    assert exc_info.value.code == "ACTOR_UNAUTHORIZED"
    assert await db_session.scalar(select(func.count()).select_from(SvDecisionEventRecord)) == 0
    assert await db_session.scalar(select(func.count()).select_from(SvCommandReceiptRecord)) == 0


@pytest.mark.parametrize(
    "human",
    [
        replace(_human(), authority_version="local-explicit-confirmation.v0"),
        replace(_human(), policy_version="sv-human-approval-local-review.v0"),
    ],
    ids=["authority-version", "policy-version"],
)
async def test_decide_denies_unknown_authority_or_policy_versions(
    db_session: AsyncSession,
    human: VerifiedHumanCall,
) -> None:
    await _seed_pending_approval(db_session)
    service = _service(db_session)

    with pytest.raises(ActorUnauthorized) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="unknown-policy-version",
            ),
            human,
        )

    assert exc_info.value.code == "ACTOR_UNAUTHORIZED"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_rejects_a_stale_task_head_without_writing(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    await db_session.execute(
        update(SvTaskRecord).where(SvTaskRecord.id == TASK_ID).values(current_revision=2)
    )
    service = _service(db_session)

    with pytest.raises(TaskRevisionConflict) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="stale-task-head",
            ),
            _human(),
        )

    assert exc_info.value.code == "TASK_REVISION_CONFLICT"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_rejects_a_stale_run_head_without_writing(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    await db_session.execute(update(SvRunRecord).where(SvRunRecord.id == RUN_ID).values(revision=3))
    service = _service(db_session)

    with pytest.raises(RunRevisionConflict) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="stale-run-head",
            ),
            _human(),
        )

    assert exc_info.value.code == "RUN_REVISION_CONFLICT"
    assert await _decision_write_counts(db_session) == (0, 0)


@pytest.mark.parametrize(
    "handle",
    [
        replace(
            _handle(),
            approval_request_id=UUID("41000000-0000-0000-0000-000000000099"),
        ),
        replace(_handle(), request_version=2),
        replace(_handle(), request_digest="d" * 64),
        replace(
            _handle(),
            artifact_id="41000000-0000-0000-0000-000000000099",
        ),
        replace(_handle(), artifact_version=2),
        replace(_handle(), artifact_digest="e" * 64),
        replace(_handle(), artifact_type=ArtifactType.ADAPTATION_PACKAGE),
        replace(_handle(), gate_kind=ApprovalGateKind.STORYBOARD),
        replace(_handle(), precondition_digest="f" * 64),
    ],
    ids=[
        "request-id",
        "request-version",
        "request-digest",
        "artifact-id",
        "artifact-version",
        "artifact-digest",
        "artifact-type",
        "gate-kind",
        "precondition-digest",
    ],
)
async def test_decide_rejects_any_approval_handle_binding_drift(
    db_session: AsyncSession,
    handle: ApprovalHandle,
) -> None:
    await _seed_pending_approval(db_session)
    service = _service(db_session)

    with pytest.raises(ApprovalStale) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=handle,
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key=f"drift-{handle.request_digest[:1]}-{handle.artifact_digest[:1]}",
            ),
            _human(),
        )

    assert exc_info.value.code == "APPROVAL_STALE"
    assert await _decision_write_counts(db_session) == (0, 0)


@pytest.mark.parametrize(
    ("handle", "expected_task_revision", "error_type"),
    [
        (
            replace(
                _handle(),
                task_id=UUID("41000000-0000-0000-0000-000000000099"),
            ),
            1,
            TaskNotFound,
        ),
        (replace(_handle(), task_revision=2), 2, TaskRevisionConflict),
        (
            replace(
                _handle(),
                run_id=UUID("41000000-0000-0000-0000-000000000099"),
            ),
            1,
            RunRevisionConflict,
        ),
        (replace(_handle(), run_revision=3), 1, RunRevisionConflict),
    ],
    ids=["task-id", "task-revision", "run-id", "run-revision"],
)
async def test_decide_rejects_task_and_run_handle_drift(
    db_session: AsyncSession,
    handle: ApprovalHandle,
    expected_task_revision: int,
    error_type: type[Exception],
) -> None:
    await _seed_pending_approval(db_session)

    with pytest.raises(error_type):
        await _service(db_session).decide(
            HumanDecisionCommand(
                handle=handle,
                expected_task_revision=expected_task_revision,
                decision=ApprovalDecision.APPROVE,
                idempotency_key=f"scope-drift-{handle.task_id}-{handle.run_id}",
            ),
            _human(),
        )

    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_rejects_an_input_precondition_change_without_writing(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session, precondition_digest="0" * 64)
    service = _service(db_session)

    with pytest.raises(ApprovalStale) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(precondition_digest="0" * 64),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="changed-input-precondition",
            ),
            _human(),
        )

    assert exc_info.value.code == "APPROVAL_STALE"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_fails_closed_when_preconditions_cannot_be_resolved(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(
        db_session,
        stale_if=({"field": "unsupported_dependency"},),
    )
    service = _service(db_session)

    with pytest.raises(ApprovalStale) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="unresolved-precondition",
            ),
            _human(),
        )

    assert exc_info.value.code == "APPROVAL_STALE"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_uses_the_built_in_authoritative_precondition_resolver(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    service = _service(db_session)

    result = await service.decide(
        HumanDecisionCommand(
            handle=_handle(),
            expected_task_revision=1,
            decision=ApprovalDecision.APPROVE,
            idempotency_key="authoritative-precondition",
        ),
        _human(),
    )

    assert result.decision is ApprovalDecision.APPROVE
    assert await _decision_write_counts(db_session) == (1, 1)


async def test_decide_rejects_an_unjournaled_approval_request_without_writing(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session, include_approval_event=False)
    service = _service(db_session)

    with pytest.raises(JournalIntegrityError) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="unjournaled-request",
            ),
            _human(),
        )

    assert exc_info.value.code == "JOURNAL_INTEGRITY_ERROR"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_rejects_a_malformed_duplicate_approval_request_event(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    duplicate_payload = {
        "approval_request_id": str(APPROVAL_ID),
        "request_version": 1,
        "request_digest": "0" * 64,
        "unexpected": "field",
    }
    db_session.add(
        SvTaskEventRecord(
            id=uuid4(),
            event_type=TaskEventType.APPROVAL_REQUESTED.value,
            task_id=TASK_ID,
            run_id=RUN_ID,
            task_revision=1,
            run_revision=2,
            payload=duplicate_payload,
            payload_digest=canonical_digest(duplicate_payload),
            initiated_by_kind=ActorKind.AGENT.value,
            initiated_by_ref="sv-agent",
            executed_by_kind=ActorKind.AGENT.value,
            executed_by_ref="sv-agent",
            causation_receipt_id=None,
        )
    )
    await db_session.flush()

    with pytest.raises(JournalIntegrityError) as exc_info:
        await _service(db_session).decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="duplicate-request-event",
            ),
            _human(),
        )

    assert exc_info.value.code == "JOURNAL_INTEGRITY_ERROR"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_rejects_a_noncanonical_artifact_payload(
    db_session: AsyncSession,
) -> None:
    corrupt_payload: dict[str, object] = {"schema_version": "sv.replication-contract.v1"}
    artifact_digest = canonical_digest(corrupt_payload)
    precondition_digest = approval_precondition_digest(artifact_digest)
    await _seed_pending_approval(
        db_session,
        artifact_payload_override=corrupt_payload,
        precondition_digest=precondition_digest,
    )
    handle = replace(
        _handle(),
        artifact_digest=artifact_digest,
        precondition_digest=precondition_digest,
    )

    with pytest.raises(JournalIntegrityError) as exc_info:
        await _service(db_session).decide(
            HumanDecisionCommand(
                handle=handle,
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="noncanonical-artifact",
            ),
            _human(),
        )

    assert exc_info.value.code == "JOURNAL_INTEGRITY_ERROR"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_rejects_a_stale_artifact_status_without_writing(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session, artifact_status="stale")
    service = _service(db_session)

    with pytest.raises(ApprovalStale) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(artifact_status="stale"),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="stale-artifact-status",
            ),
            _human(),
        )

    assert exc_info.value.code == "APPROVAL_STALE"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_rejects_a_superseded_artifact_version_without_writing(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    artifact_payload = {"schema_version": "sv.replication-contract.v1", "revision": 2}
    db_session.add(
        SvArtifactRecord(
            artifact_id=ARTIFACT_ID,
            version=2,
            task_id=TASK_ID,
            task_revision=1,
            run_id=RUN_ID,
            run_revision=2,
            artifact_type=ArtifactType.REPLICATION_CONTRACT.value,
            schema_version="sv.replication-contract.v1",
            status="awaiting_approval",
            evidence_level="fact",
            proof_level="local",
            payload=artifact_payload,
            payload_digest=canonical_digest(artifact_payload),
            input_refs=[],
            created_at=datetime(2026, 10, 22, 8, 1, tzinfo=UTC),
        )
    )
    await db_session.flush()
    service = _service(db_session)

    with pytest.raises(ApprovalStale) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="newer-artifact-version",
            ),
            _human(),
        )

    assert exc_info.value.code == "APPROVAL_STALE"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_decide_rejects_a_second_decision_with_a_new_key(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    service = _service(db_session)
    await service.decide(
        HumanDecisionCommand(
            handle=_handle(),
            expected_task_revision=1,
            decision=ApprovalDecision.APPROVE,
            idempotency_key="first-decision",
        ),
        _human(),
    )

    with pytest.raises(ApprovalAlreadyDecided) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.REJECT,
                idempotency_key="second-decision",
            ),
            _human(),
        )

    assert exc_info.value.code == "APPROVAL_ALREADY_DECIDED"
    assert await _decision_write_counts(db_session) == (1, 1)


async def test_deciding_one_request_does_not_resolve_a_parallel_request(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    second_id = UUID("41000000-0000-0000-0000-000000000007")
    second_digest = "7" * 64
    handle = _handle()
    db_session.add(
        SvApprovalRequestRecord(
            id=second_id,
            request_version=1,
            request_digest=second_digest,
            task_id=TASK_ID,
            task_revision=1,
            run_id=RUN_ID,
            run_revision=2,
            gate_kind=ApprovalGateKind.REPLICATION_CONTRACT.value,
            artifact_type=ArtifactType.REPLICATION_CONTRACT.value,
            artifact_id=str(ARTIFACT_ID),
            artifact_version=1,
            artifact_digest=handle.artifact_digest,
            precondition_digest=handle.precondition_digest,
            predicted_effects=[{"effect": "allow_next_read_only_stage"}],
            explicit_non_effects=[{"effect": "publish"}],
            evidence_summary={"status": "bounded"},
            limitations=[{"code": "local_review_only"}],
            stale_if=[{"field": "artifact_digest"}],
            created_at=CREATED_AT,
        )
    )
    second_event_payload = {
        "approval_request_id": str(second_id),
        "request_version": 1,
        "request_digest": second_digest,
    }
    db_session.add(
        SvTaskEventRecord(
            id=uuid4(),
            event_type=TaskEventType.APPROVAL_REQUESTED.value,
            task_id=TASK_ID,
            run_id=RUN_ID,
            task_revision=1,
            run_revision=2,
            payload=second_event_payload,
            payload_digest=canonical_digest(second_event_payload),
            initiated_by_kind=ActorKind.AGENT.value,
            initiated_by_ref="sv-agent",
            executed_by_kind=ActorKind.AGENT.value,
            executed_by_ref="sv-agent",
            causation_receipt_id=None,
        )
    )
    await db_session.flush()

    await _service(db_session).decide(
        HumanDecisionCommand(
            handle=handle,
            expected_task_revision=1,
            decision=ApprovalDecision.APPROVE,
            idempotency_key="approve-only-first-request",
        ),
        _human(),
    )

    decided_request_ids = set(
        await db_session.scalars(select(SvDecisionEventRecord.approval_request_id))
    )
    assert decided_request_ids == {APPROVAL_ID}
    assert second_id not in decided_request_ids
    assert await db_session.scalar(select(func.count()).select_from(SvApprovalRequestRecord)) == 2


async def test_request_evidence_closes_only_the_existing_request(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    service = _service(db_session)

    result = await service.decide(
        HumanDecisionCommand(
            handle=_handle(),
            expected_task_revision=1,
            decision=ApprovalDecision.REQUEST_EVIDENCE,
            rationale="Show the source binding before approval.",
            idempotency_key="request-more-evidence",
        ),
        _human(),
    )

    assert result.decision is ApprovalDecision.REQUEST_EVIDENCE
    decision = await db_session.scalar(select(SvDecisionEventRecord))
    assert decision is not None
    assert decision.decision == ApprovalDecision.REQUEST_EVIDENCE.value
    assert await db_session.scalar(select(func.count()).select_from(SvApprovalRequestRecord)) == 1
    assert await _decision_write_counts(db_session) == (1, 1)


@pytest.mark.parametrize(
    "decision",
    [ApprovalDecision.REJECT, ApprovalDecision.STOP],
)
async def test_reject_and_stop_are_recorded_as_closed_human_decisions(
    db_session: AsyncSession,
    decision: ApprovalDecision,
) -> None:
    await _seed_pending_approval(db_session)
    result = await _service(db_session).decide(
        HumanDecisionCommand(
            handle=_handle(),
            expected_task_revision=1,
            decision=decision,
            idempotency_key=f"record-{decision.value}",
        ),
        _human(),
    )

    assert result.decision is decision
    stored = await db_session.scalar(select(SvDecisionEventRecord))
    assert stored is not None
    assert stored.decision == decision.value
    assert await _decision_write_counts(db_session) == (1, 1)


@pytest.mark.parametrize(
    "gate_kind",
    [
        ApprovalGateKind.FACT,
        ApprovalGateKind.REFERENCE_RIGHTS,
        ApprovalGateKind.CHILD_SAFETY,
        ApprovalGateKind.MEDIA_INTEGRITY,
        ApprovalGateKind.SOURCE_USE,
        ApprovalGateKind.ORIGINALITY,
        ApprovalGateKind.LEGAL,
        ApprovalGateKind.COMMERCIAL,
        ApprovalGateKind.PLATFORM,
        ApprovalGateKind.DEPLOYMENT,
        ApprovalGateKind.PRODUCTION,
    ],
)
async def test_local_review_authority_cannot_cross_independent_gate_boundaries(
    db_session: AsyncSession,
    gate_kind: ApprovalGateKind,
) -> None:
    await _seed_pending_approval(db_session, gate_kind=gate_kind)
    service = _service(db_session)

    with pytest.raises(ActorUnauthorized) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=replace(_handle(), gate_kind=gate_kind),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key=f"unauthorized-{gate_kind.value}",
            ),
            _human(),
        )

    assert exc_info.value.code == "ACTOR_UNAUTHORIZED"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_self_declared_verified_human_is_not_trusted_without_an_authority_verifier(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    service = HumanApproval(db_session)

    with pytest.raises(AuthorizationUnavailable):
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="self-declared-human",
            ),
            _human(),
        )

    assert await _decision_write_counts(db_session) == (0, 0)


async def test_trusted_authority_verifier_can_deny_a_declared_human_call(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session)
    service = _service(
        db_session,
        authority_verifier=FixedAuthorityVerifier(verified=False),
    )

    with pytest.raises(ActorUnauthorized) as exc_info:
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="authority-denied-human",
            ),
            _human(),
        )

    assert exc_info.value.code == "ACTOR_UNAUTHORIZED"
    assert await _decision_write_counts(db_session) == (0, 0)


async def test_storyboard_gate_cannot_approve_a_replication_contract_target(
    db_session: AsyncSession,
) -> None:
    await _seed_pending_approval(db_session, gate_kind=ApprovalGateKind.STORYBOARD)
    service = _service(db_session)

    with pytest.raises(ApprovalStale):
        await service.decide(
            HumanDecisionCommand(
                handle=replace(_handle(), gate_kind=ApprovalGateKind.STORYBOARD),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key="storyboard-cannot-use-contract-target",
            ),
            _human(),
        )

    assert await _decision_write_counts(db_session) == (0, 0)


@pytest.mark.parametrize("run_state", ["running", "blocked", "stopped", "failed"])
async def test_decide_rejects_a_run_that_is_not_awaiting_approval(
    db_session: AsyncSession,
    run_state: str,
) -> None:
    await _seed_pending_approval(db_session, run_state=run_state)
    service = _service(db_session)

    with pytest.raises(ApprovalStale):
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key=f"run-state-{run_state}",
            ),
            _human(),
        )

    assert await _decision_write_counts(db_session) == (0, 0)


@pytest.mark.parametrize(
    "artifact_status",
    ["draft", "validated", "blocked", "approved", "final_with_limits"],
)
async def test_decide_rejects_an_artifact_that_is_not_awaiting_approval(
    db_session: AsyncSession,
    artifact_status: str,
) -> None:
    await _seed_pending_approval(db_session, artifact_status=artifact_status)
    service = _service(db_session)

    with pytest.raises(ApprovalStale):
        await service.decide(
            HumanDecisionCommand(
                handle=_handle(artifact_status=artifact_status),
                expected_task_revision=1,
                decision=ApprovalDecision.APPROVE,
                idempotency_key=f"artifact-state-{artifact_status}",
            ),
            _human(),
        )

    assert await _decision_write_counts(db_session) == (0, 0)


@pytest.mark.parametrize(
    "event_sequence",
    [999, True],
    ids=["orphaned-event", "boolean-is-not-an-integer"],
)
async def test_receipt_replay_rejects_an_invalid_decision_event_binding(
    db_session: AsyncSession,
    event_sequence: int | bool,
) -> None:
    await _seed_pending_approval(db_session)
    command = HumanDecisionCommand(
        handle=_handle(),
        expected_task_revision=1,
        decision=ApprovalDecision.APPROVE,
        idempotency_key="orphaned-receipt",
    )
    human = _human()
    scope = f"sv.approval.{APPROVAL_ID}.1.decide.v1"
    input_digest = canonical_digest(
        {
            "command_type": "approval.decide.v1",
            "handle": command.handle.to_payload(),
            "expected_task_revision": 1,
            "decision": command.decision.value,
            "rationale": None,
            "human": human.to_digest_payload(),
        }
    )
    result_payload = {
        "approval_request_id": str(APPROVAL_ID),
        "approval_request_version": 1,
        "task_id": str(TASK_ID),
        "task_revision": 1,
        "run_id": str(RUN_ID),
        "run_revision": 2,
        "decision": ApprovalDecision.APPROVE.value,
        "event_sequence": event_sequence,
    }
    db_session.add(
        SvCommandReceiptRecord(
            id=uuid4(),
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            task_id=TASK_ID,
            idempotency_scope=scope,
            idempotency_key=command.idempotency_key,
            command_type="approval.decide.v1",
            expected_task_revision=1,
            input_digest=input_digest,
            result_payload=result_payload,
            result_digest=canonical_digest(result_payload),
        )
    )
    await db_session.flush()
    service = _service(db_session)

    with pytest.raises(JournalIntegrityError):
        await service.decide(command, human)

    assert await _decision_write_counts(db_session) == (0, 1)


def _concurrency_database_url() -> str:
    value = os.getenv("SV_CONCURRENCY_TEST_DATABASE_URL")
    if value is None:
        pytest.skip("SV_CONCURRENCY_TEST_DATABASE_URL is required for committed concurrency tests")
    assert value is not None
    return value


async def test_concurrent_same_decision_converges_on_one_receipt() -> None:
    engine = create_async_engine(_concurrency_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    task_id = uuid4()
    run_id = uuid4()
    artifact_id = uuid4()
    approval_id = uuid4()
    request_digest = "1" * 64
    async with sessions() as setup_session:
        await _seed_pending_approval(
            setup_session,
            task_id=task_id,
            run_id=run_id,
            artifact_id=artifact_id,
            approval_id=approval_id,
            approval_event_id=uuid4(),
            request_digest=request_digest,
        )
        await setup_session.commit()
    handle = _handle(
        task_id=task_id,
        run_id=run_id,
        artifact_id=artifact_id,
        approval_id=approval_id,
        request_digest=request_digest,
    )
    command = HumanDecisionCommand(
        handle=handle,
        expected_task_revision=1,
        decision=ApprovalDecision.APPROVE,
        idempotency_key=f"same-{approval_id}",
    )

    async def decide_once() -> TaskTurn:
        async with sessions() as session:
            result = await _service(session).decide(command, _human())
            await session.commit()
            return result

    try:
        first, second = await asyncio.gather(decide_once(), decide_once())
        assert sorted((first.replayed, second.replayed)) == [False, True]
        assert first.event_sequence == second.event_sequence
        async with sessions() as read_session:
            decisions = await read_session.scalar(
                select(func.count())
                .select_from(SvDecisionEventRecord)
                .where(SvDecisionEventRecord.approval_request_id == approval_id)
            )
            receipts = await read_session.scalar(
                select(func.count())
                .select_from(SvCommandReceiptRecord)
                .where(SvCommandReceiptRecord.task_id == task_id)
            )
        assert decisions == 1
        assert receipts == 1
    finally:
        await engine.dispose()


async def test_concurrent_distinct_decisions_allow_exactly_one_human_event() -> None:
    engine = create_async_engine(_concurrency_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    task_id = uuid4()
    run_id = uuid4()
    artifact_id = uuid4()
    approval_id = uuid4()
    request_digest = "3" * 64
    async with sessions() as setup_session:
        await _seed_pending_approval(
            setup_session,
            task_id=task_id,
            run_id=run_id,
            artifact_id=artifact_id,
            approval_id=approval_id,
            approval_event_id=uuid4(),
            request_digest=request_digest,
        )
        await setup_session.commit()
    handle = _handle(
        task_id=task_id,
        run_id=run_id,
        artifact_id=artifact_id,
        approval_id=approval_id,
        request_digest=request_digest,
    )

    async def decide_once(
        decision: ApprovalDecision,
        key: str,
    ) -> TaskTurn | ApprovalAlreadyDecided:
        async with sessions() as session:
            try:
                result = await _service(session).decide(
                    HumanDecisionCommand(
                        handle=handle,
                        expected_task_revision=1,
                        decision=decision,
                        idempotency_key=key,
                    ),
                    _human(),
                )
                await session.commit()
                return result
            except ApprovalAlreadyDecided as exc:
                await session.rollback()
                return exc

    try:
        outcomes = await asyncio.gather(
            decide_once(ApprovalDecision.APPROVE, f"approve-{approval_id}"),
            decide_once(ApprovalDecision.REJECT, f"reject-{approval_id}"),
        )
        successes = [item for item in outcomes if isinstance(item, TaskTurn)]
        conflicts = [item for item in outcomes if isinstance(item, ApprovalAlreadyDecided)]
        assert len(successes) == 1
        assert len(conflicts) == 1
        assert conflicts[0].code == "APPROVAL_ALREADY_DECIDED"
        async with sessions() as read_session:
            decisions = await read_session.scalar(
                select(func.count())
                .select_from(SvDecisionEventRecord)
                .where(SvDecisionEventRecord.approval_request_id == approval_id)
            )
            receipts = await read_session.scalar(
                select(func.count())
                .select_from(SvCommandReceiptRecord)
                .where(SvCommandReceiptRecord.task_id == task_id)
            )
        assert decisions == 1
        assert receipts == 1
    finally:
        await engine.dispose()


async def test_concurrent_same_key_different_decisions_conflict_without_duplicate() -> None:
    engine = create_async_engine(_concurrency_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    task_id = uuid4()
    run_id = uuid4()
    artifact_id = uuid4()
    approval_id = uuid4()
    request_digest = "5" * 64
    async with sessions() as setup_session:
        await _seed_pending_approval(
            setup_session,
            task_id=task_id,
            run_id=run_id,
            artifact_id=artifact_id,
            approval_id=approval_id,
            approval_event_id=uuid4(),
            request_digest=request_digest,
        )
        await setup_session.commit()
    handle = _handle(
        task_id=task_id,
        run_id=run_id,
        artifact_id=artifact_id,
        approval_id=approval_id,
        request_digest=request_digest,
    )
    key = f"same-key-{approval_id}"

    async def decide_once(
        decision: ApprovalDecision,
    ) -> TaskTurn | IdempotencyConflict:
        async with sessions() as session:
            try:
                result = await _service(session).decide(
                    HumanDecisionCommand(
                        handle=handle,
                        expected_task_revision=1,
                        decision=decision,
                        idempotency_key=key,
                    ),
                    _human(),
                )
                await session.commit()
                return result
            except IdempotencyConflict as exc:
                await session.rollback()
                return exc

    try:
        outcomes = await asyncio.gather(
            decide_once(ApprovalDecision.APPROVE),
            decide_once(ApprovalDecision.REJECT),
        )
        assert sum(isinstance(item, TaskTurn) for item in outcomes) == 1
        assert sum(isinstance(item, IdempotencyConflict) for item in outcomes) == 1
        async with sessions() as read_session:
            assert (
                await read_session.scalar(
                    select(func.count())
                    .select_from(SvDecisionEventRecord)
                    .where(SvDecisionEventRecord.approval_request_id == approval_id)
                )
                == 1
            )
            assert (
                await read_session.scalar(
                    select(func.count())
                    .select_from(SvCommandReceiptRecord)
                    .where(SvCommandReceiptRecord.task_id == task_id)
                )
                == 1
            )
    finally:
        await engine.dispose()


async def test_concurrent_new_artifact_version_makes_the_old_request_stale() -> None:
    engine = create_async_engine(_concurrency_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    task_id = uuid4()
    run_id = uuid4()
    artifact_id = uuid4()
    approval_id = uuid4()
    request_digest = "6" * 64
    async with sessions() as setup_session:
        await _seed_pending_approval(
            setup_session,
            task_id=task_id,
            run_id=run_id,
            artifact_id=artifact_id,
            approval_id=approval_id,
            approval_event_id=uuid4(),
            request_digest=request_digest,
        )
        await setup_session.commit()
    handle = _handle(
        task_id=task_id,
        run_id=run_id,
        artifact_id=artifact_id,
        approval_id=approval_id,
        request_digest=request_digest,
    )
    created_at = datetime(2026, 10, 22, 8, 1, tzinfo=UTC)
    next_payload = _canonical_replication_contract_payload(
        task_id=task_id,
        run_id=run_id,
        artifact_id=artifact_id,
        created_at=created_at,
    )
    next_payload["version"] = 2
    next_payload = bind_artifact_digest(next_payload)
    next_input_refs = next_payload.get("input_refs")
    assert isinstance(next_input_refs, list)

    async with sessions() as writer_session:
        writer_session.add(
            SvArtifactRecord(
                artifact_id=artifact_id,
                version=2,
                task_id=task_id,
                task_revision=1,
                run_id=run_id,
                run_revision=2,
                artifact_type=ArtifactType.REPLICATION_CONTRACT.value,
                schema_version="sv.replication-contract.v1",
                status="awaiting_approval",
                evidence_level="fact",
                proof_level="local",
                payload=next_payload,
                payload_digest=canonical_digest(next_payload),
                input_refs=list(next_input_refs),
                created_at=created_at,
            )
        )
        await writer_session.flush()

        async def decide_old_version() -> ApprovalStale:
            async with sessions() as decision_session:
                try:
                    await _service(decision_session).decide(
                        HumanDecisionCommand(
                            handle=handle,
                            expected_task_revision=1,
                            decision=ApprovalDecision.APPROVE,
                            idempotency_key=f"racing-version-{approval_id}",
                        ),
                        _human(),
                    )
                except ApprovalStale as exc:
                    await decision_session.rollback()
                    return exc
                raise AssertionError("old approval unexpectedly succeeded")

        decision_task = asyncio.create_task(decide_old_version())
        saw_waiting_share_lock = False
        async with sessions() as observer_session:
            for _ in range(100):
                waiting = await observer_session.scalar(
                    text(
                        "SELECT count(*) FROM pg_locks "
                        "WHERE relation = 'sv_artifacts'::regclass "
                        "AND mode = 'ShareLock' AND NOT granted"
                    )
                )
                if waiting and waiting > 0:
                    saw_waiting_share_lock = True
                    break
                await asyncio.sleep(0.01)
        assert saw_waiting_share_lock is True
        await writer_session.commit()
        stale = await asyncio.wait_for(decision_task, timeout=5)
        assert stale.code == "APPROVAL_STALE"

    async with sessions() as read_session:
        assert (
            await read_session.scalar(
                select(func.count())
                .select_from(SvDecisionEventRecord)
                .where(SvDecisionEventRecord.approval_request_id == approval_id)
            )
            == 0
        )
        assert (
            await read_session.scalar(
                select(func.count())
                .select_from(SvCommandReceiptRecord)
                .where(SvCommandReceiptRecord.task_id == task_id)
            )
            == 0
        )
    await engine.dispose()
