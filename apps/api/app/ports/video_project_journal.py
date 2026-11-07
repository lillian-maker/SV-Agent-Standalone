from typing import Protocol
from uuid import UUID

from app.ports.video_provider import VideoSubmission


class VideoProjectStepJournal(Protocol):
    async def submit_attempted(self, project_id: UUID, step_key: str) -> bool: ...

    async def record_submit_attempted(self, project_id: UUID, step_key: str) -> None: ...

    async def submitted_task(self, project_id: UUID, step_key: str) -> VideoSubmission | None: ...

    async def record_submitted(
        self,
        project_id: UUID,
        step_key: str,
        submission: VideoSubmission,
    ) -> None: ...
