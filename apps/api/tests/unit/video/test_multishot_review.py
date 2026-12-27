"""Unit tests for multi-shot review rules, fade exemption, and voiceover presence."""

from __future__ import annotations

from app.domain.video.review import ReviewFacts, ReviewThresholds, evaluate_review


def _base_facts(**overrides: object) -> ReviewFacts:
    data: dict[str, object] = {
        "target_duration_seconds": 15.0,
        "duration_seconds": 15.4,
        "has_audio": True,
        "has_subtitles": True,
        "subtitle_cue_count": 5,
        "audio_truncated": False,
        "quality_available": True,
        "mean_volume_db": -16.0,
        "max_volume_db": -2.0,
        "silence_seconds": 1.0,
        "black_seconds": 0.4,
        "failed_steps": 0,
        "receipt_count": 5,
        "receipts_redacted": True,
        "artifact_present": True,
        "artifact_sha256_matches": True,
        "shot_count": 5,
        "failed_shots": 0,
        "reconciling_shots": 0,
        "assembly_stale": False,
        "has_music": True,
        "voiceover_duration_seconds": 9.5,
        "has_voiceover_text": True,
        "black_intervals": ((2.8, 3.2),),
        "fade_transition_windows": ((2.75, 3.25),),
    }
    data.update(overrides)
    return ReviewFacts(**data)  # type: ignore[arg-type]


def test_multishot_tolerance_and_fade_dark_frame_exemption() -> None:
    res = evaluate_review(_base_facts(), ReviewThresholds())
    by_key = {c.key: c for c in res.checks}
    assert by_key["duration"].status == "pass"
    assert by_key["black_frames"].status == "pass"
    assert by_key["shots_complete"].status == "pass"
    assert by_key["voiceover_present"].status == "pass"
    assert res.verdict == "pass"


def test_mid_clip_black_screen_and_stale_assembly_fail() -> None:
    res = evaluate_review(
        _base_facts(
            black_seconds=1.5,
            black_intervals=((2.8, 3.2), (7.0, 8.1)),
            assembly_stale=True,
            voiceover_duration_seconds=0.0,
        ),
        ReviewThresholds(),
    )
    by_key = {c.key: c for c in res.checks}
    assert by_key["black_frames"].status == "fail"
    assert by_key["shots_complete"].status == "fail"
    assert by_key["voiceover_present"].status == "fail"
    assert res.verdict == "fail"
