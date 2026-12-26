"""Read-only reproduction tests proving PROD-013 and TECH-010 defects on baseline defeae9.

These tests are expected to FAIL before M3-1 implementation lands; they make zero
changes to production code.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.application.video_project_executor import VideoProjectStepExecutor
from app.domain.video.budget import usage_from_events
from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey, StepKey
from tests.unit.video.test_video_project_executor import (
    FakeAssembler,
    FakeImageProvider,
    FakeIntake,
    FakeJournal,
    FakeProbe,
    FakeTextProvider,
    FakeVideoProvider,
)


def _make_executor(
    tmp_path: Path,
    *,
    text_content: str = (
        '{"prompt":"A bottle","duration_seconds":5,"resolution":"540p","aspect_ratio":"9:16"}'
    ),
    image_provider: FakeImageProvider | None = None,
    journal: FakeJournal | None = None,
) -> tuple[VideoProjectStepExecutor, FakeJournal]:
    active_journal = journal or FakeJournal()
    executor = VideoProjectStepExecutor(
        text_provider=FakeTextProvider(text_content),
        video_provider=FakeVideoProvider(),
        image_provider=image_provider,
        image_task_provider=None,
        image_model="OG:image2_high",
        tts_provider=None,
        tts_model="tts-l1-v3",
        default_voice_id="",
        intake=FakeIntake(),
        probe=FakeProbe(),
        assembler=FakeAssembler(),
        journal=active_journal,
        output_root=tmp_path,
        poll_interval_seconds=0.01,
        max_polls=3,
    )
    return executor, active_journal


def test_failed_provider_completed_currently_pollutes_budget_usage() -> None:
    """Repro PROD-013/TECH-010: failed provider_completed must not burn output unit caps."""
    usage = usage_from_events(
        [
            ("video.project.image_submit_attempted", {}),
            (
                "video.project.provider_completed",
                {"operation": "image", "status": "failed", "units": {"images": 2}},
            ),
            ("video.project.tts_submit_attempted", {}),
            (
                "video.project.provider_completed",
                {
                    "operation": "tts",
                    "status": "failed",
                    "error_code": "TTS_AUDIO_TOO_LONG",
                    "units": {"characters": 300},
                },
            ),
        ]
    )

    assert usage.images == 0
    assert usage.tts_characters == 0


async def test_executor_unpriced_cost_lacks_price_card_attribution(tmp_path: Path) -> None:
    """Repro PROD-013: provider receipt must include price_card_version and non-unpriced basis."""
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Fast product",
        brief={"prompt": "A bottle on a counter"},
        now=datetime(2026, 12, 26, tzinfo=UTC),
    )
    video_step = next(step for step in project.steps if step.key is StepKey.SEEDANCE_CLIPS)
    executor, journal = _make_executor(tmp_path)

    await executor.execute(project, video_step)

    assert journal.provider_completed, "expected a provider_completed receipt"
    receipt: dict[str, Any] = journal.provider_completed[-1]
    assert receipt.get("cost_basis") != "unpriced"
    assert receipt.get("price_card_version")


async def test_executor_text_step_should_record_budget_or_receipt(tmp_path: Path) -> None:
    """Repro TECH-010: _text step currently bypasses budget reservation and receipts."""
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Fast product",
        brief={"prompt": "A bottle on a counter"},
        now=datetime(2026, 12, 26, tzinfo=UTC),
    )
    text_step = project.current_step
    assert text_step is not None
    executor, journal = _make_executor(tmp_path)

    await executor.execute(project, text_step)

    assert any(
        item.get("operation") == "text" for item in journal.provider_completed
    ), "expected text step to record a provider_completed receipt in the journal"


async def test_executor_sync_image_provider_should_reserve_paid_submit(tmp_path: Path) -> None:
    """Repro TECH-010: sync image_provider currently skips paid_submits reservation."""
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Sync image product",
        brief={
            "product_name": "Bottle",
            "selling_points": ["Compact"],
            "usage_scene": "Travel",
            "tone": "Clear",
            "prompt": "A clean bottle shot",
            "image_count": 1,
        },
        now=datetime(2026, 12, 26, tzinfo=UTC),
    )
    image_step = next(step for step in project.steps if step.key is StepKey.KEYFRAME_IMAGES)
    executor, journal = _make_executor(tmp_path, image_provider=FakeImageProvider())

    await executor.execute(project, image_step)

    assert journal.usage_value.paid_submits == 1, (
        "expected sync image_provider call to reserve paid_submits"
    )
