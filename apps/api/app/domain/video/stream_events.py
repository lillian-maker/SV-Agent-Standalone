"""Typed, seller-safe stream event builders matching docs/product/studio/event-stream-contract.md."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

EVENT_PROJECT_CREATED = "project.created"
EVENT_GATE_AWAITING_DECISION = "gate.awaiting_decision"
EVENT_GATE_DECIDED = "gate.decided"
EVENT_SHOT_UPDATED = "shot.updated"
EVENT_SHOT_QUEUED = "shot.queued"
EVENT_SHOT_GENERATION_STARTED = "shot.generation_started"
EVENT_SHOT_PROGRESS = "shot.progress"
EVENT_SHOT_SUCCEEDED = "shot.succeeded"
EVENT_SHOT_FAILED = "shot.failed"
EVENT_SHOT_REGENERATING = "shot.regenerating"
EVENT_SHOT_RECONCILE_REQUIRED = "shot.reconcile_required"
EVENT_SHOT_CANCELLED = "shot.cancelled"
EVENT_ASSEMBLY_STARTED = "assembly.started"
EVENT_ASSEMBLY_SUCCEEDED = "assembly.succeeded"
EVENT_ASSEMBLY_FAILED = "assembly.failed"
EVENT_REVIEW_COMPLETED = "review.completed"
EVENT_PROJECT_COMPLETED = "project.completed"
EVENT_PROJECT_CANCELLED = "project.cancelled"

ALL_STREAM_EVENT_TYPES: frozenset[str] = frozenset(
    {
        EVENT_PROJECT_CREATED,
        EVENT_GATE_AWAITING_DECISION,
        EVENT_GATE_DECIDED,
        EVENT_SHOT_UPDATED,
        EVENT_SHOT_QUEUED,
        EVENT_SHOT_GENERATION_STARTED,
        EVENT_SHOT_PROGRESS,
        EVENT_SHOT_SUCCEEDED,
        EVENT_SHOT_FAILED,
        EVENT_SHOT_REGENERATING,
        EVENT_SHOT_RECONCILE_REQUIRED,
        EVENT_SHOT_CANCELLED,
        EVENT_ASSEMBLY_STARTED,
        EVENT_ASSEMBLY_SUCCEEDED,
        EVENT_ASSEMBLY_FAILED,
        EVENT_REVIEW_COMPLETED,
        EVENT_PROJECT_COMPLETED,
        EVENT_PROJECT_CANCELLED,
    }
)

# Forbidden keys inside seller-facing stream event payloads (D04-05 / Studio contract).
_FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {
        "provider",
        "model",
        "model_id",
        "task_id",
        "external_task_id",
        "input_digest",
        "estimated_cost",
        "estimated_cost_cny",
        "cost_per_credit_cny",
        "unit_price",
        "cost_basis",
        "traceback",
        "stack",
        "storage_path",
        "object_key",
        "signed_url",
        "tenant_id",
        "provider_catalog_ref",
    }
)

_ABS_URL_OR_PATH_RE = re.compile(
    r"(https?://|/(?:Users|private|tmp|var|home)/|[A-Za-z]:\\)",
    re.IGNORECASE,
)


def assert_sanitized_event_payload(event_type: str, payload: dict[str, Any]) -> None:
    if event_type not in ALL_STREAM_EVENT_TYPES:
        raise ValueError(f"Unknown stream event type: {event_type}")
    _walk_sanitize_check(payload, path="payload")


def _walk_sanitize_check(value: Any, *, path: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _FORBIDDEN_KEYS:
                raise ValueError(f"Forbidden key '{key}' in stream event at {path}")
            _walk_sanitize_check(item, path=f"{path}.{key}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            _walk_sanitize_check(item, path=f"{path}[{idx}]")
    elif isinstance(value, str) and _ABS_URL_OR_PATH_RE.search(value):
        raise ValueError(f"Absolute URL or host path leaked in stream event at {path}")


def build_project_created_payload(
    *,
    title: str,
    status: str,
    target_duration_seconds: int,
    aspect_ratio: str,
    shot_count: int,
    storyboard_id: UUID | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": title,
        "status": status,
        "target_duration_seconds": int(target_duration_seconds),
        "aspect_ratio": aspect_ratio,
        "shot_count": int(shot_count),
    }
    if storyboard_id is not None:
        payload["storyboard_id"] = str(storyboard_id)
    assert_sanitized_event_payload(EVENT_PROJECT_CREATED, payload)
    return payload


def build_gate_awaiting_decision_payload(*, gate_key: str, status: str = "awaiting_decision") -> dict[str, Any]:
    payload = {"gate_key": gate_key, "status": status}
    assert_sanitized_event_payload(EVENT_GATE_AWAITING_DECISION, payload)
    return payload


def build_gate_decided_payload(
    *,
    gate_key: str,
    decision: str,
    rationale: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"gate_key": gate_key, "decision": decision}
    if rationale is not None:
        payload["rationale"] = rationale[:500]
    assert_sanitized_event_payload(EVENT_GATE_DECIDED, payload)
    return payload


def build_shot_updated_payload(
    *,
    shot_id: UUID,
    position: int,
    invalidated_downstream: bool,
    shot_kind: str | None = None,
    locale: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shot_id": str(shot_id),
        "position": int(position),
        "invalidated_downstream": bool(invalidated_downstream),
    }
    if shot_kind is not None:
        payload["shot_kind"] = shot_kind
    if locale is not None:
        payload["locale"] = locale
    assert_sanitized_event_payload(EVENT_SHOT_UPDATED, payload)
    return payload


def build_shot_queued_payload(
    *,
    shot_id: UUID,
    position: int,
    queue_position: int,
) -> dict[str, Any]:
    payload = {
        "shot_id": str(shot_id),
        "position": int(position),
        "queue_position": int(queue_position),
    }
    assert_sanitized_event_payload(EVENT_SHOT_QUEUED, payload)
    return payload


def build_shot_generation_started_payload(
    *,
    shot_id: UUID,
    version: int,
    credits_reserved: int | None = None,
    provisional: bool = True,
    shot_kind: str | None = None,
    locale: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shot_id": str(shot_id),
        "version": int(version),
        "provisional": bool(provisional),
    }
    if credits_reserved is not None:
        payload["credits_reserved"] = int(credits_reserved)
    if shot_kind is not None:
        payload["shot_kind"] = shot_kind
    if locale is not None:
        payload["locale"] = locale
    assert_sanitized_event_payload(EVENT_SHOT_GENERATION_STARTED, payload)
    return payload


def build_shot_progress_payload(
    *,
    shot_id: UUID,
    version: int,
    stage: str,
    progress_percent: int,
) -> dict[str, Any]:
    payload = {
        "shot_id": str(shot_id),
        "version": int(version),
        "stage": stage,
        "progress_percent": max(0, min(100, int(progress_percent))),
    }
    assert_sanitized_event_payload(EVENT_SHOT_PROGRESS, payload)
    return payload


def build_shot_succeeded_payload(
    *,
    shot_id: UUID,
    version: int,
    duration_seconds: int,
    thumbnail_url: str | None,
    credits_settled: int,
    provisional: bool = True,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shot_id": str(shot_id),
        "version": int(version),
        "duration_seconds": int(duration_seconds),
        "thumbnail_url": thumbnail_url,
        "credits_settled": int(credits_settled),
        "provisional": bool(provisional),
    }
    assert_sanitized_event_payload(EVENT_SHOT_SUCCEEDED, payload)
    return payload


def build_shot_failed_payload(
    *,
    shot_id: UUID,
    version: int,
    error_code: str,
    user_message: str,
    credits_released: int | None = None,
    retryable: bool,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shot_id": str(shot_id),
        "version": int(version),
        "error_code": error_code,
        "user_message": user_message[:500],
        "retryable": bool(retryable),
    }
    if credits_released is not None:
        payload["credits_released"] = int(credits_released)
    assert_sanitized_event_payload(EVENT_SHOT_FAILED, payload)
    return payload


def build_shot_regenerating_payload(
    *,
    shot_id: UUID,
    version: int,
    previous_version: int,
    credits_reserved: int | None = None,
    provisional: bool = True,
    shot_kind: str | None = None,
    locale: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shot_id": str(shot_id),
        "version": int(version),
        "previous_version": int(previous_version),
        "provisional": bool(provisional),
    }
    if credits_reserved is not None:
        payload["credits_reserved"] = int(credits_reserved)
    if shot_kind is not None:
        payload["shot_kind"] = shot_kind
    if locale is not None:
        payload["locale"] = locale
    assert_sanitized_event_payload(EVENT_SHOT_REGENERATING, payload)
    return payload


def build_shot_reconcile_required_payload(
    *,
    shot_id: UUID,
    version: int,
    credits_frozen: int | None = None,
    reason_code: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shot_id": str(shot_id),
        "version": int(version),
        "reason_code": reason_code,
    }
    if credits_frozen is not None:
        payload["credits_frozen"] = int(credits_frozen)
    assert_sanitized_event_payload(EVENT_SHOT_RECONCILE_REQUIRED, payload)
    return payload


def build_shot_cancelled_payload(
    *,
    shot_id: UUID,
    version: int,
    credits_released: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shot_id": str(shot_id),
        "version": int(version),
    }
    if credits_released is not None:
        payload["credits_released"] = int(credits_released)
    assert_sanitized_event_payload(EVENT_SHOT_CANCELLED, payload)
    return payload


def build_assembly_started_payload(
    *,
    shot_count: int,
    target_duration_seconds: int,
    transition_type: str,
    locale: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "shot_count": int(shot_count),
        "target_duration_seconds": int(target_duration_seconds),
        "transition_type": transition_type,
    }
    if locale is not None:
        payload["locale"] = locale
    assert_sanitized_event_payload(EVENT_ASSEMBLY_STARTED, payload)
    return payload


def build_assembly_succeeded_payload(
    *,
    duration_seconds: float,
    aspect_ratio: str,
    has_audio: bool,
    has_subtitles: bool,
    has_music: bool,
) -> dict[str, Any]:
    payload = {
        "duration_seconds": round(float(duration_seconds), 2),
        "aspect_ratio": aspect_ratio,
        "has_audio": bool(has_audio),
        "has_subtitles": bool(has_subtitles),
        "has_music": bool(has_music),
    }
    assert_sanitized_event_payload(EVENT_ASSEMBLY_SUCCEEDED, payload)
    return payload


def build_assembly_failed_payload(
    *,
    error_code: str,
    user_message: str,
    credits_released: int,
) -> dict[str, Any]:
    payload = {
        "error_code": error_code,
        "user_message": user_message[:500],
        "credits_released": int(credits_released),
    }
    assert_sanitized_event_payload(EVENT_ASSEMBLY_FAILED, payload)
    return payload


def build_review_completed_payload(
    *,
    verdict: str,
    passed_checks: int,
    total_checks: int,
    credits_released: int,
) -> dict[str, Any]:
    payload = {
        "verdict": verdict,
        "passed_checks": int(passed_checks),
        "total_checks": int(total_checks),
        "credits_released": int(credits_released),
    }
    assert_sanitized_event_payload(EVENT_REVIEW_COMPLETED, payload)
    return payload


def build_project_completed_payload(
    *,
    duration_seconds: float,
    envelope_id: str | None,
    credits_settled_total: int,
    provisional: bool = True,
    status: str = "completed",
) -> dict[str, Any]:
    payload = {
        "status": status,
        "duration_seconds": round(float(duration_seconds), 2),
        "envelope_id": envelope_id,
        "credits_settled_total": int(credits_settled_total),
        "provisional": bool(provisional),
    }
    assert_sanitized_event_payload(EVENT_PROJECT_COMPLETED, payload)
    return payload


def build_project_cancelled_payload(
    *,
    completed_shot_count: int,
    cancelled_shot_count: int,
    reconciling_shot_count: int,
    credits_released_total: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "completed_shot_count": int(completed_shot_count),
        "cancelled_shot_count": int(cancelled_shot_count),
        "reconciling_shot_count": int(reconciling_shot_count),
    }
    if credits_released_total is not None:
        payload["credits_released_total"] = int(credits_released_total)
    assert_sanitized_event_payload(EVENT_PROJECT_CANCELLED, payload)
    return payload
