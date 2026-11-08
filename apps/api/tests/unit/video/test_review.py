from dataclasses import replace

from app.domain.video.review import ReviewFacts, ReviewThresholds, evaluate_review


def _facts(**overrides: object) -> ReviewFacts:
    facts = ReviewFacts(
        target_duration_seconds=4.0,
        duration_seconds=4.0,
        has_audio=True,
        has_subtitles=True,
        subtitle_cue_count=2,
        audio_truncated=False,
        quality_available=True,
        mean_volume_db=-20.0,
        max_volume_db=-1.0,
        silence_seconds=0.5,
        black_seconds=0.0,
        failed_steps=0,
        receipt_count=2,
        receipts_redacted=True,
        artifact_present=True,
        artifact_sha256_matches=True,
    )
    return replace(facts, **overrides)


def test_review_passes_when_all_technical_checks_hold() -> None:
    result = evaluate_review(_facts(), ReviewThresholds())

    assert result.verdict == "pass"
    assert all(check.status == "pass" for check in result.checks)


def test_review_fails_on_black_frames_and_missing_audio() -> None:
    result = evaluate_review(
        _facts(black_seconds=2.0, has_audio=False),
        ReviewThresholds(),
    )

    assert result.verdict == "fail"
    failed = {check.key for check in result.checks if check.status == "fail"}
    assert {"black_frames", "audio_present"} <= failed


def test_review_fails_when_quality_facts_are_unavailable() -> None:
    result = evaluate_review(
        _facts(
            quality_available=False,
            mean_volume_db=None,
            max_volume_db=None,
            silence_seconds=None,
            black_seconds=None,
        ),
        ReviewThresholds(),
    )

    assert result.verdict == "fail"
    failed = {check.key for check in result.checks if check.status == "fail"}
    assert {"quality_available", "peak_level", "silence_ratio", "black_frames"} <= failed


def test_review_warns_when_no_provider_receipts_are_present() -> None:
    result = evaluate_review(
        _facts(receipt_count=0),
        ReviewThresholds(),
    )

    assert result.verdict == "warn"
    receipt = next(check for check in result.checks if check.key == "receipts_present")
    assert receipt.status == "warn"


def test_review_warns_on_moderate_silence_and_fails_on_extreme_silence() -> None:
    warned = evaluate_review(
        _facts(silence_seconds=2.0),
        ReviewThresholds(),
    )
    failed = evaluate_review(
        _facts(silence_seconds=3.5),
        ReviewThresholds(),
    )

    assert warned.verdict == "warn"
    warned_check = next(check for check in warned.checks if check.key == "silence_ratio")
    assert warned_check.status == "warn"
    assert failed.verdict == "fail"
    failed_check = next(check for check in failed.checks if check.key == "silence_ratio")
    assert failed_check.status == "fail"


def test_review_fails_on_duration_deviation_and_truncated_audio() -> None:
    result = evaluate_review(
        _facts(duration_seconds=5.0, audio_truncated=True),
        ReviewThresholds(),
    )

    assert result.verdict == "fail"
    failed = {check.key for check in result.checks if check.status == "fail"}
    assert {"duration", "audio_not_truncated"} <= failed


def test_review_fails_when_artifact_hash_does_not_match() -> None:
    result = evaluate_review(
        _facts(artifact_sha256_matches=False),
        ReviewThresholds(),
    )

    assert result.verdict == "fail"
    check = next(item for item in result.checks if item.key == "artifact_sha256")
    assert check.status == "fail"


def test_review_allows_silent_fast_mode() -> None:
    result = evaluate_review(
        _facts(
            has_audio=False,
            has_subtitles=False,
            subtitle_cue_count=0,
            mean_volume_db=None,
            max_volume_db=None,
            silence_seconds=None,
        ),
        ReviewThresholds(),
        allow_silent=True,
    )

    assert result.verdict == "pass"
    keys = {check.key for check in result.checks}
    assert "fast_mode_silent" in keys
    assert (
        not {
            "audio_present",
            "subtitles",
            "peak_level",
            "silence_ratio",
        }
        & keys
    )
    assert (
        next(check for check in result.checks if check.key == "fast_mode_silent").status == "pass"
    )


def test_silent_fast_mode_still_fails_on_black_frames() -> None:
    result = evaluate_review(
        _facts(
            has_audio=False,
            has_subtitles=False,
            subtitle_cue_count=0,
            mean_volume_db=None,
            max_volume_db=None,
            silence_seconds=None,
            black_seconds=1.0,
        ),
        ReviewThresholds(),
        allow_silent=True,
    )

    assert result.verdict == "fail"
    failed = {check.key for check in result.checks if check.status == "fail"}
    assert failed == {"black_frames"}


def test_allow_silent_still_checks_peak_when_audio_is_present() -> None:
    result = evaluate_review(
        _facts(has_audio=True, max_volume_db=1.0),
        ReviewThresholds(),
        allow_silent=True,
    )

    assert result.verdict == "fail"
    failed = {check.key for check in result.checks if check.status == "fail"}
    assert "peak_level" in failed
    assert "fast_mode_silent" not in {check.key for check in result.checks}
