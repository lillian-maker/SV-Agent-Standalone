from collections.abc import Sequence

from app.domain.video.contracts import VideoTaskState
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoProviderUnavailable,
    VideoSubmission,
    VideoTaskStatus,
)


class FakeVideoProvider:
    provider_label = "fake"

    def __init__(
        self,
        *,
        states: Sequence[VideoTaskState] | None = None,
        output_url: str = "https://example.test/fake.mp4",
        fail_submit: bool = False,
    ) -> None:
        self._states = list(states or [VideoTaskState.SUCCEEDED])
        self.output_url = output_url
        self.fail_submit = fail_submit

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        if self.fail_submit:
            raise VideoProviderUnavailable("Fake video provider rejected the task.")
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id="fake-task",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        state = self._states.pop(0) if self._states else VideoTaskState.SUCCEEDED
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=state,
            output_url=self.output_url if state is VideoTaskState.SUCCEEDED else None,
            provider_status=state.value,
        )
