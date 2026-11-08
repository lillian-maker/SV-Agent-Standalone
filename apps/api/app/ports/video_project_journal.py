from typing import Any, Protocol
from uuid import UUID

from app.domain.video.budget import ProjectUsage
from app.ports.image_provider import ImageSubmission
from app.ports.video_provider import VideoSubmission

PROVIDER_RECEIPT_EVENT_TYPES = (
    "video.project.video_submit_attempted",
    "video.project.video_submitted",
    "video.project.image_submit_attempted",
    "video.project.image_submitted",
    "video.project.tts_submit_attempted",
    "video.project.tts_completed",
    "video.project.provider_completed",
)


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
    ) -> None: ...

    async def tts_attempted(
        self,
        project_id: UUID,
        step_key: str,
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
