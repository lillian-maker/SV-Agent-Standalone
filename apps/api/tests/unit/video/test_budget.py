import pytest

from app.domain.video.budget import (
    BudgetExceeded,
    BudgetLimits,
    ProjectUsage,
    assert_budget,
    budget_snapshot,
    usage_from_events,
)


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


def test_zero_limit_disables_the_cap() -> None:
    assert_budget(
        BudgetLimits(),
        ProjectUsage(images=100, video_seconds=100, tts_characters=100),
        images=1,
        video_seconds=1,
        tts_characters=1,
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
