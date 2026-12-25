from dataclasses import replace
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
            "motion_video_url": "https://example.com/motion.mp4",
        },
    )

    assert project.scene is SceneKey.S3_INFLUENCER_REMIX


def test_create_s3_requires_motion_video_url_for_motion_control_model() -> None:
    with pytest.raises(SceneBriefInvalid) as exc_info:
        VideoProject.create(
            scene=SceneKey.S3_INFLUENCER_REMIX,
            title="Remix missing motion",
            brief={
                "product_to_feature": "Bottle warmer",
                "influencer_name": "Creator",
                "product_url": "https://example.com/bottle-warmer",
                "cta_text": "Shop the warmer",
            },
        )

    assert exc_info.value.code == "MOTION_INPUT_REQUIRED"
    assert exc_info.value.missing == ("motion_video_url",)


def test_create_s3_allows_missing_motion_video_when_primary_model_does_not_require_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.domain.video import contracts

    monkeypatch.setattr(contracts, "scene_requires_motion_video", lambda _scene: False)
    monkeypatch.setattr(
        "app.domain.video.projects.scene_requires_motion_video",
        lambda _scene: False,
    )

    project = VideoProject.create(
        scene=SceneKey.S3_INFLUENCER_REMIX,
        title="Remix non-motion model",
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


def test_retry_failed_step_after_gate_rejection_points_to_archive_duplicate() -> None:
    rejected = _project_at_gate().approve_current_gate(
        decision="rejected",
        rationale="off brand",
        now=NOW,
    )
    assert rejected.status is VideoProjectStatus.FAILED
    assert rejected.is_gate_rejected is True

    with pytest.raises(InvalidVideoProjectTransition) as exc_info:
        rejected.retry_failed_step(now=NOW)

    message = str(exc_info.value).lower()
    assert "archived" in message
    assert "duplicate" in message
    assert "revise" not in message


def test_revise_preserves_upstream_and_clears_current_and_downstream_outputs() -> None:
    project = _project_at_gate()
    stale_downstream = replace(
        project.steps[2],
        status=VideoStepStatus.COMPLETED,
        output={"compliance": "stale"},
        started_at=NOW,
        finished_at=NOW,
    )
    steps = list(project.steps)
    steps[2] = stale_downstream
    project = replace(project, steps=tuple(steps))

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
    downstream = revised.steps[2]
    assert downstream.status is VideoStepStatus.PENDING
    assert downstream.output is None
    assert downstream.error_code is None
    assert downstream.error_message is None
    assert downstream.started_at is None
    assert downstream.finished_at is None


def _state_fixture(state_name: str) -> VideoProject:
    base = _project()
    if state_name == "draft":
        return base
    if state_name == "running_pending":
        return base.start_current_step(now=NOW).complete_current_step({"strategy": "ok"}, now=NOW)
    if state_name == "running_active":
        return base.start_current_step(now=NOW)
    if state_name == "awaiting_approval":
        return _project_at_gate()
    if state_name == "failed_step":
        return _failed_project()
    if state_name == "gate_rejected_terminal":
        return _project_at_gate().approve_current_gate(
            decision="rejected",
            rationale="do not ship",
            now=NOW,
        )
    if state_name == "completed":
        current = base
        while current.status is not VideoProjectStatus.COMPLETED:
            if current.status in {VideoProjectStatus.DRAFT, VideoProjectStatus.RUNNING}:
                current = current.start_current_step(now=NOW)
                current = current.complete_current_step({"ok": True}, now=NOW)
            elif current.status is VideoProjectStatus.AWAITING_APPROVAL:
                current = current.approve_current_gate(decision="approved", now=NOW)
        return current
    raise AssertionError(f"unknown state fixture: {state_name}")


_ALL_STATES = (
    "draft",
    "running_pending",
    "running_active",
    "awaiting_approval",
    "failed_step",
    "gate_rejected_terminal",
    "completed",
)

_ALL_ACTIONS = (
    "start_current_step",
    "complete_current_step",
    "fail_current_step",
    "skip_current_step",
    "retry_failed_step",
    "approve_approved",
    "approve_revise",
    "approve_rejected",
    "update_brief",
    "duplicate",
)

_LEGAL_TRANSITIONS: dict[tuple[str, str], VideoProjectStatus] = {
    ("draft", "start_current_step"): VideoProjectStatus.RUNNING,
    ("draft", "skip_current_step"): VideoProjectStatus.RUNNING,
    ("draft", "update_brief"): VideoProjectStatus.DRAFT,
    ("draft", "duplicate"): VideoProjectStatus.DRAFT,
    ("running_pending", "start_current_step"): VideoProjectStatus.RUNNING,
    ("running_pending", "skip_current_step"): VideoProjectStatus.RUNNING,
    ("running_pending", "update_brief"): VideoProjectStatus.RUNNING,
    ("running_pending", "duplicate"): VideoProjectStatus.DRAFT,
    ("running_active", "complete_current_step"): VideoProjectStatus.RUNNING,
    ("running_active", "fail_current_step"): VideoProjectStatus.FAILED,
    ("running_active", "skip_current_step"): VideoProjectStatus.RUNNING,
    ("running_active", "duplicate"): VideoProjectStatus.DRAFT,
    ("awaiting_approval", "approve_approved"): VideoProjectStatus.RUNNING,
    ("awaiting_approval", "approve_revise"): VideoProjectStatus.RUNNING,
    ("awaiting_approval", "approve_rejected"): VideoProjectStatus.FAILED,
    ("awaiting_approval", "duplicate"): VideoProjectStatus.DRAFT,
    ("failed_step", "retry_failed_step"): VideoProjectStatus.RUNNING,
    ("failed_step", "duplicate"): VideoProjectStatus.DRAFT,
    ("gate_rejected_terminal", "duplicate"): VideoProjectStatus.DRAFT,
    ("completed", "duplicate"): VideoProjectStatus.DRAFT,
}


def _invoke_action(project: VideoProject, action: str) -> VideoProject:
    if action == "start_current_step":
        return project.start_current_step(now=NOW)
    if action == "complete_current_step":
        return project.complete_current_step({"done": True}, now=NOW)
    if action == "fail_current_step":
        return project.fail_current_step(
            error_code="PROVIDER_ERROR",
            error_message="boom",
            now=NOW,
        )
    if action == "skip_current_step":
        return project.skip_current_step("skip reason", now=NOW)
    if action == "retry_failed_step":
        return project.retry_failed_step(now=NOW)
    if action == "approve_approved":
        return project.approve_current_gate(decision="approved", now=NOW)
    if action == "approve_revise":
        return project.approve_current_gate(
            decision="revise",
            rationale="rework hook",
            now=NOW,
        )
    if action == "approve_rejected":
        return project.approve_current_gate(
            decision="rejected",
            rationale="archive",
            now=NOW,
        )
    if action == "update_brief":
        return project.update_brief({"prompt": "updated direction"}, title="Updated title", now=NOW)
    if action == "duplicate":
        return project.duplicate(now=NOW)
    raise AssertionError(f"unknown action: {action}")


@pytest.mark.parametrize("state_name", _ALL_STATES)
@pytest.mark.parametrize("action", _ALL_ACTIONS)
def test_video_project_transition_matrix(state_name: str, action: str) -> None:
    project = _state_fixture(state_name)
    expected_status = _LEGAL_TRANSITIONS.get((state_name, action))

    if expected_status is None:
        with pytest.raises(InvalidVideoProjectTransition):
            _invoke_action(project, action)
        return

    updated = _invoke_action(project, action)
    assert updated.status is expected_status
    if action == "duplicate":
        assert updated.id != project.id
        assert updated.revision == 1
        assert updated.current_step_index == 0
        assert all(step.status is VideoStepStatus.PENDING for step in updated.steps)
        assert updated.brief == project.brief
    elif action == "approve_rejected":
        assert updated.is_gate_rejected is True
    elif action == "update_brief":
        assert updated.brief["prompt"] == "updated direction"
        assert updated.title == "Updated title"
        assert updated.revision == project.revision + 1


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
