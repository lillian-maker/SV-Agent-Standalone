from datetime import UTC, datetime

import pytest

from app.application.video_projects import DeterministicStepExecutor
from app.domain.video.projects import (
    InvalidVideoProjectTransition,
    SceneBriefInvalid,
    VideoProject,
    VideoProjectStatus,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey

NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


def _project() -> VideoProject:
    return VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Bottle warmer launch",
        brief={
            "product_name": "Bottle Warmer",
            "selling_points": ["fast"],
            "usage_scene": "night feed",
            "tone": "warm",
        },
        now=NOW,
    )


def test_create_rejects_missing_scene_inputs() -> None:
    with pytest.raises(SceneBriefInvalid) as exc_info:
        VideoProject.create(
            scene=SceneKey.S2_BRAND_CAMPAIGN,
            title="Campaign",
            brief={"brand_package": "Momcozy"},
        )

    assert exc_info.value.missing == (
        "campaign_theme",
        "key_message",
        "target_audience",
    )


def test_create_allows_an_asset_input_to_arrive_after_creation() -> None:
    project = VideoProject.create(
        scene=SceneKey.S3_INFLUENCER_REMIX,
        title="Remix",
        brief={
            "product_to_feature": "Bottle warmer",
            "influencer_name": "Creator",
            "product_url": "https://example.com/bottle-warmer",
            "cta_text": "Shop the warmer",
        },
    )

    assert project.scene is SceneKey.S3_INFLUENCER_REMIX


def test_create_builds_the_scene_steps() -> None:
    project = _project()

    assert project.status is VideoProjectStatus.DRAFT
    assert project.current_step_index == 0
    assert len(project.steps) == 12
    assert project.current_step is not None
    assert project.current_step.key is StepKey.STRATEGY


def test_completing_a_non_gate_step_advances() -> None:
    project = _project().start_current_step(now=NOW)
    completed = project.complete_current_step({"ok": True}, now=NOW)

    assert completed.status is VideoProjectStatus.RUNNING
    assert completed.current_step_index == 1
    assert completed.steps[0].status is VideoStepStatus.COMPLETED


def test_completing_a_gate_step_waits_for_approval() -> None:
    project = _project().start_current_step(now=NOW)
    project = project.complete_current_step({"ok": True}, now=NOW)
    project = project.start_current_step(now=NOW)
    project = project.complete_current_step({"script": "draft"}, now=NOW)

    assert project.status is VideoProjectStatus.AWAITING_APPROVAL
    assert project.current_step_index == 1

    approved = project.approve_current_gate(decision="approved", rationale="looks good", now=NOW)

    assert approved.status is VideoProjectStatus.RUNNING
    assert approved.current_step_index == 2
    assert approved.steps[1].output is not None
    assert approved.steps[1].output["gate_decision"] == "approved"


def test_rejecting_a_gate_fails_the_project() -> None:
    project = _project().start_current_step(now=NOW)
    project = project.complete_current_step({}, now=NOW)
    project = project.start_current_step(now=NOW)
    project = project.complete_current_step({}, now=NOW)

    rejected = project.approve_current_gate(decision="rejected", rationale="wrong claim", now=NOW)

    assert rejected.status is VideoProjectStatus.FAILED
    assert rejected.steps[1].output is not None
    assert rejected.steps[1].output["gate_decision"] == "rejected"


def test_skip_current_step_advances() -> None:
    project = _project().skip_current_step("not available", now=NOW)

    assert project.current_step_index == 1
    assert project.steps[0].status is VideoStepStatus.SKIPPED
    assert project.steps[0].output == {
        "skipped": True,
        "reason": "not available",
    }


def test_invalid_transitions_are_rejected() -> None:
    project = _project()

    with pytest.raises(InvalidVideoProjectTransition):
        project.complete_current_step({})
    with pytest.raises(InvalidVideoProjectTransition):
        project.approve_current_gate(decision="approved")


async def test_deterministic_executor_returns_orchestration_state() -> None:
    project = _project()
    step = project.current_step
    assert step is not None

    output = await DeterministicStepExecutor().execute(project, step)

    assert output["status"] == "placeholder"
    assert output["step"] == "strategy"
    assert output["scene"] == "product_direct"
    assert output["brief"] == project.brief
