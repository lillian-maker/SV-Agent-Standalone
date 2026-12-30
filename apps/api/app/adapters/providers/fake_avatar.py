"""Deterministic fake avatar & lip-sync provider (B9 / AD-12).

Name contains 'fake' so DeliveryEnvelope automatically records UNKNOWN_FAKE_PROVIDER.
Never calls any external network API.
"""

from __future__ import annotations

import hashlib

from app.domain.video.contracts import VideoTaskState
from app.ports.avatar_provider import (
    AvatarGenerationRequest,
    AvatarProvider,
    AvatarSubmission,
    AvatarTaskResult,
    LipSyncRequest,
)


def _deterministic_fake_mp4_bytes(seed: str, duration_seconds: int) -> bytes:
    digest = hashlib.sha256(f"fake-avatar:{seed}:{duration_seconds}".encode()).hexdigest()
    # Minimal deterministic ftyp+moov marker payload for unit/non-ffmpeg paths.
    header = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41"
    return header + f"FAKE_AVATAR_CLIP:{digest}:{duration_seconds}s".encode()


class FakeAvatarProvider(AvatarProvider):
    provider_label: str = "fake-avatar"
    default_avatar_model: str = "fake-avatar-v1"
    default_lipsync_model: str = "fake-lipsync-v1"

    def __init__(self) -> None:
        self.submit_calls: list[AvatarGenerationRequest] = []
        self.lipsync_calls: list[LipSyncRequest] = []
        self._tasks: dict[str, AvatarTaskResult] = {}

    async def submit(self, request: AvatarGenerationRequest) -> AvatarSubmission:
        self.submit_calls.append(request)
        task_id = "fake-av-" + hashlib.sha256(request.idempotency_key.encode()).hexdigest()[:16]
        payload = _deterministic_fake_mp4_bytes(
            f"{request.avatar_ref}:{request.locale}:{request.shot_kind}:{request.script_text or ''}",
            request.duration_seconds,
        )
        self._tasks[task_id] = AvatarTaskResult(
            task_id=task_id,
            state=VideoTaskState.SUCCEEDED,
            video_bytes=payload,
            mime_type="video/mp4",
            duration_seconds=float(request.duration_seconds),
            has_audio=True,
        )
        return AvatarSubmission(
            provider=self.provider_label,
            model=request.model or self.default_avatar_model,
            task_id=task_id,
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: AvatarSubmission) -> AvatarTaskResult:
        res = self._tasks.get(submission.task_id)
        if res is None:
            return AvatarTaskResult(
                task_id=submission.task_id,
                state=VideoTaskState.FAILED,
                error_code="AVATAR_TASK_NOT_FOUND",
                error_message="Unknown fake avatar task id.",
            )
        return res

    async def submit_lip_sync(self, request: LipSyncRequest) -> AvatarSubmission:
        self.lipsync_calls.append(request)
        task_id = "fake-ls-" + hashlib.sha256(request.idempotency_key.encode()).hexdigest()[:16]
        payload = _deterministic_fake_mp4_bytes(
            f"lipsync:{request.source_video_sha256}:{request.audio_sha256}:{request.locale}",
            request.duration_seconds,
        )
        self._tasks[task_id] = AvatarTaskResult(
            task_id=task_id,
            state=VideoTaskState.SUCCEEDED,
            video_bytes=payload,
            mime_type="video/mp4",
            duration_seconds=float(request.duration_seconds),
            has_audio=True,
        )
        return AvatarSubmission(
            provider=self.provider_label,
            model=request.model or self.default_lipsync_model,
            task_id=task_id,
            state=VideoTaskState.QUEUED,
        )

    async def get_lip_sync_status(self, submission: AvatarSubmission) -> AvatarTaskResult:
        return await self.get_status(submission)
