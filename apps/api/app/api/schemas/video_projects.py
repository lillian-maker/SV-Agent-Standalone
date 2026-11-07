from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey


class VideoProjectInput(BaseModel):
    scene_key: SceneKey
    title: str = Field(min_length=1, max_length=500)
    brief: dict[str, Any] = Field(default_factory=dict)


class VideoProjectStepOutput(BaseModel):
    key: str
    label: str
    gate_after: str | None
    status: str
    output: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None


class VideoProjectOutput(BaseModel):
    id: UUID
    scene_key: str
    title: str
    brief: dict[str, Any]
    status: str
    current_step_index: int
    steps: list[VideoProjectStepOutput]
    revision: int
    created_at: datetime
    updated_at: datetime


class VideoProjectReceiptOutput(BaseModel):
    sequence: int
    event_type: str
    payload: dict[str, Any]
    created_at: datetime


class VideoProjectSkipInput(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class VideoProjectDecisionInput(BaseModel):
    decision: Literal["approved", "rejected"]
    rationale: str | None = Field(default=None, max_length=2000)


def video_project_output(project: VideoProject) -> VideoProjectOutput:
    return VideoProjectOutput(
        id=project.id,
        scene_key=project.scene.value,
        title=project.title,
        brief=project.brief,
        status=project.status.value,
        current_step_index=project.current_step_index,
        steps=[
            VideoProjectStepOutput(
                key=step.key.value,
                label=step.label,
                gate_after=step.gate_after.value if step.gate_after else None,
                status=step.status.value,
                output=step.output,
                error_code=step.error_code,
                error_message=step.error_message,
                started_at=step.started_at,
                finished_at=step.finished_at,
            )
            for step in project.steps
        ],
        revision=project.revision,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )
