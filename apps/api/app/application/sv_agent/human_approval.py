from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.sv_agent_models import (
    SvApprovalRequestRecord,
    SvArtifactRecord,
    SvCommandReceiptRecord,
    SvDecisionEventRecord,
    SvRunRecord,
    SvTaskEventRecord,
    SvTaskRecord,
)
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.domain.common.canonical import (
    CanonicalJsonVersion,
    canonical_digest,
    verify_canonical_digest,
)
from app.domain.sv_agent.artifact_contracts import ArtifactValidationError, validate_artifact
from app.domain.sv_agent.entities import RunState
from app.domain.sv_agent.errors import (
    ActorUnauthorized,
    ApprovalAlreadyDecided,
    ApprovalStale,
    AuthorizationUnavailable,
    HumanActorRequired,
    IdempotencyConflict,
    JournalIntegrityError,
    RunRevisionConflict,
    SeparationOfDutiesViolation,
    TaskNotFound,
    TaskRevisionConflict,
)
from app.domain.sv_agent.planning import ApprovalHandle
from app.domain.sv_agent.runtime_records import (
    ActorKind,
    ActorStamp,
    ApprovalDecision,
    ApprovalGateKind,
    ArtifactStatus,
    ArtifactType,
    DecisionEventType,
    TaskEventType,
    validate_event_payload,
)

LOCAL_AUTHORITY_VERSION = "local-explicit-confirmation.v1"
LOCAL_REVIEW_POLICY_VERSION = "sv-human-approval-local-review.v1"
_DECIDE_COMMAND_TYPE = "approval.decide.v1"
_LOCAL_REVIEW_GATES = frozenset(
    {
        ApprovalGateKind.REPLICATION_CONTRACT,
        ApprovalGateKind.STORYBOARD,
    }
)
_SUPPORTED_GATE_TARGETS = {
    ApprovalGateKind.REPLICATION_CONTRACT: ArtifactType.REPLICATION_CONTRACT,
}
_ARTIFACT_DIGEST_STALE_IF = ({"field": "artifact_digest"},)
_PRECONDITION_SCHEMA_VERSION = "sv.approval-precondition.v1"


class AuthorityKind(StrEnum):
    LOCAL_EXPLICIT_CONFIRMATION = "local_explicit_confirmation"
    SERVICE_IDENTITY = "service_identity"
    AUTHENTICATED_MEMBERSHIP = "authenticated_membership"


class AuthorityScope(StrEnum):
    LOCAL_REVIEW_ONLY = "local_review_only"
    AUTHENTICATED_GOVERNANCE = "authenticated_governance"


@dataclass(frozen=True, slots=True)
class VerifiedHumanCall:
    actor: ActorStamp
    authority_kind: AuthorityKind
    authority_version: str
    policy_version: str
    authority_scope: AuthorityScope

    def __post_init__(self) -> None:
        if not isinstance(self.actor, ActorStamp):
            raise TypeError("verified_human_actor_invalid")
        if not isinstance(self.authority_kind, AuthorityKind) or not isinstance(
            self.authority_scope, AuthorityScope
        ):
            raise TypeError("verified_human_authority_invalid")
        _require_text(self.authority_version, "verified_human_authority_version_invalid")
        _require_text(self.policy_version, "verified_human_policy_version_invalid")

    def to_digest_payload(self) -> dict[str, str]:
        return {
            "actor_kind": self.actor.kind.value,
            "actor_ref": self.actor.ref,
            "authority_kind": self.authority_kind.value,
            "authority_version": self.authority_version,
            "policy_version": self.policy_version,
            "authority_scope": self.authority_scope.value,
        }


@dataclass(frozen=True, slots=True)
class HumanDecisionCommand:
    handle: ApprovalHandle
    expected_task_revision: int
    decision: ApprovalDecision
    idempotency_key: str
    rationale: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.handle, ApprovalHandle):
            raise TypeError("approval_handle_invalid")
        if self.expected_task_revision < 1:
            raise ValueError("expected_task_revision_invalid")
        if not isinstance(self.decision, ApprovalDecision):
            raise TypeError("approval_decision_invalid")
        _require_text(self.idempotency_key, "idempotency_key_invalid")
        if self.rationale is not None:
            _require_text(self.rationale, "approval_rationale_invalid", maximum=2_000)


class HumanAuthorityVerifier(Protocol):
    """Trust-boundary adapter supplied only by the application composition root."""

    async def verify_human_call(
        self,
        *,
        command: HumanDecisionCommand,
        human: VerifiedHumanCall,
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class TaskTurn:
    task_id: UUID
    task_revision: int
    run_id: UUID
    run_revision: int
    approval_request_id: UUID
    approval_request_version: int
    decision: ApprovalDecision
    event_sequence: int
    replayed: bool


class HumanApproval:
    def __init__(
        self,
        session: AsyncSession,
        *,
        authority_verifier: HumanAuthorityVerifier | None = None,
        tenant_id: UUID | None = None,
    ) -> None:
        self._session = session
        self._authority_verifier = authority_verifier
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def decide(
        self,
        command: HumanDecisionCommand,
        human: VerifiedHumanCall,
    ) -> TaskTurn:
        self._authorize(command, human)
        await self._verify_authority(command, human)
        handle = command.handle
        if command.expected_task_revision != handle.task_revision:
            raise TaskRevisionConflict("approval handle does not match expected task revision")
        expected_target = _SUPPORTED_GATE_TARGETS.get(handle.gate_kind)
        if expected_target is None or handle.artifact_type is not expected_target:
            raise ApprovalStale("approval target resolver is unavailable for this gate")

        key = command.idempotency_key
        scope = f"sv.approval.{handle.approval_request_id}.{handle.request_version}.decide.v1"
        command_payload = {
            "command_type": _DECIDE_COMMAND_TYPE,
            "handle": handle.to_payload(),
            "expected_task_revision": command.expected_task_revision,
            "decision": command.decision.value,
            "rationale": command.rationale,
            "human": human.to_digest_payload(),
        }
        input_digest = canonical_digest(command_payload, version=CanonicalJsonVersion.STRICT_V2)
        await self._lock_key(f"receipt:{scope}:{key}")
        replayed = await self._replay_receipt(scope, key, command_payload, command, human)
        if replayed is not None:
            return replayed

        # The current schema has no lockable Artifact head. SHARE conflicts with the
        # ROW EXCLUSIVE lock taken by every INSERT/UPDATE/DELETE, closing the phantom
        # version window until this short, provider-free transaction completes.
        await self._session.execute(text("LOCK TABLE sv_artifacts IN SHARE MODE"))

        task = await self._session.scalar(
            select(SvTaskRecord)
            .where(
                SvTaskRecord.id == handle.task_id,
                SvTaskRecord.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        if task is None:
            raise TaskNotFound(str(handle.task_id))
        if task.current_revision != command.expected_task_revision:
            raise TaskRevisionConflict(
                f"expected task revision {command.expected_task_revision} is stale"
            )
        if task.active_run_id != handle.run_id:
            raise RunRevisionConflict("approval run is no longer active")

        run = await self._session.scalar(
            select(SvRunRecord)
            .where(
                SvRunRecord.id == handle.run_id,
                SvRunRecord.task_id == handle.task_id,
            )
            .with_for_update()
        )
        if run is None or run.revision != handle.run_revision:
            raise RunRevisionConflict(f"expected run revision {handle.run_revision} is stale")
        if run.task_revision != handle.task_revision:
            raise JournalIntegrityError("approval_run_task_binding_invalid")
        if run.state != RunState.AWAITING_APPROVAL.value:
            raise ApprovalStale("approval run is no longer awaiting approval")

        request = await self._session.scalar(
            select(SvApprovalRequestRecord)
            .where(
                SvApprovalRequestRecord.id == handle.approval_request_id,
                SvApprovalRequestRecord.request_version == handle.request_version,
            )
            .with_for_update()
        )
        if request is None or not _request_matches_handle(request, handle):
            raise ApprovalStale("approval request no longer matches the supplied handle")
        await self._assert_request_journaled(request)
        await self._assert_separation_of_duties(request, human)

        existing_decision = await self._session.scalar(
            select(SvDecisionEventRecord.id).where(
                SvDecisionEventRecord.approval_request_id == request.id,
                SvDecisionEventRecord.approval_request_version == request.request_version,
            )
        )
        if existing_decision is not None:
            raise ApprovalAlreadyDecided("approval request already has a human decision")

        try:
            artifact_id = UUID(request.artifact_id)
        except ValueError as exc:
            raise ApprovalStale("approval target identity is not resolvable") from exc
        artifact = await self._session.scalar(
            select(SvArtifactRecord)
            .where(
                SvArtifactRecord.artifact_id == artifact_id,
                SvArtifactRecord.version == request.artifact_version,
            )
            .with_for_update()
        )
        if artifact is None or not _artifact_matches_request(artifact, request):
            raise ApprovalStale("approval target no longer matches the request")
        _assert_canonical_artifact(artifact, task=task, run=run)
        newest_version = await self._session.scalar(
            select(func.max(SvArtifactRecord.version)).where(
                SvArtifactRecord.artifact_id == artifact_id
            )
        )
        if (
            newest_version is None
            or newest_version != artifact.version
            or artifact.status != ArtifactStatus.AWAITING_APPROVAL.value
        ):
            raise ApprovalStale("approval target is no longer awaiting approval")

        stale_if = _stale_conditions(request.stale_if)
        if stale_if != _ARTIFACT_DIGEST_STALE_IF:
            raise ApprovalStale("approval preconditions use an unsupported stale rule")
        current_precondition_digest = approval_precondition_digest(artifact.payload_digest)
        if current_precondition_digest != request.precondition_digest:
            raise ApprovalStale("approval preconditions cannot be proven current")

        receipt_id = uuid4()
        event_sequence = await self._next_event_sequence()
        decision_payload = validate_event_payload(
            {
                "approval_request_id": str(request.id),
                "decision": command.decision.value,
            }
        )
        result_payload = {
            "approval_request_id": str(request.id),
            "approval_request_version": request.request_version,
            "task_id": str(request.task_id),
            "task_revision": request.task_revision,
            "run_id": str(request.run_id),
            "run_revision": request.run_revision,
            "decision": command.decision.value,
            "event_sequence": event_sequence,
        }
        self._session.add(
            SvCommandReceiptRecord(
                id=receipt_id,
                tenant_id=self._tenant_id,
                task_id=request.task_id,
                idempotency_scope=scope,
                idempotency_key=key,
                command_type=_DECIDE_COMMAND_TYPE,
                expected_task_revision=command.expected_task_revision,
                input_digest=input_digest,
                result_payload=result_payload,
                result_digest=canonical_digest(result_payload, version=CanonicalJsonVersion.STRICT_V2),
                canonical_version=CanonicalJsonVersion.STRICT_V2.value,
            )
        )
        await self._session.flush()
        self._session.add(
            SvDecisionEventRecord(
                id=uuid4(),
                event_sequence=event_sequence,
                event_type=DecisionEventType.HUMAN_DECISION_RECORDED.value,
                approval_request_id=request.id,
                approval_request_version=request.request_version,
                request_digest=request.request_digest,
                task_id=request.task_id,
                task_revision=request.task_revision,
                run_id=request.run_id,
                run_revision=request.run_revision,
                decision=command.decision.value,
                rationale=command.rationale,
                payload=decision_payload,
                payload_digest=canonical_digest(
                    decision_payload, version=CanonicalJsonVersion.STRICT_V2
                ),
                canonical_version=CanonicalJsonVersion.STRICT_V2.value,
                decided_by_kind=human.actor.kind.value,
                decided_by_ref=human.actor.ref,
            )
        )
        await self._session.flush()
        return _turn_from_payload(result_payload, replayed=False)

    @staticmethod
    def _authorize(command: HumanDecisionCommand, human: VerifiedHumanCall) -> None:
        if not isinstance(human, VerifiedHumanCall):
            raise AuthorizationUnavailable("verified human authority is unavailable")
        if human.actor.kind is not ActorKind.HUMAN:
            raise HumanActorRequired("a verified human actor is required")
        local_ok = (
            human.authority_kind is AuthorityKind.LOCAL_EXPLICIT_CONFIRMATION
            and human.authority_version == LOCAL_AUTHORITY_VERSION
            and human.policy_version == LOCAL_REVIEW_POLICY_VERSION
            and human.authority_scope is AuthorityScope.LOCAL_REVIEW_ONLY
            and command.handle.gate_kind in _LOCAL_REVIEW_GATES
        )
        authenticated_ok = (
            human.authority_kind is AuthorityKind.AUTHENTICATED_MEMBERSHIP
            and human.authority_scope is AuthorityScope.AUTHENTICATED_GOVERNANCE
        )
        if not (local_ok or authenticated_ok):
            raise ActorUnauthorized("actor does not have authority for this approval gate")

    async def _verify_authority(
        self,
        command: HumanDecisionCommand,
        human: VerifiedHumanCall,
    ) -> None:
        if self._authority_verifier is None:
            raise AuthorizationUnavailable("trusted human authority verifier is unavailable")
        try:
            verified = await self._authority_verifier.verify_human_call(
                command=command,
                human=human,
            )
        except Exception as exc:
            raise AuthorizationUnavailable("trusted human authority verification failed") from exc
        if verified is not True:
            raise ActorUnauthorized("trusted human authority did not verify this call")

    async def _assert_request_journaled(self, request: SvApprovalRequestRecord) -> None:
        expected_payload = {
            "approval_request_id": str(request.id),
            "request_version": request.request_version,
            "request_digest": request.request_digest,
        }
        events = (
            await self._session.scalars(
                select(SvTaskEventRecord).where(
                    SvTaskEventRecord.task_id == request.task_id,
                    SvTaskEventRecord.task_revision == request.task_revision,
                    SvTaskEventRecord.run_id == request.run_id,
                    SvTaskEventRecord.run_revision == request.run_revision,
                    SvTaskEventRecord.event_type == TaskEventType.APPROVAL_REQUESTED.value,
                )
            )
        ).all()
        candidates = [
            event
            for event in events
            if isinstance(event.payload, dict)
            and event.payload.get("approval_request_id") == str(request.id)
            and event.payload.get("request_version") == request.request_version
        ]
        if len(candidates) != 1:
            raise JournalIntegrityError("approval_request_journal_invalid")
        event = candidates[0]
        if (
            set(event.payload) != set(expected_payload)
            or event.payload != expected_payload
            or not verify_canonical_digest(
                expected_payload,
                event.payload_digest,
                version=CanonicalJsonVersion(event.canonical_version),
            )
        ):
            raise JournalIntegrityError("approval_request_journal_invalid")

    async def _assert_separation_of_duties(
        self,
        request: SvApprovalRequestRecord,
        human: VerifiedHumanCall,
    ) -> None:
        """INV-08: reject self-review when decider matches producer or requester."""
        events = (
            await self._session.scalars(
                select(SvTaskEventRecord).where(
                    SvTaskEventRecord.task_id == request.task_id,
                    SvTaskEventRecord.event_type.in_(
                        (
                            TaskEventType.TASK_CREATED.value,
                            TaskEventType.ARTIFACT_RECORDED.value,
                            TaskEventType.APPROVAL_REQUESTED.value,
                        )
                    ),
                )
            )
        ).all()
        prohibited_refs: set[str] = set()
        for event in events:
            if (
                event.event_type == TaskEventType.ARTIFACT_RECORDED.value
                and event.run_id == request.run_id
            ):
                if event.initiated_by_kind == ActorKind.HUMAN.value:
                    prohibited_refs.add(event.initiated_by_ref)
                if event.executed_by_kind == ActorKind.HUMAN.value:
                    prohibited_refs.add(event.executed_by_ref)
            elif (
                event.event_type == TaskEventType.APPROVAL_REQUESTED.value
                and isinstance(event.payload, dict)
                and event.payload.get("approval_request_id") == str(request.id)
                and event.initiated_by_kind == ActorKind.HUMAN.value
            ) or (
                event.event_type == TaskEventType.TASK_CREATED.value
                and event.initiated_by_kind == ActorKind.HUMAN.value
            ):
                prohibited_refs.add(event.initiated_by_ref)
        if human.actor.ref in prohibited_refs:
            raise SeparationOfDutiesViolation(
                "approver cannot be the same identity as the producer or requester"
            )

    async def _lock_key(self, lock_key: str) -> None:
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"sv-human-approval:{self._tenant_id}:{lock_key}"},
        )

    async def _replay_receipt(
        self,
        scope: str,
        key: str,
        command_payload: dict[str, object],
        command: HumanDecisionCommand,
        human: VerifiedHumanCall,
    ) -> TaskTurn | None:
        receipt = await self._session.scalar(
            select(SvCommandReceiptRecord).where(
                SvCommandReceiptRecord.tenant_id == self._tenant_id,
                SvCommandReceiptRecord.idempotency_scope == scope,
                SvCommandReceiptRecord.idempotency_key == key,
            )
        )
        if receipt is None:
            return None
        receipt_version = CanonicalJsonVersion(receipt.canonical_version)
        if not verify_canonical_digest(
            command_payload, receipt.input_digest, version=receipt_version
        ):
            raise IdempotencyConflict("idempotency key was used for a different command")
        if receipt.command_type != _DECIDE_COMMAND_TYPE:
            raise JournalIntegrityError("approval_receipt_command_invalid")
        if not verify_canonical_digest(
            receipt.result_payload, receipt.result_digest, version=receipt_version
        ):
            raise JournalIntegrityError("approval_receipt_digest_invalid")
        turn = _turn_from_payload(receipt.result_payload, replayed=True)
        handle = command.handle
        if (
            receipt.task_id != handle.task_id
            or receipt.expected_task_revision != command.expected_task_revision
            or turn.task_id != handle.task_id
            or turn.task_revision != handle.task_revision
            or turn.run_id != handle.run_id
            or turn.run_revision != handle.run_revision
            or turn.approval_request_id != handle.approval_request_id
            or turn.approval_request_version != handle.request_version
            or turn.decision is not command.decision
        ):
            raise JournalIntegrityError("approval_receipt_binding_invalid")
        await self._assert_receipt_decision_event(turn, command, human)
        return turn

    async def _assert_receipt_decision_event(
        self,
        turn: TaskTurn,
        command: HumanDecisionCommand,
        human: VerifiedHumanCall,
    ) -> None:
        event = await self._session.scalar(
            select(SvDecisionEventRecord).where(
                SvDecisionEventRecord.event_sequence == turn.event_sequence
            )
        )
        expected_payload = {
            "approval_request_id": str(turn.approval_request_id),
            "decision": turn.decision.value,
        }
        handle = command.handle
        if (
            event is None
            or event.event_type != DecisionEventType.HUMAN_DECISION_RECORDED.value
            or event.approval_request_id != turn.approval_request_id
            or event.approval_request_version != turn.approval_request_version
            or event.request_digest != handle.request_digest
            or event.task_id != turn.task_id
            or event.task_revision != turn.task_revision
            or event.run_id != turn.run_id
            or event.run_revision != turn.run_revision
            or event.decision != turn.decision.value
            or event.rationale != command.rationale
            or event.payload != expected_payload
            or not verify_canonical_digest(
                expected_payload,
                event.payload_digest,
                version=CanonicalJsonVersion(event.canonical_version),
            )
            or event.decided_by_kind != ActorKind.HUMAN.value
            or event.decided_by_ref != human.actor.ref
        ):
            raise JournalIntegrityError("approval_receipt_decision_event_invalid")

    async def _next_event_sequence(self) -> int:
        sequence = await self._session.scalar(select(func.nextval("sv_runtime_event_sequence")))
        if type(sequence) is not int or sequence < 1:
            raise JournalIntegrityError("event_sequence_unavailable")
        return sequence


def approval_precondition_digest(artifact_digest: str) -> str:
    """Bind the only currently supported stale primitive to an authoritative value."""

    if not _is_digest(artifact_digest):
        raise ValueError("approval_artifact_digest_invalid")
    return canonical_digest(
        {
            "schema_version": _PRECONDITION_SCHEMA_VERSION,
            "conditions": [
                {
                    "field": "artifact_digest",
                    "value": artifact_digest,
                }
            ],
        }
    )


def _request_matches_handle(
    request: SvApprovalRequestRecord,
    handle: ApprovalHandle,
) -> bool:
    return (
        request.request_digest == handle.request_digest
        and request.task_id == handle.task_id
        and request.task_revision == handle.task_revision
        and request.run_id == handle.run_id
        and request.run_revision == handle.run_revision
        and request.gate_kind == handle.gate_kind.value
        and request.artifact_type == handle.artifact_type.value
        and request.artifact_id == handle.artifact_id
        and request.artifact_version == handle.artifact_version
        and request.artifact_digest == handle.artifact_digest
        and request.precondition_digest == handle.precondition_digest
    )


def _artifact_matches_request(
    artifact: SvArtifactRecord,
    request: SvApprovalRequestRecord,
) -> bool:
    return (
        str(artifact.artifact_id) == request.artifact_id
        and artifact.version == request.artifact_version
        and artifact.task_id == request.task_id
        and artifact.task_revision == request.task_revision
        and artifact.run_id == request.run_id
        and artifact.run_revision == request.run_revision
        and artifact.artifact_type == request.artifact_type
        and artifact.payload_digest == request.artifact_digest
    )


def _assert_canonical_artifact(
    artifact: SvArtifactRecord,
    *,
    task: SvTaskRecord,
    run: SvRunRecord,
) -> None:
    payload = artifact.payload
    if not isinstance(payload, dict) or not verify_canonical_digest(
        payload,
        artifact.payload_digest,
        version=CanonicalJsonVersion(artifact.canonical_version),
    ):
        raise JournalIntegrityError("approval_artifact_digest_invalid")
    try:
        validated = validate_artifact(payload, expected_type=artifact.artifact_type)
    except ArtifactValidationError as exc:
        raise JournalIntegrityError("approval_artifact_schema_invalid") from exc
    if validated != payload:
        raise JournalIntegrityError("approval_artifact_payload_not_canonical")
    created_at = validated.get("created_at")
    if not isinstance(created_at, str):
        raise JournalIntegrityError("approval_artifact_envelope_invalid")
    try:
        payload_created_at = datetime.fromisoformat(created_at)
    except ValueError as exc:
        raise JournalIntegrityError("approval_artifact_envelope_invalid") from exc
    if (
        validated.get("schema_version") != artifact.schema_version
        or validated.get("artifact_id") != str(artifact.artifact_id)
        or validated.get("artifact_type") != artifact.artifact_type
        or validated.get("task_ref") != str(task.id)
        or validated.get("run_ref") != str(run.id)
        or validated.get("version") != artifact.version
        or validated.get("status") != artifact.status
        or validated.get("evidence_level") != artifact.evidence_level
        or validated.get("proof_level") != artifact.proof_level
        or validated.get("input_refs") != artifact.input_refs
        or payload_created_at != artifact.created_at
    ):
        raise JournalIntegrityError("approval_artifact_envelope_drift")


def _stale_conditions(value: object) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise JournalIntegrityError("approval_stale_conditions_invalid")
    return tuple(dict(item) for item in value)


def _turn_from_payload(payload: Mapping[str, object], *, replayed: bool) -> TaskTurn:
    expected_keys = {
        "approval_request_id",
        "approval_request_version",
        "task_id",
        "task_revision",
        "run_id",
        "run_revision",
        "decision",
        "event_sequence",
    }
    if set(payload) != expected_keys:
        raise JournalIntegrityError("approval_receipt_payload_invalid")
    try:
        task_id = UUID(str(payload["task_id"]))
        run_id = UUID(str(payload["run_id"]))
        request_id = UUID(str(payload["approval_request_id"]))
        decision = ApprovalDecision(str(payload["decision"]))
    except (ValueError, TypeError) as exc:
        raise JournalIntegrityError("approval_receipt_payload_invalid") from exc
    task_revision = payload["task_revision"]
    run_revision = payload["run_revision"]
    request_version = payload["approval_request_version"]
    event_sequence = payload["event_sequence"]
    if (
        type(task_revision) is not int
        or task_revision < 1
        or type(run_revision) is not int
        or run_revision < 1
        or type(request_version) is not int
        or request_version < 1
        or type(event_sequence) is not int
        or event_sequence < 1
    ):
        raise JournalIntegrityError("approval_receipt_payload_invalid")
    return TaskTurn(
        task_id=task_id,
        task_revision=task_revision,
        run_id=run_id,
        run_revision=run_revision,
        approval_request_id=request_id,
        approval_request_version=request_version,
        decision=decision,
        event_sequence=event_sequence,
        replayed=replayed,
    )


def _is_digest(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _require_text(value: object, code: str, *, maximum: int = 255) -> None:
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > maximum:
        raise ValueError(code)
