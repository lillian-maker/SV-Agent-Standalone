from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.domain.video.generation import VideoGeneration


class VideoArtifactOutput(BaseModel):
    storage_path: str
    sha256: str
    mime_type: str
    size_bytes: int
    duration_seconds: float | None
    width: int | None
    height: int | None
    video_codec: str | None
    has_audio: bool | None


class VideoGenerationInputsOutput(BaseModel):
    first_frame_url: str | None
    last_frame_url: str | None
    reference_image_urls: list[str]
    reference_video_url: str | None
    base_video_url: str | None
    motion_video_url: str | None
    character_orientation: str


class VideoGenerationOutput(BaseModel):
    id: UUID
    scene_key: str
    prompt: str
    model: str
    fallback_model: str
    status: str
    inputs: VideoGenerationInputsOutput
    provider: str | None
    error_code: str | None
    error_message: str | None
    artifact: VideoArtifactOutput | None
    revision: int
    created_at: datetime
    updated_at: datetime


def video_generation_output(
    generation: VideoGeneration,
) -> VideoGenerationOutput:
    artifact = generation.artifact
    return VideoGenerationOutput(
        id=generation.id,
        scene_key=generation.scene.value,
        prompt=generation.prompt,
        model=generation.model,
        fallback_model=generation.fallback_model,
        status=generation.status.value,
        inputs=VideoGenerationInputsOutput(
            first_frame_url=generation.inputs.first_frame_url,
            last_frame_url=generation.inputs.last_frame_url,
            reference_image_urls=list(generation.inputs.reference_image_urls),
            reference_video_url=generation.inputs.reference_video_url,
            base_video_url=generation.inputs.base_video_url,
            motion_video_url=generation.inputs.motion_video_url,
            character_orientation=generation.inputs.character_orientation,
        ),
        provider=generation.provider,
        error_code=generation.error_code,
        error_message=generation.error_message,
        artifact=VideoArtifactOutput(
            storage_path=artifact.storage_path,
            sha256=artifact.sha256,
            mime_type=artifact.mime_type,
            size_bytes=artifact.size_bytes,
            duration_seconds=artifact.duration_seconds,
            width=artifact.width,
            height=artifact.height,
            video_codec=artifact.video_codec,
            has_audio=artifact.has_audio,
        )
        if artifact is not None
        else None,
        revision=generation.revision,
        created_at=generation.created_at,
        updated_at=generation.updated_at,
    )
