from datetime import datetime
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel, Field

from app.application.video_project_reviews import VideoProjectReview
from app.domain.video.review import ReviewCheck, ReviewFacts


class ReviewCheckOutput(BaseModel):
    key: str
    label: str
    status: str
    observed: Any
    threshold: Any
    detail: str


class ReviewFactsOutput(BaseModel):
    target_duration_seconds: float
    duration_seconds: float | None
    has_audio: bool | None
    has_subtitles: bool
    subtitle_cue_count: int
    audio_truncated: bool
    quality_available: bool
    mean_volume_db: float | None
    max_volume_db: float | None
    silence_seconds: float | None
    black_seconds: float | None
    failed_steps: int
    receipt_count: int
    receipts_redacted: bool
    artifact_present: bool
    artifact_sha256_matches: bool
    fact_binding_mode: str = "legacy_unbound"
    fact_traceability_valid: bool | None = None
    fact_claim_count: int = 0


class VideoProjectReviewOutput(BaseModel):
    project_id: UUID
    scene_key: str
    verdict: Literal["pass", "warn", "fail"]
    checks: list[ReviewCheckOutput]
    facts: ReviewFactsOutput
    human_review: dict[str, Any] | None
    artifact_present: bool
    subtitle_present: bool
    fact_snapshot_id: UUID | None = None
    fact_binding_mode: Literal["bound", "exempt", "legacy_unbound"] = "legacy_unbound"
    fact_traceability: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class VideoProjectReviewInput(BaseModel):
    # Kept optional for client compatibility; server always derives reviewer from AccountContext.
    reviewer: str | None = Field(default=None, max_length=100)
    decision: Literal["pass", "revise", "reject"]
    notes: str | None = Field(default=None, max_length=2000)


def _check_output(check: ReviewCheck) -> ReviewCheckOutput:
    return ReviewCheckOutput(
        key=check.key,
        label=check.label,
        status=check.status,
        observed=check.observed,
        threshold=check.threshold,
        detail=check.detail,
    )


def _facts_output(facts: ReviewFacts) -> ReviewFactsOutput:
    return ReviewFactsOutput(
        target_duration_seconds=facts.target_duration_seconds,
        duration_seconds=facts.duration_seconds,
        has_audio=facts.has_audio,
        has_subtitles=facts.has_subtitles,
        subtitle_cue_count=facts.subtitle_cue_count,
        audio_truncated=facts.audio_truncated,
        quality_available=facts.quality_available,
        mean_volume_db=facts.mean_volume_db,
        max_volume_db=facts.max_volume_db,
        silence_seconds=facts.silence_seconds,
        black_seconds=facts.black_seconds,
        failed_steps=facts.failed_steps,
        receipt_count=facts.receipt_count,
        receipts_redacted=facts.receipts_redacted,
        artifact_present=facts.artifact_present,
        artifact_sha256_matches=facts.artifact_sha256_matches,
        fact_binding_mode=facts.fact_binding_mode,
        fact_traceability_valid=facts.fact_traceability_valid,
        fact_claim_count=facts.fact_claim_count,
    )


def video_project_review_output(
    review: VideoProjectReview,
) -> VideoProjectReviewOutput:
    return VideoProjectReviewOutput(
        project_id=review.project_id,
        scene_key=review.scene_key,
        verdict=cast(Literal["pass", "warn", "fail"], review.verdict),
        checks=[_check_output(check) for check in review.checks],
        facts=_facts_output(review.facts),
        human_review=review.human_review,
        artifact_present=review.artifact_present,
        subtitle_present=review.subtitle_present,
        fact_snapshot_id=review.fact_snapshot_id,
        fact_binding_mode=cast(
            Literal["bound", "exempt", "legacy_unbound"], review.fact_binding_mode
        ),
        fact_traceability=review.fact_traceability or {},
        created_at=review.created_at,
    )
