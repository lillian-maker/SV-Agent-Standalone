import pytest

from app.domain.video.budget import (
    DEFAULT_MAX_IMAGES,
    DEFAULT_MAX_PAID_SUBMITS,
    DEFAULT_MAX_TTS_CHARACTERS,
    DEFAULT_MAX_VIDEO_SECONDS,
    BudgetExceeded,
    BudgetLimits,
    ProjectUsage,
    assert_budget,
    budget_snapshot,
    usage_from_events,
)
from app.settings import Settings


def test_usage_comes_from_completed_units_and_attempts() -> None:
    usage = usage_from_events(
        [
            ("video.project.image_submit_attempted", {}),
            (
                "video.project.provider_completed",
                {"operation": "image", "units": {"images": 2}},
            ),
            ("video.project.video_submit_attempted", {}),
            (
                "video.project.provider_completed",
                {"operation": "video", "units": {"seconds": 5}},
            ),
            ("video.project.tts_submit_attempted", {}),
            (
                "video.project.provider_completed",
                {"operation": "tts", "units": {"characters": 40}},
            ),
        ]
    )

    assert usage == ProjectUsage(
        images=2,
        video_seconds=5.0,
        tts_characters=40,
        paid_submits=3,
    )


def test_resumed_image_with_empty_units_is_not_double_counted() -> None:
    usage = usage_from_events(
        [
            ("video.project.image_submit_attempted", {}),
            (
                "video.project.provider_completed",
                {"operation": "image", "units": {}},
            ),
        ]
    )

    assert usage.images == 0
    assert usage.paid_submits == 1


def test_uncharged_rejection_and_reconciliation_credit_back_paid_submit() -> None:
    usage = usage_from_events(
        [
            ("video.project.video_submit_attempted", {}),
            ("video.project.submit_rejected", {"charged": False}),
            ("video.project.image_submit_attempted", {}),
            ("video.project.submit_reconciled", {"resolution": "confirm_not_charged"}),
            ("video.project.tts_submit_attempted", {}),
            ("video.project.submit_reconciled", {"resolution": "attach_task_id"}),
        ]
    )

    assert usage.paid_submits == 1


def test_credit_back_never_goes_negative() -> None:
    usage = usage_from_events(
        [
            ("video.project.submit_rejected", {"charged": False}),
            ("video.project.submit_reconciled", {"resolution": "confirm_not_charged"}),
        ]
    )

    assert usage.paid_submits == 0


@pytest.mark.parametrize(
    ("limits", "usage", "kwargs", "code"),
    [
        (
            BudgetLimits(max_images=1),
            ProjectUsage(images=1),
            {"images": 1},
            "BUDGET_IMAGE_LIMIT",
        ),
        (
            BudgetLimits(max_video_seconds=5),
            ProjectUsage(video_seconds=5),
            {"video_seconds": 1},
            "BUDGET_VIDEO_SECONDS_LIMIT",
        ),
        (
            BudgetLimits(max_tts_characters=10),
            ProjectUsage(tts_characters=10),
            {"tts_characters": 1},
            "BUDGET_TTS_CHARACTERS_LIMIT",
        ),
        (
            BudgetLimits(max_paid_submits=1),
            ProjectUsage(paid_submits=1),
            {},
            "BUDGET_PAID_SUBMIT_LIMIT",
        ),
    ],
)
def test_budget_blocks_projected_usage(
    limits: BudgetLimits,
    usage: ProjectUsage,
    kwargs: dict[str, int],
    code: str,
) -> None:
    with pytest.raises(BudgetExceeded) as failure:
        assert_budget(limits, usage, **kwargs)

    assert failure.value.code == code


@pytest.mark.parametrize(
    ("limits", "kwargs", "expected_code"),
    [
        (
            BudgetLimits(max_images=0),
            {"images": 1, "submit": False},
            "BUDGET_IMAGE_LIMIT",
        ),
        (
            BudgetLimits(max_video_seconds=0.0),
            {"video_seconds": 5.0, "submit": False},
            "BUDGET_VIDEO_SECONDS_LIMIT",
        ),
        (
            BudgetLimits(max_tts_characters=0),
            {"tts_characters": 10, "submit": False},
            "BUDGET_TTS_CHARACTERS_LIMIT",
        ),
        (
            BudgetLimits(max_paid_submits=0),
            {"submit": True},
            "BUDGET_PAID_SUBMIT_LIMIT",
        ),
    ],
)
def test_zero_limit_blocks_paid_calls(
    limits: BudgetLimits,
    kwargs: dict[str, object],
    expected_code: str,
) -> None:
    with pytest.raises(BudgetExceeded) as failure:
        assert_budget(limits, ProjectUsage(), **kwargs)  # type: ignore[arg-type]

    assert failure.value.code == expected_code


def test_zero_limit_snapshot_reports_zero_remaining_not_none() -> None:
    snapshot = budget_snapshot(
        BudgetLimits(
            max_images=0,
            max_video_seconds=0.0,
            max_tts_characters=0,
            max_paid_submits=0,
        ),
        ProjectUsage(),
    )

    assert snapshot["remaining"] == {
        "images": 0.0,
        "video_seconds": 0.0,
        "tts_characters": 0.0,
        "paid_submits": 0.0,
    }


def test_budget_limits_default_when_unset_and_preserve_explicit_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "REM_VIDEO_PROJECT_BUDGET_MAX_IMAGES",
        "REM_VIDEO_PROJECT_BUDGET_MAX_VIDEO_SECONDS",
        "REM_VIDEO_PROJECT_BUDGET_MAX_TTS_CHARACTERS",
        "REM_VIDEO_PROJECT_BUDGET_MAX_PAID_SUBMITS",
    ):
        monkeypatch.delenv(name, raising=False)

    defaults = Settings(_env_file=None)  # type: ignore[call-arg]
    assert defaults.video_project_budget_limits() == BudgetLimits(
        max_images=DEFAULT_MAX_IMAGES,
        max_video_seconds=DEFAULT_MAX_VIDEO_SECONDS,
        max_tts_characters=DEFAULT_MAX_TTS_CHARACTERS,
        max_paid_submits=DEFAULT_MAX_PAID_SUBMITS,
    )

    monkeypatch.setenv("REM_VIDEO_PROJECT_BUDGET_MAX_IMAGES", "")
    monkeypatch.setenv("REM_VIDEO_PROJECT_BUDGET_MAX_VIDEO_SECONDS", "   ")
    monkeypatch.setenv("REM_VIDEO_PROJECT_BUDGET_MAX_TTS_CHARACTERS", "")
    monkeypatch.setenv("REM_VIDEO_PROJECT_BUDGET_MAX_PAID_SUBMITS", "")
    blank = Settings(_env_file=None)  # type: ignore[call-arg]
    assert blank.video_project_budget_limits() == BudgetLimits()

    monkeypatch.setenv("REM_VIDEO_PROJECT_BUDGET_MAX_IMAGES", "0")
    monkeypatch.setenv("REM_VIDEO_PROJECT_BUDGET_MAX_VIDEO_SECONDS", "0")
    monkeypatch.setenv("REM_VIDEO_PROJECT_BUDGET_MAX_TTS_CHARACTERS", "0")
    monkeypatch.setenv("REM_VIDEO_PROJECT_BUDGET_MAX_PAID_SUBMITS", "0")
    zeros = Settings(_env_file=None)  # type: ignore[call-arg]
    assert zeros.video_project_budget_limits() == BudgetLimits(
        max_images=0,
        max_video_seconds=0.0,
        max_tts_characters=0,
        max_paid_submits=0,
    )


def test_budget_snapshot_exposes_remaining_and_exhaustion() -> None:
    snapshot = budget_snapshot(
        BudgetLimits(
            max_images=2,
            max_video_seconds=10,
            max_tts_characters=20,
            max_paid_submits=3,
        ),
        ProjectUsage(
            images=1,
            video_seconds=4,
            tts_characters=5,
            paid_submits=1,
        ),
    )

    assert snapshot["remaining"]["images"] == 1.0
    assert snapshot["remaining"]["video_seconds"] == 6.0
    assert snapshot["remaining"]["tts_characters"] == 15.0
    assert snapshot["remaining"]["paid_submits"] == 2.0
