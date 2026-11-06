from datetime import UTC, datetime

import pytest

from app.domain.video.generation import (
    InvalidVideoGenerationTransition,
    VideoArtifactInvalid,
    VideoGeneration,
    VideoGenerationArtifact,
    VideoGenerationInputs,
    VideoGenerationStatus,
)
from app.domain.video.scenes import SceneKey

NOW = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)


def _generation(**overrides: object) -> VideoGeneration:
    values: dict[str, object] = {
        "scene": SceneKey.S1_PRODUCT_DIRECT,
        "prompt": "A product on a kitchen counter.",
        "duration_seconds": 5,
        "resolution": "720p",
        "aspect_ratio": "9:16",
        "audio": False,
        "idempotency_key": "video-001",
        "now": NOW,
    }
    values.update(overrides)
    return VideoGeneration.create(**values)  # type: ignore[arg-type]


def _artifact() -> VideoGenerationArtifact:
    return VideoGenerationArtifact(
        storage_path="video-generations/abc/clip.mp4",
        sha256="a" * 64,
        mime_type="video/mp4",
        size_bytes=1024,
        duration_seconds=5.0,
        width=720,
        height=1280,
        video_codec="h264",
        has_audio=False,
    )


def test_create_uses_the_scene_route() -> None:
    generation = _generation()

    assert generation.model == "minimax-video-h3"
    assert generation.fallback_model == "kling-video-v4"
    assert generation.status is VideoGenerationStatus.QUEUED
    assert generation.revision == 1


def test_requested_model_becomes_primary_and_route_primary_becomes_fallback() -> None:
    generation = _generation(requested_model="kling-video-v4")

    assert generation.model == "kling-video-v4"
    assert generation.fallback_model == "minimax-video-h3"


def test_input_digest_is_stable_and_changes_with_the_prompt() -> None:
    first = _generation()
    second = _generation()
    different = _generation(prompt="A different product.")

    assert first.input_digest == second.input_digest
    assert first.input_digest != different.input_digest


def test_submit_and_succeed_transitions() -> None:
    generation = _generation()
    submitted = generation.mark_submitted(
        provider="tokenhub", provider_task_id="task-1", model="minimax-video-h3"
    )
    running = submitted.mark_running()
    succeeded = running.mark_succeeded(_artifact())

    assert submitted.status is VideoGenerationStatus.SUBMITTED
    assert running.status is VideoGenerationStatus.RUNNING
    assert succeeded.status is VideoGenerationStatus.SUCCEEDED
    assert succeeded.artifact == _artifact()
    assert succeeded.revision == 4


def test_failure_is_terminal() -> None:
    failed = _generation().mark_failed(
        error_code="VIDEO_PROVIDER_UNAVAILABLE", error_message="provider down"
    )

    assert failed.status is VideoGenerationStatus.FAILED
    with pytest.raises(InvalidVideoGenerationTransition):
        failed.mark_running()


def test_cannot_succeed_before_submission() -> None:
    with pytest.raises(InvalidVideoGenerationTransition):
        _generation().mark_succeeded(_artifact())


def test_artifact_rejects_absolute_paths_and_bad_hashes() -> None:
    with pytest.raises(VideoArtifactInvalid):
        VideoGenerationArtifact(
            storage_path="/tmp/clip.mp4",
            sha256="a" * 64,
            mime_type="video/mp4",
            size_bytes=1,
            duration_seconds=None,
            width=None,
            height=None,
            video_codec=None,
            has_audio=None,
        )
    with pytest.raises(VideoArtifactInvalid):
        VideoGenerationArtifact(
            storage_path="video-generations/abc/clip.mp4",
            sha256="not-a-hash",
            mime_type="video/mp4",
            size_bytes=1,
            duration_seconds=None,
            width=None,
            height=None,
            video_codec=None,
            has_audio=None,
        )


def test_inputs_are_part_of_the_input_digest() -> None:
    base = _generation()
    with_frame = _generation(
        inputs=VideoGenerationInputs(first_frame_url="https://cdn.test/start.jpg")
    )

    assert base.input_digest != with_frame.input_digest
    assert with_frame.inputs.first_frame_url == "https://cdn.test/start.jpg"


def test_motion_control_requires_image_and_motion_video() -> None:
    generation = _generation(
        scene=SceneKey.S3_INFLUENCER_REMIX,
        requested_model="kling-video-motion-control-v3.0",
        inputs=VideoGenerationInputs(
            first_frame_url="https://cdn.test/character.jpg",
            motion_video_url="https://cdn.test/motion.mp4",
        ),
    )

    assert generation.model == "kling-video-motion-control-v3.0"

    with pytest.raises(ValueError):
        _generation(
            scene=SceneKey.S3_INFLUENCER_REMIX,
            requested_model="kling-video-motion-control-v3.0",
            inputs=VideoGenerationInputs(first_frame_url="https://cdn.test/character.jpg"),
        )


def test_motion_video_requires_a_motion_control_model() -> None:
    with pytest.raises(ValueError):
        _generation(inputs=VideoGenerationInputs(motion_video_url="https://cdn.test/motion.mp4"))


def test_inputs_require_https_and_last_frame_needs_first_frame() -> None:
    with pytest.raises(ValueError):
        VideoGenerationInputs(first_frame_url="http://cdn.test/start.jpg")
    with pytest.raises(ValueError):
        VideoGenerationInputs(last_frame_url="https://cdn.test/end.jpg")
