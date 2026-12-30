from dataclasses import dataclass
from typing import Any, Literal, Protocol
from uuid import UUID

from app.domain.video.budget import BudgetLimits, ProjectUsage
from app.ports.image_provider import ImageSubmission
from app.ports.video_provider import VideoSubmission

PROVIDER_RECEIPT_EVENT_TYPES = (
    "video.project.video_submit_attempted",
    "video.project.video_submitted",
    "video.project.image_submit_attempted",
    "video.project.image_submitted",
    "video.project.tts_submit_attempted",
    "video.project.tts_completed",
    "video.project.text_submit_attempted",
    "video.project.avatar_video_submit_attempted",
    "video.project.lip_sync_submit_attempted",
    "video.project.dubbing_tts_submit_attempted",
    "video.project.translation_submit_attempted",
    "video.project.provider_completed",
    "video.project.submit_rejected",
    "video.project.submit_reconciled",
    "video.project.storage_degraded",
)

SubmitOperation = Literal[
    "video",
    "image",
    "tts",
    "text",
    "avatar_video",
    "lip_sync",
    "dubbing_tts",
    "translation",
]


class JournalSubmitBlocked(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class UnreconciledSubmit:
    operation: SubmitOperation
    step_key: str
    attempt_id: UUID | None
    legacy_attempt_sequence: int | None
    input_digest: str | None
    provider: str | None
    model: str | None
    status: str
    error_code: str | None = None
    error_detail: str | None = None
    shot_id: UUID | None = None
    shot_version_id: UUID | None = None

    @property
    def error_code_for_block(self) -> str:
        return f"{self.operation.upper()}_SUBMIT_UNRECONCILED"


@dataclass(frozen=True, slots=True)
class VideoSubmitReservation:
    kind: Literal["proceed", "resume"]
    attempt_id: UUID | None = None
    submission: VideoSubmission | None = None
    credits_reserved: int | None = None


@dataclass(frozen=True, slots=True)
class ImageSubmitReservation:
    kind: Literal["proceed", "resume"]
    attempt_id: UUID | None = None
    submission: ImageSubmission | None = None
    credits_reserved: int | None = None


@dataclass(frozen=True, slots=True)
class TtsSubmitReservation:
    kind: Literal["proceed", "cached"]
    attempt_id: UUID | None = None
    receipt: dict[str, Any] | None = None
    credits_reserved: int | None = None


@dataclass(frozen=True, slots=True)
class TextSubmitReservation:
    kind: Literal["proceed"] = "proceed"
    attempt_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class B9SubmitReservation:
    kind: Literal["proceed", "resume"] = "proceed"
    attempt_id: UUID | None = None
    external_task_id: str | None = None
    credits_reserved: int | None = None


class VideoProjectStepJournal(Protocol):
    async def usage(self, project_id: UUID) -> ProjectUsage: ...

    async def submit_attempted(self, project_id: UUID, step_key: str) -> bool: ...

    async def record_submit_attempted(self, project_id: UUID, step_key: str) -> None: ...

    async def submitted_task(self, project_id: UUID, step_key: str) -> VideoSubmission | None: ...

    async def record_submitted(
        self,
        project_id: UUID,
        step_key: str,
        submission: VideoSubmission,
        *,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> None: ...

    async def image_submit_attempted(
        self,
        project_id: UUID,
        step_key: str,
    ) -> bool: ...

    async def record_image_submit_attempted(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        provider: str,
        model: str,
    ) -> None: ...

    async def image_submitted_task(
        self,
        project_id: UUID,
        step_key: str,
    ) -> ImageSubmission | None: ...

    async def record_image_submitted(
        self,
        project_id: UUID,
        step_key: str,
        submission: ImageSubmission,
        *,
        input_digest: str,
        units: dict[str, Any],
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> None: ...

    async def tts_attempted(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str | None = None,
    ) -> bool: ...

    async def record_tts_attempted(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        provider: str,
        model: str,
    ) -> None: ...

    async def tts_completed(
        self,
        project_id: UUID,
        step_key: str,
        input_digest: str,
    ) -> dict[str, Any] | None: ...

    async def record_tts_completed(
        self,
        project_id: UUID,
        step_key: str,
        input_digest: str,
        payload: dict[str, Any],
    ) -> None: ...

    async def record_provider_completed(
        self,
        project_id: UUID,
        step_key: str,
        payload: dict[str, Any],
    ) -> None: ...

    async def reserve_video_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        duration_seconds: float,
        limits: BudgetLimits,
        lease_token: UUID | None = None,
        resolution: str | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> VideoSubmitReservation: ...

    async def reserve_image_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        image_count: int,
        limits: BudgetLimits,
        lease_token: UUID | None = None,
        resolution: str | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> ImageSubmitReservation: ...

    async def reserve_tts_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        tts_characters: int,
        limits: BudgetLimits,
        lease_token: UUID | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> TtsSubmitReservation: ...

    async def mark_submit_accepted(
        self,
        attempt_id: UUID,
        *,
        external_task_id: str | None = None,
    ) -> None: ...

    async def mark_submit_rejected(
        self,
        attempt_id: UUID,
        *,
        project_id: UUID,
        step_key: str,
        operation: SubmitOperation,
        error_code: str,
        error_detail: str,
    ) -> int: ...

    async def mark_submit_unreconciled(
        self,
        attempt_id: UUID,
        *,
        error_code: str,
        error_detail: str,
    ) -> None: ...

    async def reserve_text_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        estimated_prompt_tokens: int,
        max_output_tokens: int,
        limits: BudgetLimits,
        lease_token: UUID | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> TextSubmitReservation: ...

    async def reserve_b9_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        operation: SubmitOperation,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        units: dict[str, Any],
        limits: BudgetLimits,
        resolution: str | None = None,
        lease_token: UUID | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> B9SubmitReservation: ...

    async def mark_submit_succeeded(
        self,
        attempt_id: UUID,
        *,
        actual_units: dict[str, Any] | None = None,
        resolution: str | None = None,
        usage_estimated: bool = False,
    ) -> dict[str, Any] | None: ...

    async def mark_submit_failed_after_accept(
        self,
        attempt_id: UUID,
        *,
        error_code: str,
        error_detail: str,
        settle_instead_of_release: bool = False,
        actual_units: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None: ...
