from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from app.domain.video.assets import VideoProjectAsset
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


class VideoStepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"


class InvalidVideoProjectTransition(Exception):
    code = "INVALID_VIDEO_PROJECT_TRANSITION"


class VideoProjectRevisionConflict(Exception):
    code = "VIDEO_PROJECT_REVISION_CONFLICT"


class SceneBriefInvalid(Exception):
    code = "SCENE_INPUT_MISSING"

    def __init__(self, missing: tuple[str, ...]) -> None:
        super().__init__("Missing required scene inputs: " + ", ".join(missing))
        self.missing = missing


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

    @classmethod
    def create(
        cls,
        *,
        scene: SceneKey,
        title: str,
        brief: dict[str, Any],
        now: datetime | None = None,
    ) -> "VideoProject":
        definition = scene_definition(scene)
        missing = missing_brief_inputs(scene, brief)
        if missing:
            raise SceneBriefInvalid(missing)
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
        )

    @property
    def current_step(self) -> VideoProjectStep | None:
        if self.current_step_index >= len(self.steps):
            return None
        return self.steps[self.current_step_index]

    def start_current_step(self, *, now: datetime | None = None) -> "VideoProject":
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

    def complete_current_step(
        self,
        output: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> "VideoProject":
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
        now: datetime | None = None,
    ) -> "VideoProject":
        step = self._require_current_step()
        if step.status is not VideoStepStatus.RUNNING:
            raise InvalidVideoProjectTransition(f"step {step.key.value} is {step.status.value}")
        timestamp = now or datetime.now(UTC)
        failed = replace(
            step,
            status=VideoStepStatus.FAILED,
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
        if self.status is not VideoProjectStatus.FAILED:
            raise InvalidVideoProjectTransition(
                f"cannot retry a failed step from {self.status.value}"
            )
        step = self._require_current_step()
        if step.status is VideoStepStatus.COMPLETED and (step.output or {}).get(
            "gate_decision"
        ) == "rejected":
            raise InvalidVideoProjectTransition(
                "gate decision was rejected; use revise to rework the current step"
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
