from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from app.domain.video.assets import VideoProjectAsset
from app.domain.video.contracts import scene_requires_motion_video
from app.domain.video.scenes import (
    GateKey,
    SceneKey,
    StepKey,
    missing_brief_inputs,
    scene_definition,
)


class VideoProjectStatus(StrEnum):
    DRAFT = "draft"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class VideoStepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"


class FactBindingMode(StrEnum):
    BOUND = "bound"
    EXEMPT = "exempt"
    LEGACY_UNBOUND = "legacy_unbound"


class InvalidVideoProjectTransition(Exception):
    code = "INVALID_VIDEO_PROJECT_TRANSITION"


class VideoProjectRevisionConflict(Exception):
    code = "VIDEO_PROJECT_REVISION_CONFLICT"


class ProjectCancelledError(InvalidVideoProjectTransition):
    code = "PROJECT_CANCELLED"


class FactBindingRequired(Exception):
    code = "FACT_BINDING_REQUIRED"


class FactSnapshotNotReady(Exception):
    def __init__(self, message: str, *, product_id: UUID | None = None) -> None:
        super().__init__(message)
        self.code = "FACT_SNAPSHOT_NOT_READY"
        self.product_id = product_id
        self.confirm_path = f"/products/{product_id}" if product_id is not None else None


class FactSnapshotMismatch(Exception):
    code = "FACT_SNAPSHOT_MISMATCH"


class FactSelectionInvalid(Exception):
    code = "FACT_SELECTION_INVALID"


class FactStateDegraded(Exception):
    def __init__(
        self,
        message: str,
        *,
        product_id: UUID,
        fact_snapshot_id: UUID,
        degraded_facts: tuple[dict[str, Any], ...],
    ) -> None:
        super().__init__(message)
        self.code = "FACT_STATE_DEGRADED"
        self.product_id = product_id
        self.fact_snapshot_id = fact_snapshot_id
        self.degraded_facts = degraded_facts
        self.confirm_path = f"/products/{product_id}"


class SceneBriefInvalid(Exception):
    def __init__(
        self,
        missing: tuple[str, ...],
        *,
        code: str = "SCENE_INPUT_MISSING",
        detail: str | None = None,
    ) -> None:
        self.code = code
        self.missing = missing
        super().__init__(detail or ("Missing required scene inputs: " + ", ".join(missing)))


def _validate_scene_brief(scene: SceneKey, brief: dict[str, Any]) -> None:
    motion_required = scene_requires_motion_video(scene)
    missing = missing_brief_inputs(
        scene,
        brief,
        motion_video_required=motion_required,
    )
    if not missing:
        return
    if motion_required and missing == ("motion_video_url",):
        raise SceneBriefInvalid(
            missing,
            code="MOTION_INPUT_REQUIRED",
            detail="Current primary video model requires brief.motion_video_url.",
        )
    raise SceneBriefInvalid(missing)


@dataclass(frozen=True, slots=True)
class VideoProjectStep:
    key: StepKey
    label: str
    gate_after: GateKey | None
    status: VideoStepStatus = VideoStepStatus.PENDING
    output: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key.value,
            "label": self.label,
            "gate_after": self.gate_after.value if self.gate_after else None,
            "status": self.status.value,
            "output": self.output,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VideoProjectStep":
        return cls(
            key=StepKey(data["key"]),
            label=str(data["label"]),
            gate_after=GateKey(data["gate_after"]) if data.get("gate_after") else None,
            status=VideoStepStatus(data["status"]),
            output=data.get("output") if isinstance(data.get("output"), dict) else None,
            error_code=data.get("error_code"),
            error_message=data.get("error_message"),
            started_at=datetime.fromisoformat(data["started_at"])
            if data.get("started_at")
            else None,
            finished_at=datetime.fromisoformat(data["finished_at"])
            if data.get("finished_at")
            else None,
        )


@dataclass(frozen=True, slots=True)
class VideoProject:
    id: UUID
    scene: SceneKey
    title: str
    brief: dict[str, Any]
    status: VideoProjectStatus
    steps: tuple[VideoProjectStep, ...]
    current_step_index: int
    revision: int
    created_at: datetime
    updated_at: datetime
    assets: tuple[VideoProjectAsset, ...] = ()
    product_id: UUID | None = None
    fact_snapshot_id: UUID | None = None
    fact_binding_mode: FactBindingMode = FactBindingMode.LEGACY_UNBOUND
    selected_fact_ids: tuple[UUID, ...] = ()
    excluded_fact_ids: tuple[UUID, ...] = ()
    created_by_user_id: str | None = None
    source_storyboard_version_id: UUID | None = None
    source_script_version_id: UUID | None = None
    target_duration_seconds: int | None = None
    latest_stream_event_seq: int = 0
    cancel_requested_at: datetime | None = None
    cancelled_at: datetime | None = None
    assembly_stale: bool = False
    review_stale: bool = False
    archived_at: datetime | None = None
    context_pointers: dict[str, Any] | None = None
    sell_price_card_version: str | None = None
    batch_id: UUID | None = None
    parent_project_id: UUID | None = None
    derivation_kind: str | None = None
    derivation_mode: str | None = None
    crop_anchor: str | None = None
    variant_label: str | None = None
    variant_spec: dict[str, Any] | None = None

    @classmethod
    def create(
        cls,
        *,
        scene: SceneKey,
        title: str,
        brief: dict[str, Any],
        now: datetime | None = None,
        product_id: UUID | None = None,
        fact_snapshot_id: UUID | None = None,
        fact_binding_mode: FactBindingMode = FactBindingMode.LEGACY_UNBOUND,
        selected_fact_ids: tuple[UUID, ...] = (),
        excluded_fact_ids: tuple[UUID, ...] = (),
        created_by_user_id: str | None = None,
        source_storyboard_version_id: UUID | None = None,
        source_script_version_id: UUID | None = None,
        target_duration_seconds: int | None = None,
        context_pointers: dict[str, Any] | None = None,
        sell_price_card_version: str | None = None,
        batch_id: UUID | None = None,
        parent_project_id: UUID | None = None,
        derivation_kind: str | None = None,
        derivation_mode: str | None = None,
        crop_anchor: str | None = None,
        variant_label: str | None = None,
        variant_spec: dict[str, Any] | None = None,
    ) -> "VideoProject":
        definition = scene_definition(scene)
        _validate_scene_brief(scene, brief)
        if fact_binding_mode is FactBindingMode.BOUND:
            if product_id is None or fact_snapshot_id is None or not selected_fact_ids:
                raise FactBindingRequired(
                    "Bound video projects require product_id, fact_snapshot_id, "
                    "and at least one confirmed or locked fact."
                )
        elif product_id is not None or fact_snapshot_id is not None:
            raise FactSelectionInvalid(
                "Unbound video projects must not set product_id or fact_snapshot_id."
            )
        if (source_storyboard_version_id is None) != (source_script_version_id is None):
            raise FactBindingRequired(
                "source_storyboard_version_id and source_script_version_id "
                "must be provided together."
            )
        if source_storyboard_version_id is not None and fact_binding_mode is not FactBindingMode.BOUND:
            raise FactBindingRequired(
                "Projects bound to a storyboard version must also bind a confirmed fact snapshot."
            )
        timestamp = now or datetime.now(UTC)
        return cls(
            id=uuid4(),
            scene=scene,
            title=title.strip() or definition.label,
            brief=brief,
            status=VideoProjectStatus.DRAFT,
            steps=tuple(
                VideoProjectStep(
                    key=step.key,
                    label=step.label,
                    gate_after=step.gate_after,
                )
                for step in definition.steps
            ),
            current_step_index=0,
            revision=1,
            created_at=timestamp,
            updated_at=timestamp,
            product_id=product_id,
            fact_snapshot_id=fact_snapshot_id,
            fact_binding_mode=fact_binding_mode,
            selected_fact_ids=selected_fact_ids,
            excluded_fact_ids=excluded_fact_ids,
            created_by_user_id=created_by_user_id,
            source_storyboard_version_id=source_storyboard_version_id,
            source_script_version_id=source_script_version_id,
            target_duration_seconds=target_duration_seconds,
            context_pointers=dict(context_pointers) if context_pointers else {},
            sell_price_card_version=sell_price_card_version,
            batch_id=batch_id,
            parent_project_id=parent_project_id,
            derivation_kind=derivation_kind,
            derivation_mode=derivation_mode,
            crop_anchor=crop_anchor,
            variant_label=variant_label,
            variant_spec=dict(variant_spec) if variant_spec else {},
        )

    @property
    def current_step(self) -> VideoProjectStep | None:
        if self.current_step_index >= len(self.steps):
            return None
        return self.steps[self.current_step_index]

    @property
    def is_gate_rejected(self) -> bool:
        step = self.current_step
        return (
            self.status is VideoProjectStatus.FAILED
            and step is not None
            and step.status is VideoStepStatus.COMPLETED
            and (step.output or {}).get("gate_decision") == "rejected"
        )

    def _require_not_cancelled(self) -> None:
        if self.cancelled_at is not None:
            raise ProjectCancelledError(
                "This video project was cancelled and cannot be resumed, retried, or modified."
            )

    def mark_cancelled(self, *, now: datetime | None = None) -> "VideoProject":
        if self.status is VideoProjectStatus.COMPLETED:
            raise InvalidVideoProjectTransition("cannot cancel a completed project")
        timestamp = now or datetime.now(UTC)
        if self.cancelled_at is not None:
            return self
        steps = list(self.steps)
        if self.current_step_index < len(steps):
            step = steps[self.current_step_index]
            if step.status in {VideoStepStatus.PENDING, VideoStepStatus.RUNNING}:
                steps[self.current_step_index] = replace(
                    step,
                    status=VideoStepStatus.FAILED,
                    error_code="PROJECT_CANCELLED",
                    error_message="Project cancelled by user.",
                    finished_at=timestamp,
                )
        return replace(
            self,
            steps=tuple(steps),
            status=VideoProjectStatus.CANCELLED,
            cancel_requested_at=self.cancel_requested_at or timestamp,
            cancelled_at=timestamp,
            revision=self.revision + 1,
            updated_at=timestamp,
        )

    def start_current_step(self, *, now: datetime | None = None) -> "VideoProject":
        self._require_not_cancelled()
        if self.status not in {
            VideoProjectStatus.DRAFT,
            VideoProjectStatus.RUNNING,
        }:
            raise InvalidVideoProjectTransition(f"cannot start a step from {self.status.value}")
        step = self._require_current_step()
        if step.status is not VideoStepStatus.PENDING:
            raise InvalidVideoProjectTransition(f"step {step.key.value} is {step.status.value}")
        timestamp = now or datetime.now(UTC)
        running = replace(
            step,
            status=VideoStepStatus.RUNNING,
            started_at=timestamp,
        )
        return self._replace_step(
            running,
            status=VideoProjectStatus.RUNNING,
            timestamp=timestamp,
        )

    def start_multishot_assembly(
        self,
        *,
        brief_updates: dict[str, Any],
        now: datetime | None = None,
    ) -> "VideoProject":
        """Transition a project directly into RUNNING ASSEMBLE_FINAL with a bumped revision.

        Serializes concurrent multi-shot assembly requests under ``video_projects`` row lock,
        prevents ``uq_vpoe_project_rev_seq`` collisions with prior shot dispatches, and allows
        retrying after a failed assembly or re-assembling after shot regeneration.
        """
        self._require_not_cancelled()
        if self.is_gate_rejected:
            raise InvalidVideoProjectTransition(
                "gate decision was rejected and the project is archived; "
                "duplicate the project to start a new run"
            )
        if (
            self.status is VideoProjectStatus.RUNNING
            and self.current_step is not None
            and self.current_step.status is VideoStepStatus.RUNNING
        ):
            raise InvalidVideoProjectTransition(
                "Video assembly or another step is already running for this project."
            )
        assemble_idx = next(
            (i for i, s in enumerate(self.steps) if s.key is StepKey.ASSEMBLE_FINAL),
            None,
        )
        if assemble_idx is None:
            raise InvalidVideoProjectTransition(
                f"Scene {self.scene.value} has no assemble_final step."
            )
        timestamp = now or datetime.now(UTC)
        new_steps: list[VideoProjectStep] = []
        for idx, item in enumerate(self.steps):
            if idx < assemble_idx:
                if item.status is VideoStepStatus.PENDING:
                    new_steps.append(
                        replace(
                            item,
                            status=VideoStepStatus.SKIPPED,
                            output={"skipped": True, "reason": "multishot_studio_assembly"},
                            finished_at=timestamp,
                        )
                    )
                else:
                    new_steps.append(item)
            elif idx == assemble_idx:
                new_steps.append(
                    VideoProjectStep(
                        key=item.key,
                        label=item.label,
                        gate_after=item.gate_after,
                        status=VideoStepStatus.RUNNING,
                        started_at=timestamp,
                    )
                )
            else:
                new_steps.append(
                    VideoProjectStep(
                        key=item.key,
                        label=item.label,
                        gate_after=item.gate_after,
                    )
                )
        merged_brief = {**deepcopy(self.brief), **deepcopy(brief_updates)}
        return replace(
            self,
            brief=merged_brief,
            steps=tuple(new_steps),
            current_step_index=assemble_idx,
            status=VideoProjectStatus.RUNNING,
            revision=self.revision + 1,
            updated_at=timestamp,
        )

    def complete_current_step(
        self,
        output: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> "VideoProject":
        if self.status is not VideoProjectStatus.RUNNING:
            raise InvalidVideoProjectTransition(f"cannot complete a step from {self.status.value}")
        step = self._require_current_step()
        if step.status is not VideoStepStatus.RUNNING:
            raise InvalidVideoProjectTransition(f"step {step.key.value} is {step.status.value}")
        timestamp = now or datetime.now(UTC)
        completed = replace(
            step,
            status=VideoStepStatus.COMPLETED,
            output=output,
            finished_at=timestamp,
        )
        if step.gate_after is not None:
            return self._replace_step(
                completed,
                status=VideoProjectStatus.AWAITING_APPROVAL,
                timestamp=timestamp,
            )
        return self._advance(completed, timestamp)

    def skip_current_step(
        self,
        reason: str,
        *,
        now: datetime | None = None,
    ) -> "VideoProject":
        self._require_not_cancelled()
        if self.status not in {
            VideoProjectStatus.DRAFT,
            VideoProjectStatus.RUNNING,
        }:
            raise InvalidVideoProjectTransition(f"cannot skip a step from {self.status.value}")
        step = self._require_current_step()
        if step.status not in {
            VideoStepStatus.PENDING,
            VideoStepStatus.RUNNING,
        }:
            raise InvalidVideoProjectTransition(f"step {step.key.value} is {step.status.value}")
        timestamp = now or datetime.now(UTC)
        skipped = replace(
            step,
            status=VideoStepStatus.SKIPPED,
            output={"skipped": True, "reason": reason[:2000]},
            finished_at=timestamp,
        )
        return self._advance(skipped, timestamp)

    def fail_current_step(
        self,
        *,
        error_code: str,
        error_message: str,
        output: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> "VideoProject":
        if self.status is not VideoProjectStatus.RUNNING:
            raise InvalidVideoProjectTransition(f"cannot fail a step from {self.status.value}")
        step = self._require_current_step()
        if step.status is not VideoStepStatus.RUNNING:
            raise InvalidVideoProjectTransition(f"step {step.key.value} is {step.status.value}")
        timestamp = now or datetime.now(UTC)
        failed = replace(
            step,
            status=VideoStepStatus.FAILED,
            output=output if output is not None else step.output,
            error_code=error_code,
            error_message=error_message[:2000],
            finished_at=timestamp,
        )
        return self._replace_step(
            failed,
            status=VideoProjectStatus.FAILED,
            timestamp=timestamp,
        )

    def retry_failed_step(self, *, now: datetime | None = None) -> "VideoProject":
        self._require_not_cancelled()
        if self.status is not VideoProjectStatus.FAILED:
            raise InvalidVideoProjectTransition(
                f"cannot retry a failed step from {self.status.value}"
            )
        step = self._require_current_step()
        if self.is_gate_rejected:
            raise InvalidVideoProjectTransition(
                "gate decision was rejected and the project is archived; "
                "duplicate the project to start a new run"
            )
        if step.status is not VideoStepStatus.FAILED:
            raise InvalidVideoProjectTransition(f"step {step.key.value} is {step.status.value}")
        timestamp = now or datetime.now(UTC)
        fresh = VideoProjectStep(
            key=step.key,
            label=step.label,
            gate_after=step.gate_after,
        )
        return self._replace_step(
            fresh,
            status=VideoProjectStatus.RUNNING,
            timestamp=timestamp,
        )

    def approve_current_gate(
        self,
        *,
        decision: str,
        rationale: str | None = None,
        now: datetime | None = None,
    ) -> "VideoProject":
        """Apply a gate decision.

        - ``approved``: keeps current and upstream outputs and advances.
        - ``revise``: preserves upstream steps (index < current_step_index),
          resets current and all downstream steps to PENDING so they must rerun,
          and never clears append-only event/budget history.
        - ``rejected``: marks the project terminally archived (FAILED with
          ``gate_decision == "rejected"``). Use ``duplicate()`` to restart.
        """
        self._require_not_cancelled()
        if self.status is not VideoProjectStatus.AWAITING_APPROVAL:
            raise InvalidVideoProjectTransition(
                f"project is {self.status.value}, not awaiting approval"
            )
        step = self._require_current_step()
        timestamp = now or datetime.now(UTC)
        if decision == "rejected":
            return self._replace_step(
                replace(
                    step,
                    output={
                        **(step.output or {}),
                        "gate_decision": "rejected",
                        "gate_rationale": rationale,
                    },
                    finished_at=timestamp,
                ),
                status=VideoProjectStatus.FAILED,
                timestamp=timestamp,
            )
        if decision == "revise":
            if rationale is None or not rationale.strip():
                raise InvalidVideoProjectTransition("revise requires a rationale")
            reset_steps = [
                *self.steps[: self.current_step_index],
                *(
                    VideoProjectStep(
                        key=item.key,
                        label=item.label,
                        gate_after=item.gate_after,
                    )
                    for item in self.steps[self.current_step_index :]
                ),
            ]
            return replace(
                self,
                steps=tuple(reset_steps),
                status=VideoProjectStatus.RUNNING,
                revision=self.revision + 1,
                updated_at=timestamp,
            )
        if decision != "approved":
            raise InvalidVideoProjectTransition(
                "decision must be approved, rejected or revise"
            )
        approved = replace(
            step,
            output={
                **(step.output or {}),
                "gate_decision": "approved",
                "gate_rationale": rationale,
            },
        )
        return self._advance(approved, timestamp)

    def update_brief(
        self,
        brief_updates: dict[str, Any],
        *,
        title: str | None = None,
        now: datetime | None = None,
    ) -> "VideoProject":
        self._require_not_cancelled()
        if self.status not in {
            VideoProjectStatus.DRAFT,
            VideoProjectStatus.RUNNING,
        }:
            raise InvalidVideoProjectTransition(
                f"cannot update brief from {self.status.value}"
            )
        step = self._require_current_step()
        if step.status is not VideoStepStatus.PENDING:
            raise InvalidVideoProjectTransition(
                f"cannot update brief while step {step.key.value} is {step.status.value}"
            )
        merged_brief = {**deepcopy(self.brief), **deepcopy(brief_updates)}
        _validate_scene_brief(self.scene, merged_brief)
        definition = scene_definition(self.scene)
        next_title = self.title if title is None else (title.strip() or definition.label)
        return replace(
            self,
            title=next_title,
            brief=merged_brief,
            revision=self.revision + 1,
            updated_at=now or datetime.now(UTC),
        )

    def duplicate(
        self,
        *,
        title: str | None = None,
        now: datetime | None = None,
        product_id: UUID | None = None,
        fact_snapshot_id: UUID | None = None,
        fact_binding_mode: FactBindingMode | None = None,
        selected_fact_ids: tuple[UUID, ...] | None = None,
        excluded_fact_ids: tuple[UUID, ...] | None = None,
        created_by_user_id: str | None = None,
    ) -> "VideoProject":
        next_title = (
            title.strip()
            if title is not None and title.strip()
            else f"{self.title[:490]}（副本）"
        )
        target_mode = self.fact_binding_mode if fact_binding_mode is None else fact_binding_mode
        target_product_id = self.product_id if fact_binding_mode is None else product_id
        target_snapshot_id = (
            self.fact_snapshot_id if fact_binding_mode is None else fact_snapshot_id
        )
        target_selected = (
            self.selected_fact_ids if selected_fact_ids is None else selected_fact_ids
        )
        target_excluded = (
            self.excluded_fact_ids if excluded_fact_ids is None else excluded_fact_ids
        )
        return VideoProject.create(
            scene=self.scene,
            title=next_title,
            brief=deepcopy(self.brief),
            now=now,
            product_id=target_product_id,
            fact_snapshot_id=target_snapshot_id,
            fact_binding_mode=target_mode,
            selected_fact_ids=target_selected,
            excluded_fact_ids=target_excluded,
            created_by_user_id=(
                self.created_by_user_id if created_by_user_id is None else created_by_user_id
            ),
        )

    def _advance(self, step: VideoProjectStep, timestamp: datetime) -> "VideoProject":
        next_index = self.current_step_index + 1
        updated = self._replace_step(step, timestamp=timestamp)
        if next_index >= len(updated.steps):
            return replace(
                updated,
                status=VideoProjectStatus.COMPLETED,
                current_step_index=next_index,
            )
        return replace(
            updated,
            status=VideoProjectStatus.RUNNING,
            current_step_index=next_index,
        )

    def _replace_step(
        self,
        step: VideoProjectStep,
        *,
        status: VideoProjectStatus | None = None,
        timestamp: datetime | None = None,
    ) -> "VideoProject":
        steps = list(self.steps)
        steps[self.current_step_index] = step
        return replace(
            self,
            steps=tuple(steps),
            status=status or self.status,
            revision=self.revision + 1,
            updated_at=timestamp or datetime.now(UTC),
        )

    def _require_current_step(self) -> VideoProjectStep:
        step = self.current_step
        if step is None:
            raise InvalidVideoProjectTransition("project has no current step")
        return step
