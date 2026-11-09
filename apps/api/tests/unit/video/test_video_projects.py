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


def _project_at_gate() -> VideoProject:
    project = _project().start_current_step(now=NOW)
    project = project.complete_current_step({"strategy": "done"}, now=NOW)
    project = project.start_current_step(now=NOW)
    return project.complete_current_step({"script": "draft"}, now=NOW)


def _failed_project() -> VideoProject:
    return _project().start_current_step(now=NOW).fail_current_step(
        error_code="PROVIDER_ERROR",
        error_message="clip generation failed",
        now=NOW,
    )


def test_retry_failed_step_resets_the_current_step() -> None:
    failed = _failed_project()
    failed_step = failed.steps[0]

    recovered = failed.retry_failed_step(now=NOW)

    assert recovered.status is VideoProjectStatus.RUNNING
    assert recovered.revision == failed.revision + 1
    step = recovered.steps[0]
    assert step.status is VideoStepStatus.PENDING
    assert step.key is failed_step.key
    assert step.label == failed_step.label
    assert step.gate_after is failed_step.gate_after
    assert step.output is None
    assert step.error_code is None
    assert step.error_message is None
    assert step.started_at is None
    assert step.finished_at is None


def test_retry_failed_step_requires_a_failed_project() -> None:
    with pytest.raises(InvalidVideoProjectTransition):
        _project().retry_failed_step(now=NOW)

    running = _project().start_current_step(now=NOW)
    with pytest.raises(InvalidVideoProjectTransition):
        running.retry_failed_step(now=NOW)


def test_retry_failed_step_after_gate_rejection_points_to_revise() -> None:
    rejected = _project_at_gate().approve_current_gate(
        decision="rejected",
        rationale="off brand",
        now=NOW,
    )
    assert rejected.status is VideoProjectStatus.FAILED

    with pytest.raises(InvalidVideoProjectTransition) as exc_info:
        rejected.retry_failed_step(now=NOW)

    assert "revise" in str(exc_info.value)


def test_revise_resets_the_gate_step_and_keeps_upstream_output() -> None:
    project = _project_at_gate()
    assert project.status is VideoProjectStatus.AWAITING_APPROVAL

    revised = project.approve_current_gate(
        decision="revise",
        rationale="change the hook",
        now=NOW,
    )

    assert revised.status is VideoProjectStatus.RUNNING
    assert revised.current_step_index == 1
    assert revised.revision == project.revision + 1
    assert revised.steps[0].status is VideoStepStatus.COMPLETED
    assert revised.steps[0].output == {"strategy": "done"}
    gate_step = revised.steps[1]
    assert gate_step.status is VideoStepStatus.PENDING
    assert gate_step.output is None
    assert gate_step.started_at is None
    assert gate_step.finished_at is None


@pytest.mark.parametrize("rationale", [None, "", "   "])
def test_revise_requires_a_rationale(rationale: str | None) -> None:
    with pytest.raises(InvalidVideoProjectTransition, match="revise requires a rationale"):
        _project_at_gate().approve_current_gate(
            decision="revise",
            rationale=rationale,
            now=NOW,
        )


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
