"""Unit tests for model consistency matrix, duration rounding, and audio=False default."""

from __future__ import annotations

import pytest

from app.domain.video.consistency import (
    MODEL_CONSISTENCY_MATRIX,
    resolve_provider_duration,
    resolve_shot_video_request,
)
from app.domain.video.shots import ShotDurationInvalidError


def test_matrix_covers_all_five_routed_models() -> None:
    expected = {
        "minimax-video-h3",
        "kling-video-v3",
        "kling-video-v4",
        "kling-video-motion-control-v3.0",
        "pixverse-video-c1",
    }
    assert set(MODEL_CONSISTENCY_MATRIX.keys()) == expected


def test_resolve_provider_duration_rounds_up_to_supported_integer() -> None:
    # H3 supports [4, 6, 8, 10] (or 6/10 depending on spec); 3s rounds up >= 4s.
    h3_3s = resolve_provider_duration("minimax-video-h3", 3.0)
    assert h3_3s >= 4
    with pytest.raises(ShotDurationInvalidError):
        resolve_provider_duration("minimax-video-h3", 0.0)
    with pytest.raises(ShotDurationInvalidError):
        resolve_provider_duration("minimax-video-h3", 99.0)


def test_native_audio_defaults_off_and_conflicting_fields_degrade_safely() -> None:
    # Default audio is strictly False across all models.
    decision = resolve_shot_video_request(
        model="minimax-video-h3",
        duration_seconds=resolve_provider_duration("minimax-video-h3", 3.0),
        resolution="720p",
        aspect_ratio="9:16",
        first_frame_url="https://example.com/first.png",
        last_frame_url="https://example.com/last.png",
        reference_image_urls=["https://example.com/ref.png"],
        seed=42,
    )
    assert decision.audio is False
    assert decision.mode == "first_last_frame"
    assert decision.reference_image_urls == ()
    assert decision.seed is None
    assert "reference_image_urls" in decision.degraded_fields
    assert "seed" in decision.degraded_fields

    # Kling V4 allows frames + refs simultaneously, does not support native audio.
    v4 = resolve_shot_video_request(
        model="kling-video-v4",
        duration_seconds=resolve_provider_duration("kling-video-v4", 5.0),
        resolution="720p",
        aspect_ratio="9:16",
        first_frame_url="https://example.com/first.png",
        reference_image_urls=["https://example.com/ref.png"],
        audio=True,
    )
    assert v4.audio is False
    assert "audio" in v4.degraded_fields
    assert v4.mode == "first_frame_and_reference"

    # PixVerse C1 supports seed.
    c1 = resolve_shot_video_request(
        model="pixverse-video-c1",
        duration_seconds=resolve_provider_duration("pixverse-video-c1", 5.0),
        resolution="720p",
        aspect_ratio="9:16",
        seed=1234,
    )
    assert c1.audio is False
    assert c1.seed == 1234
