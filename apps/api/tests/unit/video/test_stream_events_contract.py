"""Contract tests for Studio stream event builders against contract doc, mocks, and D04-05."""

from __future__ import annotations

import json
import re
from pathlib import Path
from uuid import uuid4

import pytest

from app.domain.video.stream_events import (
    ALL_STREAM_EVENT_TYPES,
    EVENT_ASSEMBLY_FAILED,
    EVENT_ASSEMBLY_STARTED,
    EVENT_ASSEMBLY_SUCCEEDED,
    EVENT_GATE_AWAITING_DECISION,
    EVENT_GATE_DECIDED,
    EVENT_PROJECT_CANCELLED,
    EVENT_PROJECT_COMPLETED,
    EVENT_PROJECT_CREATED,
    EVENT_REVIEW_COMPLETED,
    EVENT_SHOT_CANCELLED,
    EVENT_SHOT_FAILED,
    EVENT_SHOT_GENERATION_STARTED,
    EVENT_SHOT_PROGRESS,
    EVENT_SHOT_QUEUED,
    EVENT_SHOT_RECONCILE_REQUIRED,
    EVENT_SHOT_REGENERATING,
    EVENT_SHOT_SUCCEEDED,
    EVENT_SHOT_UPDATED,
    assert_sanitized_event_payload,
    build_assembly_failed_payload,
    build_assembly_started_payload,
    build_assembly_succeeded_payload,
    build_gate_awaiting_decision_payload,
    build_gate_decided_payload,
    build_project_cancelled_payload,
    build_project_completed_payload,
    build_project_created_payload,
    build_review_completed_payload,
    build_shot_cancelled_payload,
    build_shot_failed_payload,
    build_shot_generation_started_payload,
    build_shot_progress_payload,
    build_shot_queued_payload,
    build_shot_reconcile_required_payload,
    build_shot_regenerating_payload,
    build_shot_succeeded_payload,
    build_shot_updated_payload,
)
from tests.contracts.loader import load_contract_json

REPO_ROOT = Path(__file__).resolve().parents[5]


def _hard_block_patterns() -> list[tuple[str, re.Pattern[str]]]:
    ruleset = load_contract_json("docs/contracts/sage-d04-05-seller-sanitization-v1.json")
    patterns: list[tuple[str, re.Pattern[str]]] = []
    for rule in ruleset["rules"]:
        if rule.get("severity") != "hard_block":
            continue
        flags = re.IGNORECASE if "i" in rule.get("flags", "") else 0
        patterns.append((rule["rule_id"], re.compile(rule["pattern"], flags)))
    return patterns


def test_all_17_builders_match_contract_doc_and_pass_d04_05() -> None:
    contract_doc = (REPO_ROOT / "docs/product/studio/event-stream-contract.md").read_text(
        encoding="utf-8"
    )
    assert len(ALL_STREAM_EVENT_TYPES) == 18
    for event_type in ALL_STREAM_EVENT_TYPES:
        assert f"`{event_type}`" in contract_doc, f"{event_type} missing in event-stream-contract.md"

    sid = uuid4()
    sbid = uuid4()
    built = [
        (
            EVENT_PROJECT_CREATED,
            build_project_created_payload(
                title="随行杯 15s",
                status="awaiting_gate",
                target_duration_seconds=15,
                aspect_ratio="9:16",
                shot_count=5,
                storyboard_id=sbid,
            ),
        ),
        (EVENT_GATE_AWAITING_DECISION, build_gate_awaiting_decision_payload(gate_key="script")),
        (
            EVENT_GATE_DECIDED,
            build_gate_decided_payload(gate_key="script", decision="approved", rationale="已确认"),
        ),
        (
            EVENT_SHOT_UPDATED,
            build_shot_updated_payload(shot_id=sid, position=1, invalidated_downstream=True),
        ),
        (
            EVENT_SHOT_QUEUED,
            build_shot_queued_payload(shot_id=sid, position=4, queue_position=1),
        ),
        (
            EVENT_SHOT_GENERATION_STARTED,
            build_shot_generation_started_payload(shot_id=sid, version=1, credits_reserved=100),
        ),
        (
            EVENT_SHOT_PROGRESS,
            build_shot_progress_payload(shot_id=sid, version=1, stage="video", progress_percent=60),
        ),
        (
            EVENT_SHOT_SUCCEEDED,
            build_shot_succeeded_payload(
                shot_id=sid,
                version=1,
                duration_seconds=3,
                thumbnail_url="/api/v1/media-assets/abc/file",
                credits_settled=100,
            ),
        ),
        (
            EVENT_SHOT_FAILED,
            build_shot_failed_payload(
                shot_id=sid,
                version=1,
                error_code="SHOT_GENERATION_FAILED",
                user_message="镜头生成失败，请重试。",
                credits_released=100,
                retryable=True,
            ),
        ),
        (
            EVENT_SHOT_REGENERATING,
            build_shot_regenerating_payload(
                shot_id=sid, version=2, previous_version=1, credits_reserved=100
            ),
        ),
        (
            EVENT_SHOT_RECONCILE_REQUIRED,
            build_shot_reconcile_required_payload(
                shot_id=sid, version=1, credits_frozen=100, reason_code="VIDEO_SUBMIT_UNRECONCILED"
            ),
        ),
        (
            EVENT_SHOT_CANCELLED,
            build_shot_cancelled_payload(shot_id=sid, version=1, credits_released=100),
        ),
        (
            EVENT_ASSEMBLY_STARTED,
            build_assembly_started_payload(
                shot_count=5, target_duration_seconds=15, transition_type="dissolve"
            ),
        ),
        (
            EVENT_ASSEMBLY_SUCCEEDED,
            build_assembly_succeeded_payload(
                duration_seconds=15.0,
                aspect_ratio="9:16",
                has_audio=True,
                has_subtitles=True,
                has_music=True,
            ),
        ),
        (
            EVENT_ASSEMBLY_FAILED,
            build_assembly_failed_payload(
                error_code="MEDIA_ASSEMBLY_ERROR",
                user_message="合成未完成，请稍后重试。",
                credits_released=0,
            ),
        ),
        (
            EVENT_REVIEW_COMPLETED,
            build_review_completed_payload(
                verdict="pass", passed_checks=13, total_checks=13, credits_released=0
            ),
        ),
        (
            EVENT_PROJECT_COMPLETED,
            build_project_completed_payload(
                duration_seconds=15.0, envelope_id="env-1", credits_settled_total=520
            ),
        ),
        (
            EVENT_PROJECT_CANCELLED,
            build_project_cancelled_payload(
                completed_shot_count=2,
                cancelled_shot_count=2,
                reconciling_shot_count=1,
                credits_released_total=200,
            ),
        ),
    ]
    assert {et for et, _ in built} == ALL_STREAM_EVENT_TYPES
    hard_blocks = _hard_block_patterns()
    for et, payload in built:
        assert_sanitized_event_payload(et, payload)
        serialized = json.dumps(payload, ensure_ascii=False)
        for rule_id, pat in hard_blocks:
            assert not pat.search(serialized), f"{et} tripped D04-05 {rule_id}: {serialized}"


def test_mock_lifecycle_events_validate_and_forbidden_keys_rejected() -> None:
    mock_path = REPO_ROOT / "docs/product/studio/mocks/events/project-lifecycle-events.json"
    mock = json.loads(mock_path.read_text(encoding="utf-8"))
    for event in mock["events"]:
        assert_sanitized_event_payload(event["event_type"], event["payload"])

    with pytest.raises(ValueError):
        assert_sanitized_event_payload(EVENT_SHOT_FAILED, {"provider": "tokenhub"})
    with pytest.raises(ValueError):
        assert_sanitized_event_payload(
            EVENT_SHOT_SUCCEEDED, {"thumbnail_url": "https://secret.example.com/x.jpg"}
        )
    with pytest.raises(ValueError):
        assert_sanitized_event_payload(
            EVENT_SHOT_FAILED, {"user_message": "failed at /Users/alice/secret.mp4"}
        )
    with pytest.raises(ValueError):
        assert_sanitized_event_payload("unknown.event", {})


def test_event_builders_omit_unknown_credit_fields_instead_of_faking_zero() -> None:
    sid = uuid4()
    started = build_shot_generation_started_payload(
        shot_id=sid, version=1, credits_reserved=None
    )
    assert "credits_reserved" not in started
    regen = build_shot_regenerating_payload(
        shot_id=sid, version=2, previous_version=1, credits_reserved=None
    )
    assert "credits_reserved" not in regen
    reconcile = build_shot_reconcile_required_payload(
        shot_id=sid, version=1, credits_frozen=None, reason_code="VIDEO_POLL_TIMEOUT"
    )
    assert "credits_frozen" not in reconcile
    failed = build_shot_failed_payload(
        shot_id=sid,
        version=1,
        error_code="OUTBOX_MAX_DELIVERY_ATTEMPTS",
        user_message="failed",
        credits_released=None,
        retryable=True,
    )
    assert "credits_released" not in failed
    cancelled = build_shot_cancelled_payload(
        shot_id=sid, version=1, credits_released=None
    )
    assert "credits_released" not in cancelled
    proj_cancelled = build_project_cancelled_payload(
        completed_shot_count=1,
        cancelled_shot_count=1,
        reconciling_shot_count=0,
        credits_released_total=None,
    )
    assert "credits_released_total" not in proj_cancelled
