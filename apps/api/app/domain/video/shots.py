"""Domain model and pure helpers for unified shots, versions, transitions, and projections."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID, uuid5

from app.domain.scripts.validation import (
    VOICEOVER_BREATH_MARGIN_SECONDS,
    estimate_spoken_duration_seconds,
)
from app.domain.video.budget import MAX_SHOTS_BY_TARGET_DURATION
from app.domain.video.projects import VideoProject, VideoProjectStatus, VideoStepStatus
from app.domain.video.scenes import GateKey, StepKey

MIN_SHOT_DURATION_SECONDS = 1
MAX_SHOT_DURATION_SECONDS = 15
ALLOWED_TARGET_DURATIONS: frozenset[int] = frozenset(MAX_SHOTS_BY_TARGET_DURATION.keys())
DEFAULT_TRANSITION_DURATION_SECONDS = 0.5
MIN_TRANSITION_DURATION_SECONDS = 0.2
MAX_TRANSITION_DURATION_SECONDS = 1.0
MAX_CONCURRENT_ACTIVE_SHOTS_PER_PROJECT = 3
LEGACY_SINGLE_CLIP_SHOT_NAMESPACE = UUID("8b7d4d6b-6f94-4d6e-9f5b-6e6a1d9b7b01")

_CJK_CHAR_RE = re.compile(r"[\u3400-\u9fff]")
_LATIN_WORD_RE = re.compile(r"\b[\w'-]+\b")


class ShotStatus(StrEnum):
    PENDING = "pending"
    QUEUED = "queued"
    GENERATING = "generating"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RECONCILING = "reconciling"
    BLOCKED = "blocked"


class TransitionType(StrEnum):
    NONE = "none"
    FADE = "fade"
    DISSOLVE = "dissolve"
    WIPE_LEFT = "wipe_left"
    SLIDE_LEFT = "slide_left"


class ShotKind(StrEnum):
    STANDARD_GEN = "standard_gen"
    AVATAR_TALKING_HEAD = "avatar_talking_head"
    PRODUCT_HOLDING_LIVE = "product_holding_live"


class StudioProjectStatus(StrEnum):
    DRAFT = "draft"
    RUNNING = "running"
    AWAITING_GATE = "awaiting_gate"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RECONCILING = "reconciling"
    BLOCKED = "blocked"


class ShotDomainError(Exception):
    code: str = "SHOT_DOMAIN_ERROR"


class StoryboardNotApprovedError(ShotDomainError):
    code = "STORYBOARD_NOT_APPROVED"


class StoryboardStaleError(ShotDomainError):
    code = "STORYBOARD_STALE"


class StoryboardBindingMismatchError(ShotDomainError):
    code = "STORYBOARD_BINDING_MISMATCH"


class ShotNotFoundError(ShotDomainError):
    code = "SHOT_NOT_FOUND"


class ShotLimitExceededError(ShotDomainError):
    code = "SHOT_LIMIT_EXCEEDED"


class ShotDurationInvalidError(ShotDomainError):
    code = "SHOT_DURATION_INVALID"


class ShotDurationSumMismatchError(ShotDomainError):
    code = "SHOT_DURATION_SUM_MISMATCH"


class ShotOrderInvalidError(ShotDomainError):
    code = "SHOT_ORDER_INVALID"


class ShotSubmitActiveError(ShotDomainError):
    code = "SHOT_SUBMIT_ACTIVE"


class ShotReconcileRequiredError(ShotDomainError):
    code = "SHOT_RECONCILE_REQUIRED"


class ShotConcurrencyLimitError(ShotDomainError):
    code = "SHOT_CONCURRENCY_LIMIT_REACHED"


class ShotsIncompleteError(ShotDomainError):
    code = "SHOTS_INCOMPLETE"


class LegacyProjectReadOnlyError(ShotDomainError):
    code = "LEGACY_PROJECT_READ_ONLY"


class FactNotConfirmedError(ShotDomainError):
    code = "FACT_NOT_CONFIRMED"


class FactBindingInvalidError(ShotDomainError):
    code = "FACT_BINDING_INVALID"


class VoiceoverTooLongError(ShotDomainError):
    code = "VOICEOVER_TOO_LONG"


class ShotBudgetPreflightExceededError(ShotDomainError):
    code = "SHOT_PROVIDER_DURATION_EXCEEDS_CAP"


@dataclass(frozen=True, slots=True)
class VideoShot:
    id: UUID
    project_id: UUID
    position: int
    visual_prompt: str
    voiceover_text: str
    caption_text: str
    duration_seconds: int
    transition_type: TransitionType
    transition_duration_seconds: float
    bound_fact_ids: tuple[UUID, ...]
    status: ShotStatus
    current_version_id: UUID | None
    current_version_number: int
    invalidated_downstream: bool
    created_at: datetime
    updated_at: datetime
    source_storyboard_shot_index: int | None = None
    archived_at: datetime | None = None
    keyframe_storage_path: str | None = None
    clip_storage_path: str | None = None
    tts_storage_path: str | None = None
    credits_settled: int = 0
    is_legacy_single_clip: bool = False
    shot_kind: ShotKind = ShotKind.STANDARD_GEN
    avatar_asset_id: UUID | None = None
    avatar_owner_scope: str | None = None
    voice_asset_id: UUID | None = None
    voice_owner_scope: str | None = None
    locale: str = "zh-CN"
    target_region: str | None = None
    lip_sync_enabled: bool = False


@dataclass(frozen=True, slots=True)
class VideoShotVersion:
    id: UUID
    shot_id: UUID
    project_id: UUID
    version_number: int
    status: ShotStatus
    prompt_snapshot: str
    voiceover_snapshot: str
    caption_snapshot: str
    duration_seconds: int
    requested_provider_duration_seconds: int | None
    bound_fact_ids_snapshot: tuple[UUID, ...]
    model: str | None
    resolution: str | None
    aspect_ratio: str | None
    seed: int | None
    consistency_mode: str
    degraded_fields: tuple[str, ...]
    input_digest: str
    idempotency_key: str
    keyframe_storage_path: str | None
    keyframe_sha256: str | None
    clip_storage_path: str | None
    clip_sha256: str | None
    clip_duration_seconds: float | None
    tts_storage_path: str | None
    tts_sha256: str | None
    tts_duration_seconds: float | None
    credits_reserved: int
    credits_settled: int
    credits_released: int
    error_code: str | None
    error_detail: str | None
    regenerate_reason: str | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None = None
    shared_artifact_id: UUID | None = None
    is_shared_consumer: bool = False
    crop_anchor: str | None = None
    shot_kind: ShotKind = ShotKind.STANDARD_GEN
    avatar_asset_id: UUID | None = None
    avatar_owner_scope: str | None = None
    voice_asset_id: UUID | None = None
    voice_owner_scope: str | None = None
    locale: str = "zh-CN"
    target_region: str | None = None
    lip_sync_enabled: bool = False
    lip_sync_storage_path: str | None = None
    lip_sync_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class ShotTimelineWindow:
    shot_id: UUID
    position: int
    start_seconds: float
    end_seconds: float
    logical_duration_seconds: float
    prepared_duration_seconds: float
    incoming_overlap_seconds: float
    outgoing_overlap_seconds: float
    transition_out: TransitionType
    transition_out_duration_seconds: float


def legacy_single_clip_shot_id(project_id: UUID) -> UUID:
    """Deterministic virtual shot UUID for historical single-clip projects."""
    return uuid5(LEGACY_SINGLE_CLIP_SHOT_NAMESPACE, str(project_id))


def max_shots_for_target_duration(target_duration_seconds: int) -> int:
    if target_duration_seconds not in MAX_SHOTS_BY_TARGET_DURATION:
        raise ShotDurationInvalidError(
            f"target_duration_seconds must be one of {sorted(ALLOWED_TARGET_DURATIONS)}."
        )
    return MAX_SHOTS_BY_TARGET_DURATION[target_duration_seconds]


def validate_shot_duration(duration_seconds: int) -> int:
    if (
        isinstance(duration_seconds, bool)
        or not isinstance(duration_seconds, int)
        or not (MIN_SHOT_DURATION_SECONDS <= duration_seconds <= MAX_SHOT_DURATION_SECONDS)
    ):
        raise ShotDurationInvalidError(
            f"Shot duration must be an integer between {MIN_SHOT_DURATION_SECONDS} "
            f"and {MAX_SHOT_DURATION_SECONDS} seconds."
        )
    return duration_seconds


def validate_transition_duration(
    transition_type: TransitionType,
    duration_seconds: float,
    *,
    left_shot_seconds: int | None = None,
    right_shot_seconds: int | None = None,
) -> float:
    if transition_type is TransitionType.NONE:
        return 0.0
    if (
        duration_seconds < MIN_TRANSITION_DURATION_SECONDS
        or duration_seconds > MAX_TRANSITION_DURATION_SECONDS
    ):
        raise ShotDurationInvalidError(
            f"Transition duration must be between {MIN_TRANSITION_DURATION_SECONDS} "
            f"and {MAX_TRANSITION_DURATION_SECONDS} seconds."
        )
    if left_shot_seconds is not None and duration_seconds >= left_shot_seconds / 2:
        raise ShotDurationInvalidError(
            f"Transition duration {duration_seconds:.2f}s must be strictly less than "
            f"half of left shot duration ({left_shot_seconds}s)."
        )
    if right_shot_seconds is not None and duration_seconds >= right_shot_seconds / 2:
        raise ShotDurationInvalidError(
            f"Transition duration {duration_seconds:.2f}s must be strictly less than "
            f"half of right shot duration ({right_shot_seconds}s)."
        )
    return round(float(duration_seconds), 2)


def estimate_voiceover_duration_seconds(
    text: str,
    *,
    language: str | None = None,
    speed: float = 1.0,
) -> float:
    """Zero-cost reading duration estimate for pre-TTS validation."""
    return estimate_spoken_duration_seconds(text, language=language, speed=speed)


def validate_shot_voiceover_duration(
    text: str,
    *,
    duration_seconds: int,
    language: str | None = None,
    speed: float = 1.0,
    strict_budget: bool = False,
) -> float:
    """Reject over-budget voiceover lines before incurring paid TTS.

    Defaults to the legacy ``duration * 1.25 + 0.5`` ceiling so historical v1
    15s patterns (e.g., 2s opening shot with an 8-char Chinese claim) never
    regress. Callers with ``voiceover_mode="embedded_claim"`` (v2) pass
    ``strict_budget=True`` to enforce the ``duration - 0.25s`` breath margin.
    """
    estimated = estimate_voiceover_duration_seconds(text, language=language, speed=speed)
    if strict_budget:
        if not text.strip():
            return 0.0
        ceiling = max(0.0, float(duration_seconds) - VOICEOVER_BREATH_MARGIN_SECONDS)
        if estimated > ceiling + 1e-9:
            raise VoiceoverTooLongError(
                f"Estimated voiceover duration ({estimated:.2f}s) exceeds shot duration "
                f"budget ({duration_seconds}s, allowed ceiling {ceiling:.2f}s)."
            )
        return estimated

    ceiling = duration_seconds * 1.25 + 0.5
    if estimated > ceiling:
        raise VoiceoverTooLongError(
            f"Estimated voiceover duration ({estimated:.2f}s) exceeds shot duration "
            f"budget ({duration_seconds}s, allowed ceiling {ceiling:.2f}s)."
        )
    return estimated


def compute_multishot_timeline(
    shots: Sequence[VideoShot],
    *,
    target_duration_seconds: int | None = None,
    default_transition_override: TransitionType | None = None,
    default_transition_duration_seconds: float | None = None,
) -> tuple[ShotTimelineWindow, ...]:
    """Validate total duration and compute xfade-compensated clip lengths + SRT windows."""
    if not shots:
        raise ShotsIncompleteError("At least one shot is required to assemble a video.")
    ordered = sorted(shots, key=lambda item: item.position)
    total_logical = sum(item.duration_seconds for item in ordered)
    if target_duration_seconds is not None and total_logical != target_duration_seconds:
        raise ShotDurationSumMismatchError(
            f"Sum of shot durations ({total_logical}s) must equal "
            f"target_duration_seconds ({target_duration_seconds}s)."
        )

    overlaps: list[float] = []
    out_types: list[TransitionType] = []
    for idx in range(len(ordered) - 1):
        left = ordered[idx]
        right = ordered[idx + 1]
        t_type = (
            default_transition_override
            if default_transition_override is not None
            else left.transition_type
        )
        raw_dur = (
            default_transition_duration_seconds
            if default_transition_duration_seconds is not None
            else left.transition_duration_seconds
        )
        if t_type is TransitionType.NONE:
            overlaps.append(0.0)
            out_types.append(TransitionType.NONE)
        else:
            clamped = validate_transition_duration(
                t_type,
                raw_dur if raw_dur > 0 else DEFAULT_TRANSITION_DURATION_SECONDS,
                left_shot_seconds=left.duration_seconds,
                right_shot_seconds=right.duration_seconds,
            )
            overlaps.append(clamped)
            out_types.append(t_type)

    windows: list[ShotTimelineWindow] = []
    cursor = 0.0
    for idx, shot in enumerate(ordered):
        in_overlap = overlaps[idx - 1] if idx > 0 else 0.0
        out_overlap = overlaps[idx] if idx < len(ordered) - 1 else 0.0
        t_out = out_types[idx] if idx < len(ordered) - 1 else TransitionType.NONE
        logical = float(shot.duration_seconds)
        prepared = logical + 0.5 * (in_overlap + out_overlap)
        windows.append(
            ShotTimelineWindow(
                shot_id=shot.id,
                position=shot.position,
                start_seconds=round(cursor, 3),
                end_seconds=round(cursor + logical, 3),
                logical_duration_seconds=logical,
                prepared_duration_seconds=round(prepared, 3),
                incoming_overlap_seconds=in_overlap,
                outgoing_overlap_seconds=out_overlap,
                transition_out=t_out,
                transition_out_duration_seconds=out_overlap,
            )
        )
        cursor += logical
    return tuple(windows)


def studio_gate_key(gate: GateKey) -> Literal["script", "keyframes", "clips", "final"]:
    mapping: dict[GateKey, Literal["script", "keyframes", "clips", "final"]] = {
        GateKey.SCRIPT: "script",
        GateKey.KEYFRAME: "keyframes",
        GateKey.CLIP: "clips",
        GateKey.FINAL: "final",
    }
    return mapping[gate]


def derive_studio_project_status(
    project: VideoProject,
    shots: Sequence[VideoShot] = (),
    *,
    has_unreconciled: bool = False,
    blocked_error_code: str | None = None,
    has_queued_shots: bool = False,
) -> StudioProjectStatus:
    """Project internal 5-state VideoProjectStatus + shots/cancel onto Studio 8 states."""
    if project.cancelled_at is not None:
        return StudioProjectStatus.CANCELLED
    active_shots = [s for s in shots if s.archived_at is None]
    if any(s.status is ShotStatus.GENERATING for s in active_shots):
        return StudioProjectStatus.RUNNING
    if has_unreconciled or any(s.status is ShotStatus.RECONCILING for s in active_shots):
        return StudioProjectStatus.RECONCILING
    if any(s.status is ShotStatus.FAILED for s in active_shots):
        return StudioProjectStatus.FAILED
    if blocked_error_code is not None and any(s.status is ShotStatus.PENDING for s in active_shots):
        return StudioProjectStatus.BLOCKED
    if has_queued_shots or any(s.status is ShotStatus.QUEUED for s in active_shots):
        return StudioProjectStatus.RUNNING
    if project.status is VideoProjectStatus.AWAITING_APPROVAL:
        return StudioProjectStatus.AWAITING_GATE
    if project.status is VideoProjectStatus.COMPLETED:
        return StudioProjectStatus.COMPLETED
    if project.status is VideoProjectStatus.FAILED:
        return StudioProjectStatus.FAILED
    if project.status is VideoProjectStatus.RUNNING:
        return StudioProjectStatus.RUNNING
    return StudioProjectStatus.DRAFT


def shot_version_idempotency_key(
    project_id: UUID,
    step_key: str,
    shot_id: UUID,
    version_number: int,
    input_digest: str,
) -> str:
    """48-char lowercase hex idempotency key unique per shot version and input digest."""
    raw = f"{project_id}:{step_key}:{shot_id}:v{version_number}:{input_digest}".encode()
    return hashlib.sha256(raw).hexdigest()[:48]


def project_legacy_single_clip_shot(project: VideoProject) -> VideoShot | None:
    """Synthesize a read-only virtual shot for a historical single-clip project."""
    clip_data: dict[str, object] | None = None
    for step in reversed(project.steps):
        if step.key is StepKey.SEEDANCE_CLIPS and isinstance(step.output, dict):
            data = step.output.get("data")
            if isinstance(data, dict) and isinstance(data.get("storage_path"), str):
                clip_data = data
                break
    if clip_data is None:
        return None
    raw_duration = clip_data.get("duration_seconds")
    duration = 5
    if isinstance(raw_duration, (int, float)) and not isinstance(raw_duration, bool):
        duration = max(MIN_SHOT_DURATION_SECONDS, min(MAX_SHOT_DURATION_SECONDS, round(raw_duration)))
    keyframe_path: str | None = None
    for step in reversed(project.steps):
        if step.key is StepKey.KEYFRAME_IMAGES and isinstance(step.output, dict):
            data = step.output.get("data")
            images = data.get("images") if isinstance(data, dict) else None
            if isinstance(images, list) and images and isinstance(images[0], dict):
                candidate = images[0].get("storage_path")
                if isinstance(candidate, str):
                    keyframe_path = candidate
                    break
    prompt = str(clip_data.get("prompt") or project.title or "")
    status = ShotStatus.SUCCEEDED
    for step in project.steps:
        if step.key is StepKey.SEEDANCE_CLIPS and step.status is VideoStepStatus.FAILED:
            status = ShotStatus.FAILED
            break
    return VideoShot(
        id=legacy_single_clip_shot_id(project.id),
        project_id=project.id,
        position=1,
        visual_prompt=prompt,
        voiceover_text=str(project.brief.get("voiceover") or ""),
        caption_text="",
        duration_seconds=duration,
        transition_type=TransitionType.NONE,
        transition_duration_seconds=0.0,
        bound_fact_ids=project.selected_fact_ids,
        status=status,
        current_version_id=None,
        current_version_number=1,
        invalidated_downstream=False,
        created_at=project.created_at,
        updated_at=project.updated_at,
        keyframe_storage_path=keyframe_path,
        clip_storage_path=str(clip_data["storage_path"]),
        credits_settled=0,
        is_legacy_single_clip=True,
    )
