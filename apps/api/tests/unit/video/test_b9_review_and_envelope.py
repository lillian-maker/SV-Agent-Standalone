"""Unit tests for B9 conditional review checks and DeliveryEnvelope known_unknowns."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from app.domain.video.context_pointers import EcosystemContextPointers
from app.domain.video.delivery_envelope import (
    UNKNOWN_FAKE_PROVIDER,
    UNKNOWN_NO_HUMAN_REVIEW,
    UNKNOWN_PRODUCT_HOLDING_STUB,
    UNKNOWN_UNVERIFIED_MULTILINGUAL_NATURALNESS,
    UNKNOWN_UNVERIFIED_VISUAL_LIP_SYNC,
    UNKNOWN_USER_ASSERTED_CLAIMS,
    UNKNOWN_USER_OPTED_OUT_VISIBLE_AI_BADGE,
    DeliveryEnvelope,
    build_known_unknowns,
)
from app.domain.video.review import ReviewFacts, ReviewThresholds, evaluate_review


def _base_facts(**overrides: object) -> ReviewFacts:
    kwargs: dict[str, object] = {
        "target_duration_seconds": 15.0,
        "duration_seconds": 15.0,
        "has_audio": True,
        "has_subtitles": True,
        "subtitle_cue_count": 3,
        "audio_truncated": False,
        "quality_available": True,
        "mean_volume_db": -16.0,
        "max_volume_db": -1.0,
        "silence_seconds": 0.2,
        "black_seconds": 0.0,
        "failed_steps": 0,
        "receipt_count": 1,
        "receipts_redacted": True,
        "artifact_present": True,
        "artifact_sha256_matches": True,
    }
    kwargs.update(overrides)
    return ReviewFacts(**kwargs)  # type: ignore[arg-type]


def test_lip_sync_alignment_pass_and_fail_cases() -> None:
    legacy = evaluate_review(_base_facts(), ReviewThresholds())
    assert "lip_sync_alignment" not in {c.key for c in legacy.checks}

    ok = evaluate_review(
        _base_facts(
            lip_sync_checked=True,
            lip_sync_av_delta_seconds=0.12,
            lip_sync_transcript_overlap=0.95,
            lip_sync_timing_offset_seconds=0.20,
        ),
        ReviewThresholds(),
    )
    ls_ok = next(c for c in ok.checks if c.key == "lip_sync_alignment")
    assert ls_ok.status == "pass"

    bad = evaluate_review(
        _base_facts(
            lip_sync_checked=True,
            lip_sync_av_delta_seconds=0.80,
            lip_sync_transcript_overlap=0.50,
            lip_sync_timing_offset_seconds=0.90,
        ),
        ReviewThresholds(),
    )
    ls_bad = next(c for c in bad.checks if c.key == "lip_sync_alignment")
    assert ls_bad.status == "fail"
    assert bad.verdict == "fail"


def test_translation_fact_consistency_pass_and_fail_cases() -> None:
    ok = evaluate_review(
        _base_facts(
            translation_fact_checked=True,
            translation_fact_valid=True,
            translation_unconfirmed_count=0,
        ),
        ReviewThresholds(),
    )
    assert next(c for c in ok.checks if c.key == "translation_fact_consistency").status == "pass"

    bad = evaluate_review(
        _base_facts(
            translation_fact_checked=True,
            translation_fact_valid=False,
            translation_unconfirmed_count=1,
        ),
        ReviewThresholds(),
    )
    assert next(c for c in bad.checks if c.key == "translation_fact_consistency").status == "fail"
    assert bad.verdict == "fail"


def test_talent_rights_valid_pass_and_expired_fail() -> None:
    ok = evaluate_review(
        _base_facts(
            talent_rights_checked=True,
            talent_rights_valid=True,
            talent_rights_invalid_count=0,
        ),
        ReviewThresholds(),
    )
    assert next(c for c in ok.checks if c.key == "talent_rights_valid").status == "pass"

    bad = evaluate_review(
        _base_facts(
            talent_rights_checked=True,
            talent_rights_valid=False,
            talent_rights_invalid_count=1,
        ),
        ReviewThresholds(),
    )
    assert next(c for c in bad.checks if c.key == "talent_rights_valid").status == "fail"
    assert bad.verdict == "fail"


def test_delivery_envelope_known_unknowns_appended_without_altering_existing_three() -> None:
    base = build_known_unknowns(
        provider_names=["fake-avatar"],
        has_human_review=False,
        has_user_asserted_or_unverified_claims=True,
    )
    assert base == (
        UNKNOWN_FAKE_PROVIDER,
        UNKNOWN_NO_HUMAN_REVIEW,
        UNKNOWN_USER_ASSERTED_CLAIMS,
    )

    extended = build_known_unknowns(
        provider_names=["fake-avatar"],
        has_human_review=False,
        has_user_asserted_or_unverified_claims=True,
        has_unverified_visual_lip_sync=True,
        has_unverified_multilingual_naturalness=True,
        has_product_holding_stub=False,
        user_opted_out_visible_ai_badge=True,
    )
    assert extended[:3] == base
    assert UNKNOWN_UNVERIFIED_VISUAL_LIP_SYNC in extended
    assert UNKNOWN_UNVERIFIED_MULTILINGUAL_NATURALNESS in extended
    assert UNKNOWN_USER_OPTED_OUT_VISIBLE_AI_BADGE in extended
    assert UNKNOWN_PRODUCT_HOLDING_STUB not in extended

    with_stub = build_known_unknowns(
        provider_names=["fake-avatar"],
        has_human_review=True,
        has_user_asserted_or_unverified_claims=False,
        has_product_holding_stub=True,
    )
    assert UNKNOWN_PRODUCT_HOLDING_STUB in with_stub

    env = DeliveryEnvelope(
        artifact_id="env-1",
        source_project_id=uuid4(),
        case_id=None,
        stage_id="STG-05",
        producer_role_label="视觉视频与素材生产",
        schema_ver="video-delivery-envelope.v1",
        version=1,
        supersedes_artifact_id=None,
        content_hash="a" * 64,
        evidence_refs=("review:1",),
        known_unknowns=extended,
        acceptance_status="pending_review",
        context_pointers=EcosystemContextPointers(tenant_id=uuid4()),
        created_at=datetime(2026, 12, 29, tzinfo=UTC),
        ai_disclosure={
            "implicit_metadata_applied": True,
            "visible_badge_applied": False,
            "badge_text": None,
            "target_region": "US",
            "locale": "en-US",
            "policy_version": "avatar-rights-v1",
            "user_opted_out_visible_badge": True,
        },
    )
    pub = env.to_public_dict()
    assert pub["ai_disclosure"]["implicit_metadata_applied"] is True
    assert pub["ai_disclosure"]["user_opted_out_visible_badge"] is True
