from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.video_project_models import VideoProjectReconciliationRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_project_submit_repository import (
    ACTIVE_ATTEMPT_STATUSES,
    VideoProjectSubmitRepository,
)
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.points_ledger import PointsLedgerService
from app.application.video_project_journal import (
    find_legacy_unreconciled_items,
    find_unreconciled_items,
)
from app.application.video_projects import VideoProjectNotFound
from app.domain.common.canonical import canonical_digest
from app.domain.video.contracts import validate_task_id, video_route
from app.domain.video.projects import VideoProjectStatus, VideoStepStatus
from app.domain.video.shots import ShotStatus
from app.ports.video_project_journal import UnreconciledSubmit

ReconciliationResolution = Literal["attach_task_id", "confirm_not_charged", "confirm_charged"]


class ReconciliationNotFound(Exception):
    code = "RECONCILIATION_TARGET_NOT_FOUND"


class ReconciliationInvalid(Exception):
    code = "RECONCILIATION_INVALID"


class ReconciliationAlreadyResolved(Exception):
    code = "RECONCILIATION_ALREADY_RESOLVED"


class ReconciliationIdempotencyConflict(Exception):
    code = "IDEMPOTENCY_CONFLICT"


@dataclass(frozen=True, slots=True)
class ReconciliationCommand:
    resolution: ReconciliationResolution
    operator: str
    evidence: str
    attempt_id: UUID | None = None
    legacy_attempt_sequence: int | None = None
    external_task_id: str | None = None
    provider: str | None = None
    model: str | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class ReconciliationState:
    project_id: UUID
    pending: tuple[UnreconciledSubmit, ...]
    records: tuple[VideoProjectReconciliationRecord, ...]


class VideoProjectReconciliationService:
    """Manual reconciliation for outcome-unknown paid submissions (commit-free)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._projects = VideoProjectRepository(session)
        self._submits = VideoProjectSubmitRepository(session)

    async def list_state(self, project_id: UUID) -> ReconciliationState:
        project = await self._projects.get(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        pending = await find_unreconciled_items(self._session, project_id)
        records = await self._submits.list_reconciliations(project_id)
        return ReconciliationState(
            project_id=project_id,
            pending=tuple(pending),
            records=tuple(records),
        )

    async def reconcile(
        self,
        project_id: UUID,
        command: ReconciliationCommand,
    ) -> tuple[VideoProjectReconciliationRecord, bool]:
        project = await self._projects.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))

        operator = command.operator.strip()
        evidence = command.evidence.strip()
        if not operator or len(operator) > 128:
            raise ReconciliationInvalid("operator must be 1..128 characters.")
        if not evidence or len(evidence) > 4000:
            raise ReconciliationInvalid("evidence must be 1..4000 characters.")
        if (command.attempt_id is None) == (command.legacy_attempt_sequence is None):
            raise ReconciliationInvalid(
                "Exactly one of attempt_id or legacy_attempt_sequence must be provided."
            )

        external_task_id: str | None = None
        if command.resolution == "attach_task_id":
            raw_task_id = (command.external_task_id or "").strip()
            try:
                external_task_id = validate_task_id(raw_task_id)
            except ValueError as exc:
                raise ReconciliationInvalid(str(exc)) from exc
        elif command.external_task_id and command.external_task_id.strip():
            raise ReconciliationInvalid(
                "external_task_id must be omitted when resolution is "
                f"{command.resolution}."
            )

        idempotency_key = command.idempotency_key.strip() if command.idempotency_key else None
        if idempotency_key is not None and not (1 <= len(idempotency_key) <= 128):
            raise ReconciliationInvalid("idempotency_key must be 1..128 characters.")

        request_digest = canonical_digest(
            {
                "project_id": str(project_id),
                "attempt_id": str(command.attempt_id) if command.attempt_id else None,
                "legacy_attempt_sequence": command.legacy_attempt_sequence,
                "resolution": command.resolution,
                "external_task_id": external_task_id,
                "operator": operator,
                "evidence": evidence,
            }
        )
        if idempotency_key is not None:
            existing = await self._submits.get_reconciliation_by_idempotency(
                project_id,
                idempotency_key,
            )
            if existing is not None:
                if existing.request_digest != request_digest:
                    raise ReconciliationIdempotencyConflict(
                        "This idempotency key was already used for a different reconciliation."
                    )
                return existing, True

        input_digest: str | None = None
        provider: str | None = None
        model: str | None = None
        shot_id: UUID | None = None
        shot_version_id: UUID | None = None
        if command.attempt_id is not None:
            attempt = await self._submits.get_attempt(command.attempt_id, for_update=True)
            if attempt is None or attempt.project_id != project_id:
                raise ReconciliationNotFound(
                    f"Submit attempt {command.attempt_id} was not found for this project."
                )
            if attempt.status not in ACTIVE_ATTEMPT_STATUSES:
                raise ReconciliationAlreadyResolved(
                    f"Submit attempt {attempt.id} is already in status {attempt.status}."
                )
            step_key = attempt.step_key
            operation = attempt.operation
            input_digest = attempt.input_digest
            provider = attempt.provider
            model = attempt.model
            shot_id = attempt.shot_id
            shot_version_id = attempt.shot_version_id
        else:
            assert command.legacy_attempt_sequence is not None
            legacy_items = await find_legacy_unreconciled_items(self._session, project_id)
            match = next(
                (
                    item
                    for item in legacy_items
                    if item.legacy_attempt_sequence == command.legacy_attempt_sequence
                ),
                None,
            )
            if match is None:
                existing_records = await self._submits.list_reconciliations(project_id)
                if any(
                    rec.legacy_attempt_sequence == command.legacy_attempt_sequence
                    for rec in existing_records
                ):
                    raise ReconciliationAlreadyResolved(
                        f"Legacy attempt {command.legacy_attempt_sequence} is already reconciled."
                    )
                raise ReconciliationNotFound(
                    f"Legacy unreconciled attempt {command.legacy_attempt_sequence} was not found."
                )
            step_key = match.step_key
            operation = match.operation
            input_digest = match.input_digest
            provider = match.provider
            model = match.model

        if command.resolution == "attach_task_id" and operation not in {"video", "image"}:
            raise ReconciliationInvalid(
                "attach_task_id is only supported for video and image operations."
            )

        reconciliation_id = uuid4()
        try:
            record = await self._submits.add_reconciliation(
                reconciliation_id=reconciliation_id,
                project_id=project_id,
                step_key=step_key,
                operation=operation,
                attempt_id=command.attempt_id,
                legacy_attempt_sequence=command.legacy_attempt_sequence,
                resolution=command.resolution,
                external_task_id=external_task_id,
                operator=operator,
                evidence=evidence,
                idempotency_key=idempotency_key,
                request_digest=request_digest,
            )
        except IntegrityError as exc:
            raise ReconciliationAlreadyResolved(
                "This submit attempt has already been reconciled."
            ) from exc

        if command.attempt_id is not None:
            new_status = {
                "attach_task_id": "reconciled_attached",
                "confirm_not_charged": "reconciled_not_charged",
                "confirm_charged": "reconciled_charged",
            }[command.resolution]
            await self._submits.update_attempt(
                command.attempt_id,
                status=new_status,
                external_task_id=external_task_id,
            )
            ledger = PointsLedgerService(self._session)
            if command.resolution == "confirm_not_charged":
                await ledger.release(
                    reservation_id=command.attempt_id,
                    outcome="reconciled_not_charged",
                    reconciliation_id=record.id,
                    reason_code="MANUAL_CONFIRM_NOT_CHARGED",
                )
            elif command.resolution == "confirm_charged":
                settled_pair = await ledger.settle(
                    reservation_id=command.attempt_id,
                    outcome="reconciled_charged",
                    reconciliation_id=record.id,
                    reason_code="MANUAL_CONFIRM_CHARGED",
                )
                # B4 / Q2: waive seller charge on failed shot confirmed charged by provider.
                if (
                    settled_pair is not None
                    and settled_pair[0].pricing_kind == "sell"
                    and shot_version_id is not None
                ):
                    await ledger.waive_single_reservation(
                        command.attempt_id,
                        reason_code="WAIVER_RECONCILED_FAILED",
                        metadata={"reconciliation_id": str(record.id)},
                    )
            if shot_version_id is not None and shot_id is not None:
                from datetime import UTC, datetime

                from app.adapters.db.points_ledger_repository import PointsLedgerRepository
                from app.adapters.db.video_project_outbox_repository import (
                    VideoProjectOutboxRepository,
                )
                from app.application.outbox import VIDEO_PROJECT_TASK_NAME
                from app.domain.video.stream_events import (
                    EVENT_PROJECT_CANCELLED,
                    build_project_cancelled_payload,
                )

                now_rec = datetime.now(UTC)
                shots_repo = VideoShotRepository(self._session)
                ledger_repo = PointsLedgerRepository(self._session)
                _active_cr, settled_cr, released_cr = (
                    await ledger_repo.get_shot_version_credit_totals(
                        project_id, shot_version_id
                    )
                )
                next_shot_status = (
                    ShotStatus.GENERATING.value
                    if command.resolution == "attach_task_id"
                    else (
                        ShotStatus.CANCELLED.value
                        if project.cancel_requested_at is not None or project.cancelled_at is not None
                        else ShotStatus.FAILED.value
                    )
                )
                ver_updates: dict[str, object] = {
                    "status": next_shot_status,
                    "credits_settled": settled_cr,
                    "credits_released": released_cr,
                }
                if next_shot_status in (ShotStatus.CANCELLED.value, ShotStatus.FAILED.value):
                    ver_updates["finished_at"] = now_rec
                # Fixed lock order: video_projects (held) -> video_project_shots -> video_project_shot_versions.
                shot = await shots_repo.get_shot(
                    project_id, shot_id, for_update=True, include_archived=True
                )
                await shots_repo.update_shot_version(
                    shot_version_id, values=ver_updates, updated_at=now_rec
                )
                if shot is not None and shot.current_version_id == shot_version_id:
                    await shots_repo.update_shot(
                        project_id, shot_id, values={"status": next_shot_status}, updated_at=now_rec
                    )
                if command.resolution == "attach_task_id":
                    await VideoProjectOutboxRepository(self._session).enqueue_shot(
                        project_id,
                        shot_id=shot_id,
                        shot_version_id=shot_version_id,
                        step_key=step_key,
                        project_revision=project.revision,
                        task_name=VIDEO_PROJECT_TASK_NAME,
                        extra_payload={
                            "reconciled": True,
                            "reconciliation_id": str(record.id),
                        },
                    )
                elif (
                    project.cancel_requested_at is not None
                    and project.cancelled_at is None
                ):
                    all_shots = await shots_repo.list_shots(project_id)
                    remaining_active = 0
                    completed_cnt = 0
                    cancelled_cnt = 0
                    reconciling_cnt = 0
                    for s_item in all_shots:
                        act = await shots_repo.get_active_version_for_shot(s_item.id)
                        if act is not None:
                            remaining_active += 1
                            if act.status is ShotStatus.RECONCILING:
                                reconciling_cnt += 1
                        elif s_item.status is ShotStatus.SUCCEEDED:
                            completed_cnt += 1
                        elif s_item.status is ShotStatus.CANCELLED:
                            cancelled_cnt += 1
                        elif s_item.status is ShotStatus.RECONCILING:
                            reconciling_cnt += 1
                    if remaining_active == 0 and reconciling_cnt == 0:
                        proj_summary = await ledger_repo.get_project_summary(project_id)
                        finalized = project.mark_cancelled(now=now_rec)
                        await self._projects.save(finalized)
                        await shots_repo.append_stream_event(
                            project_id,
                            EVENT_PROJECT_CANCELLED,
                            build_project_cancelled_payload(
                                completed_shot_count=completed_cnt,
                                cancelled_shot_count=cancelled_cnt,
                                reconciling_shot_count=reconciling_cnt,
                                credits_released_total=(
                                    proj_summary.credits_released
                                    if proj_summary.entry_count > 0
                                    else None
                                ),
                            ),
                            occurred_at=now_rec,
                        )
                elif next_shot_status == ShotStatus.FAILED.value:
                    from app.application.video_shots import VideoShotService

                    await VideoShotService(self._session).advance_queued_shots(project_id)

        await self._projects.append_event(
            project_id,
            "video.project.submit_reconciled",
            {
                "reconciliation_id": str(record.id),
                "step": step_key,
                "operation": operation,
                "attempt_id": str(command.attempt_id) if command.attempt_id else None,
                "legacy_attempt_sequence": command.legacy_attempt_sequence,
                "resolution": command.resolution,
                "operator": operator,
                "has_external_task_id": external_task_id is not None,
            },
        )

        if command.resolution == "attach_task_id":
            assert external_task_id is not None
            resolved_provider = (
                command.provider or provider or ("tokenhub" if operation == "video" else "tencent_vod_aigc")
            )
            resolved_model = (
                command.model
                or model
                or (
                    video_route(project.scene).primary
                    if operation == "video"
                    else "OG:image2_high"
                )
            )
            if operation == "video":
                payload = {
                    "step": step_key,
                    "provider": resolved_provider,
                    "model": resolved_model,
                    "task_id": external_task_id,
                    "reconciled": True,
                    "reconciliation_id": str(record.id),
                }
                if shot_version_id is not None:
                    payload["shot_id"] = str(shot_id)
                    payload["shot_version_id"] = str(shot_version_id)
                await self._projects.append_event(
                    project_id,
                    "video.project.video_submitted",
                    payload,
                )
            elif operation == "image":
                payload = {
                    "step": step_key,
                    "input_digest": input_digest or "",
                    "provider": resolved_provider,
                    "model": resolved_model,
                    "task_id": external_task_id,
                    "units": {},
                    "reconciled": True,
                    "reconciliation_id": str(record.id),
                }
                if shot_version_id is not None:
                    payload["shot_id"] = str(shot_id)
                    payload["shot_version_id"] = str(shot_version_id)
                await self._projects.append_event(
                    project_id,
                    "video.project.image_submitted",
                    payload,
                )

        current_step = project.current_step
        if (
            shot_version_id is None
            and project.cancelled_at is None
            and project.cancel_requested_at is None
            and project.status is VideoProjectStatus.FAILED
            and not project.is_gate_rejected
            and current_step is not None
            and current_step.key.value == step_key
            and current_step.status is VideoStepStatus.FAILED
        ):
            recovered = project.retry_failed_step()
            await self._projects.save(recovered)
            await self._projects.append_event(
                project_id,
                "video.project.step_retry_requested",
                {
                    "step": step_key,
                    "reconciled": True,
                    "reconciliation_id": str(record.id),
                },
            )

        return record, False
