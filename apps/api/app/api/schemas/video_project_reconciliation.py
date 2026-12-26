from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.adapters.db.video_project_models import VideoProjectReconciliationRecord
from app.ports.video_project_journal import UnreconciledSubmit


class PendingReconciliationOutput(BaseModel):
    operation: Literal["video", "image", "tts", "text"]
    step_key: str
    attempt_id: UUID | None
    legacy_attempt_sequence: int | None
    provider: str | None
    model: str | None
    status: str
    error_code: str | None
    error_detail: str | None


class ReconciliationRecordOutput(BaseModel):
    id: UUID
    project_id: UUID
    step_key: str
    operation: Literal["video", "image", "tts", "text"]
    attempt_id: UUID | None
    legacy_attempt_sequence: int | None
    resolution: Literal["attach_task_id", "confirm_not_charged", "confirm_charged"]
    has_external_task_id: bool
    operator: str
    evidence: str
    created_at: datetime


class ReconciliationStateOutput(BaseModel):
    project_id: UUID
    pending: list[PendingReconciliationOutput]
    records: list[ReconciliationRecordOutput]


class ReconciliationInput(BaseModel):
    attempt_id: UUID | None = None
    legacy_attempt_sequence: int | None = None
    resolution: Literal["attach_task_id", "confirm_not_charged", "confirm_charged"]
    external_task_id: str | None = Field(default=None, max_length=128)
    operator: str = Field(min_length=1, max_length=128)
    evidence: str = Field(min_length=1, max_length=4000)
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    idempotency_key: str | None = Field(default=None, max_length=128)


def pending_reconciliation_output(item: UnreconciledSubmit) -> PendingReconciliationOutput:
    return PendingReconciliationOutput(
        operation=item.operation,
        step_key=item.step_key,
        attempt_id=item.attempt_id,
        legacy_attempt_sequence=item.legacy_attempt_sequence,
        provider=item.provider,
        model=item.model,
        status=item.status,
        error_code=item.error_code,
        error_detail=item.error_detail,
    )


def reconciliation_record_output(
    record: VideoProjectReconciliationRecord,
) -> ReconciliationRecordOutput:
    return ReconciliationRecordOutput(
        id=record.id,
        project_id=record.project_id,
        step_key=record.step_key,
        operation=record.operation,  # type: ignore[arg-type]
        attempt_id=record.attempt_id,
        legacy_attempt_sequence=record.legacy_attempt_sequence,
        resolution=record.resolution,  # type: ignore[arg-type]
        has_external_task_id=bool(record.external_task_id),
        operator=record.operator,
        evidence=record.evidence,
        created_at=record.created_at,
    )
