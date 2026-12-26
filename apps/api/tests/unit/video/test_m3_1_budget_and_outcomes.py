"""Unit tests enforcing M3-1 coordinator constraints on paid_submits vs credits.

Covers the 3 mandatory rules from the 2026-12-26 design gate approval:
1. Pre-acceptance rejection (not_accepted) refunds BOTH paid_submits/text_calls AND credits.
2. Post-acceptance terminal failure refunds credits ONLY — NEVER paid_submits.
3. Safety circuit breaker triggers (cost cap, budget cap, unpriced model, live-charge lock)
   NEVER refund paid_submits.
Also verifies Q1 (independent text_calls/credits), Q2 (TTS_AUDIO_TOO_LONG settles credits
without burning output unit caps), and TEXT_SUBMIT_UNRECONCILED freezing on unknown outcome.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from app.application.video_project_executor import (
    StepBlocked,
    StepExecutionFailed,
    VideoProjectStepExecutor,
)
from app.domain.video.budget import (
    BudgetLimits,
    ProjectUsage,
    detailed_budget_snapshot,
    usage_from_events,
)
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import VideoProject
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.text_provider import (
    TextGenerationRequest,
    TextGenerationResult,
    TextInputUnsupported,
    TextProviderUnavailable,
)
from app.ports.video_provider import (
    VideoContentRejected,
    VideoGenerationRequest,
    VideoSubmission,
    VideoTaskStatus,
)
from tests.unit.video.test_video_project_executor import (
    FakeAssembler,
    FakeIntake,
    FakeJournal,
    FakeProbe,
    FakeTextProvider,
    FakeTtsProvider,
    FakeVideoProvider,
)


class _TrackingJournal(FakeJournal):
    """Extends FakeJournal with M3-1 ledger callbacks to inspect exact accounting."""

    def __init__(self) -> None:
        super().__init__()
        self.text_attempted: set[tuple[object, str, str]] = set()
        self.failed_after_accept: list[dict[str, Any]] = []
        self.succeeded_attempts: list[dict[str, Any]] = []
        self.credits_reserved = 0
        self.credits_settled = 0
        self.credits_released = 0

    async def reserve_text_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        estimated_prompt_tokens: int,
        max_output_tokens: int,
        limits: BudgetLimits,
        lease_token: UUID | None = None,
    ) -> Any:
        from uuid import uuid4

        from app.domain.video.budget import BudgetExceeded, assert_budget
        from app.ports.video_project_journal import JournalSubmitBlocked, TextSubmitReservation

        if any(
            p == project_id and s == step_key and d == input_digest
            for p, s, d in self.text_attempted
        ):
            raise JournalSubmitBlocked("TEXT_SUBMIT_UNRECONCILED", "Unknown text outcome")
        try:
            assert_budget(limits, self.usage_value, submit=False, text_calls=1)
        except BudgetExceeded as exc:
            raise JournalSubmitBlocked(exc.code, str(exc)) from exc
        attempt_id = uuid4()
        self.attempt_states[attempt_id] = ("text", project_id, step_key, input_digest, "reserved")
        self.text_attempted.add((project_id, step_key, input_digest))
        self.credits_reserved += 10
        self.usage_value = self.usage_value.with_projection(submit=False, text_calls=1)
        return TextSubmitReservation(kind="proceed", attempt_id=attempt_id)

    async def mark_submit_rejected(
        self,
        attempt_id: object,
        *,
        project_id: object,
        step_key: str,
        operation: Any,
        error_code: str,
        error_detail: str,
    ) -> None:
        op, proj, step, input_digest, _ = self.attempt_states[attempt_id]
        self.attempt_states[attempt_id] = (op, proj, step, input_digest, "rejected")
        self.credits_released += 10
        if operation == "text":
            self.text_attempted.discard((project_id, step_key, input_digest or ""))
            self.usage_value = ProjectUsage(
                images=self.usage_value.images,
                video_seconds=self.usage_value.video_seconds,
                tts_characters=self.usage_value.tts_characters,
                paid_submits=self.usage_value.paid_submits,
                text_calls=max(0, self.usage_value.text_calls - 1),
            )
            self.rejected.append({"operation": "text", "error_code": error_code})
            return
        await super().mark_submit_rejected(
            attempt_id,
            project_id=project_id,
            step_key=step_key,
            operation=operation,
            error_code=error_code,
            error_detail=error_detail,
        )

    async def mark_submit_succeeded(
        self,
        attempt_id: UUID,
        *,
        actual_units: dict[str, Any] | None = None,
        resolution: str | None = None,
        usage_estimated: bool = False,
    ) -> dict[str, Any] | None:
        self.succeeded_attempts.append({"attempt_id": attempt_id, "units": actual_units})
        self.credits_settled += 5
        return {
            "price_card_version": "synthetic-2026-12-v1",
            "pricing_mode": "synthetic",
            "cost_basis": "synthetic_price_card",
            "currency": "CNY",
            "credits": 5,
            "estimated_cost": 0.1,
            "estimated_cost_cny": "0.100000",
            "cost_per_credit_cny": "0.020000",
            "cost_cap_breach_post_hoc": False,
            "usage_estimated": usage_estimated,
            "live_charge_applied": False,
        }

    async def mark_submit_failed_after_accept(
        self,
        attempt_id: UUID,
        *,
        error_code: str,
        error_detail: str,
        settle_instead_of_release: bool = False,
        actual_units: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        self.failed_after_accept.append(
            {
                "attempt_id": attempt_id,
                "error_code": error_code,
                "settle_instead_of_release": settle_instead_of_release,
            }
        )
        # NEVER refunds paid_submits/text_calls!
        if settle_instead_of_release:
            self.credits_settled += 5
            return {
                "price_card_version": "synthetic-2026-12-v1",
                "pricing_mode": "synthetic",
                "cost_basis": "synthetic_price_card",
                "currency": "CNY",
                "credits": 5,
                "estimated_cost": 0.1,
                "estimated_cost_cny": "0.100000",
                "cost_per_credit_cny": "0.020000",
                "cost_cap_breach_post_hoc": False,
                "usage_estimated": False,
                "live_charge_applied": False,
            }
        self.credits_released += 10
        return {
            "price_card_version": "synthetic-2026-12-v1",
            "pricing_mode": "synthetic",
            "cost_basis": "synthetic_price_card",
            "currency": "CNY",
            "credits": 0,
            "released_credits": 10,
            "estimated_cost": 0.0,
            "estimated_cost_cny": "0.000000",
            "cost_per_credit_cny": "0.020000",
            "cost_cap_breach_post_hoc": False,
            "usage_estimated": False,
            "live_charge_applied": False,
        }


class _RejectingVideoProvider(FakeVideoProvider):
    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        raise VideoContentRejected("Content moderation blocked request")


class _FailingAfterAcceptVideoProvider(FakeVideoProvider):
    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.FAILED,
            error_code="PROVIDER_RENDER_FAILED",
            error_message="Render failed after acceptance",
        )


class _ErrorTextProvider:
    provider_label = "tokenhub"

    def __init__(self, error: Exception) -> None:
        self._error = error

    async def generate(self, _request: TextGenerationRequest) -> TextGenerationResult:
        raise self._error


async def test_constraint_1_pre_acceptance_rejection_refunds_paid_submits_and_credits(
    tmp_path: Path,
) -> None:
    """Constraint #1: not_accepted refunds BOTH paid_submits counter and credits."""
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Rejected video",
        brief={"prompt": "test prompt"},
        now=datetime(2026, 12, 26, tzinfo=UTC),
    )
    video_step = next(step for step in project.steps if step.key is StepKey.SEEDANCE_CLIPS)
    journal = _TrackingJournal()
    executor = VideoProjectStepExecutor(
        text_provider=FakeTextProvider("{}"),
        video_provider=_RejectingVideoProvider(),
        intake=FakeIntake(),
        probe=FakeProbe(),
        assembler=FakeAssembler(),
        journal=journal,
        output_root=tmp_path,
        poll_interval_seconds=0.01,
        max_polls=2,
    )

    with pytest.raises(StepExecutionFailed) as exc:
        await executor.execute(project, video_step)
    assert exc.value.code == "VIDEO_CONTENT_REJECTED"
    assert journal.usage_value.paid_submits == 0
    assert len(journal.rejected) == 1

    # Event-stream projection matches: submit_attempted + submit_rejected(charged=False) => 0.
    usage = usage_from_events(
        [
            ("video.project.video_submit_attempted", {"operation": "video"}),
            (
                "video.project.submit_rejected",
                {"operation": "video", "charged": False},
            ),
        ]
    )
    assert usage.paid_submits == 0


async def test_constraint_2_post_acceptance_failure_releases_credits_only_not_paid_submits(
    tmp_path: Path,
) -> None:
    """Constraint #2: accepted then FAILED releases credits, NEVER refunds paid_submits."""
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Accepted then failed video",
        brief={"prompt": "test prompt"},
        now=datetime(2026, 12, 26, tzinfo=UTC),
    )
    video_step = next(step for step in project.steps if step.key is StepKey.SEEDANCE_CLIPS)
    journal = _TrackingJournal()
    executor = VideoProjectStepExecutor(
        text_provider=FakeTextProvider("{}"),
        video_provider=_FailingAfterAcceptVideoProvider(),
        intake=FakeIntake(),
        probe=FakeProbe(),
        assembler=FakeAssembler(),
        journal=journal,
        output_root=tmp_path,
        poll_interval_seconds=0.01,
        max_polls=2,
    )

    with pytest.raises(StepExecutionFailed):
        await executor.execute(project, video_step)

    assert len(journal.failed_after_accept) == 1
    assert journal.failed_after_accept[0]["settle_instead_of_release"] is False
    assert journal.credits_released == 10
    assert journal.usage_value.paid_submits == 1  # NOT refunded!
    assert journal.usage_value.video_seconds == 0.0  # Output cap NOT burned!


def test_constraint_3_safety_circuit_breaker_never_refunds_paid_submits() -> None:
    """Constraint #3: safety circuit breaker events NEVER decrement paid_submits."""
    events = [
        ("video.project.video_submit_attempted", {"operation": "video"}),
        ("video.project.text_submit_attempted", {"operation": "text"}),
        # Simulate safety circuit breakers / budget blocks / cost cap breaches.
        ("video.project.step_blocked", {"error_code": "COST_CAP_EXCEEDED"}),
        ("video.project.step_blocked", {"error_code": "BUDGET_PAID_SUBMIT_LIMIT"}),
        ("video.project.step_blocked", {"error_code": "PRICE_CARD_MODEL_UNPRICED"}),
        ("video.project.step_blocked", {"error_code": "LIVE_CHARGE_LOCKED"}),
        # Even if a provider_completed carries status=failed, paid_submits stays 1.
        (
            "video.project.provider_completed",
            {
                "operation": "video",
                "status": "failed",
                "error_code": "COST_CAP_EXCEEDED",
                "units": {"seconds": 10},
            },
        ),
    ]
    usage = usage_from_events(events)
    assert usage.paid_submits == 1
    assert usage.text_calls == 1
    assert usage.video_seconds == 0.0


async def test_q2_tts_audio_too_long_settles_credits_without_burning_output_cap(
    tmp_path: Path,
) -> None:
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="TTS too long",
        brief={
            "product_name": "Bottle",
            "selling_points": ["Compact"],
            "usage_scene": "Travel",
            "tone": "Clear",
            "voiceover": "This is a synthetic voiceover line for testing.",
            "voice_id": "voice-1",
            "duration_seconds": 2.0,
        },
        now=datetime(2026, 12, 26, tzinfo=UTC),
    )
    tts_step = next(step for step in project.steps if step.key is StepKey.TTS_AUDIO)
    journal = _TrackingJournal()
    executor = VideoProjectStepExecutor(
        text_provider=FakeTextProvider("{}"),
        video_provider=FakeVideoProvider(),
        tts_provider=FakeTtsProvider(duration_seconds=9.5),
        default_voice_id="voice-1",
        intake=FakeIntake(),
        probe=FakeProbe(),
        assembler=FakeAssembler(),
        journal=journal,
        output_root=tmp_path,
    )

    with pytest.raises(StepExecutionFailed) as exc:
        await executor.execute(project, tts_step)

    assert exc.value.code == "TTS_AUDIO_TOO_LONG"
    assert len(journal.failed_after_accept) == 1
    assert journal.failed_after_accept[0]["settle_instead_of_release"] is True
    assert journal.credits_settled == 5
    assert journal.usage_value.paid_submits == 1  # NOT refunded!
    assert journal.provider_completed[-1]["status"] == "failed"


async def test_text_unknown_outcome_freezes_and_not_accepted_refunds(tmp_path: Path) -> None:
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Text errors",
        brief={"prompt": "test prompt"},
        now=datetime(2026, 12, 26, tzinfo=UTC),
    )
    step = project.current_step
    assert step is not None

    # 1. Pre-acceptance 400 -> refunds text_calls and credits.
    j_reject = _TrackingJournal()
    exec_reject = VideoProjectStepExecutor(
        text_provider=_ErrorTextProvider(TextInputUnsupported("bad input")),
        video_provider=FakeVideoProvider(),
        intake=FakeIntake(),
        probe=FakeProbe(),
        assembler=FakeAssembler(),
        journal=j_reject,
        output_root=tmp_path,
    )
    with pytest.raises(StepExecutionFailed):
        await exec_reject.execute(project, step)
    assert j_reject.usage_value.text_calls == 0
    assert j_reject.credits_released == 10

    # 2. Unknown timeout -> freezes as TEXT_SUBMIT_UNRECONCILED, keeps reservation.
    j_unknown = _TrackingJournal()
    exec_unknown = VideoProjectStepExecutor(
        text_provider=_ErrorTextProvider(TextProviderUnavailable("timeout")),
        video_provider=FakeVideoProvider(),
        intake=FakeIntake(),
        probe=FakeProbe(),
        assembler=FakeAssembler(),
        journal=j_unknown,
        output_root=tmp_path,
    )
    with pytest.raises(StepBlocked) as exc:
        await exec_unknown.execute(project, step)
    assert exc.value.code == "TEXT_SUBMIT_UNRECONCILED"
    assert j_unknown.usage_value.text_calls == 1
    assert j_unknown.credits_released == 0


def test_detailed_budget_snapshot_reports_exact_exceeded_dimensions() -> None:
    snap = detailed_budget_snapshot(
        BudgetLimits(max_images=2, max_paid_submits=0, max_text_calls=20, max_credits=500),
        ProjectUsage(images=2, video_seconds=5.0, tts_characters=10, paid_submits=0, text_calls=3),
        credits_reserved=10,
        credits_settled=40,
    )
    assert snap["exhausted"] is True
    assert snap["exceeded_dimensions"] == ["images", "paid_submits"]
    assert snap["usage"]["credits"] == 50
    assert snap["remaining"]["credits"] == 450.0
