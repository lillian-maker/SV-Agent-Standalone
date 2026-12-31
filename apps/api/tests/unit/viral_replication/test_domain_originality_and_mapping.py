"""Unit tests for B7 domain: originality thresholds, fact mapping, rights, and sell card v2."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain.billing.price_card import CostCapExceeded
from app.domain.billing.sell_price_card import (
    SellPriceSpecNotFound,
    get_default_sell_price_card_registry,
)
from app.domain.products.entities import FactStatus, ProductFact
from app.domain.viral_replication.fact_mapping import (
    UnconfirmedFactBindingError,
    map_reference_claims_to_facts,
    validate_selected_fact_ids_confirmed,
)
from app.domain.viral_replication.originality import (
    MAX_AUDIO_FINGERPRINT_SIMILARITY,
    MIN_FRAME_DHASH_HAMMING_DISTANCE,
    audio_fingerprint_similarity,
    build_text_fingerprints,
    check_text_originality,
    compute_audio_fingerprint_from_pcm_s16le,
    compute_dhash_from_gray_9x8,
    evaluate_media_originality,
    hamming_distance_64,
)
from app.domain.viral_replication.rights import (
    CURRENT_RIGHTS_POLICY_VERSION,
    RIGHTS_POLICY_VERSIONS,
    RightsDeclarationError,
    validate_rights_declaration,
)
from app.domain.viral_replication.script_adapter import build_adapted_script_draft


def _fact(snapshot_id, claim: str, *, status: FactStatus, claim_type: str = "feature") -> ProductFact:
    return ProductFact(
        id=uuid4(),
        snapshot_id=snapshot_id,
        claim_type=claim_type,
        claim=claim,
        value={},
        evidence_kind="user_assertion",
        evidence_locator="unit-test",
        evidence_excerpt=claim,
        confidence=Decimal(1),
        status=status,
        updated_at=datetime.now(UTC),
    )


def test_text_fingerprints_contain_no_raw_text_and_block_copy() -> None:
    secret_phrase = "这款宝宝奶瓶三秒自动消毒超级好用"
    fps = build_text_fingerprints([(0.0, 3.0, secret_phrase)])
    serialized = str(fps)
    # Minimal irreversible form ONLY: zero raw transcript substring stored.
    assert secret_phrase not in serialized
    assert "自动消毒" not in serialized
    assert fps["segment_count"] == 1
    assert fps["total_char_count"] == len(secret_phrase)
    assert fps["cjk_ngram_hashes"]

    # Positive (plagiarized copy -> blocked).
    copy_res = check_text_originality([secret_phrase], fps)
    assert not copy_res.passed
    assert "TEXT_NGRAM_OVERLAP_EXCEEDED" in copy_res.violations
    assert "TEXT_CONSECUTIVE_CJK_COPY" in copy_res.violations

    # Negative (fresh seller fact copy -> allowed).
    fresh_res = check_text_originality(["纯钛保温杯长效保冷十二小时"], fps)
    assert fresh_res.passed
    assert fresh_res.violations == ()


def test_english_consecutive_copy_blocked_while_fresh_passes() -> None:
    fps = build_text_fingerprints(
        [(0.0, 4.0, "Our quiet motor washes every bottle in minutes without splashes")]
    )
    assert "quiet motor washes" not in str(fps)
    bad = check_text_originality(
        ["Discover how quiet motor washes every bottle fast"], fps
    )
    assert not bad.passed
    assert "TEXT_CONSECUTIVE_EN_COPY" in bad.violations

    good = check_text_originality(["Titanium insulated mug keeps coffee hot"], fps)
    assert good.passed


def test_media_originality_detects_sha_dhash_and_audio_similarity() -> None:
    grad_a = bytes(i for i in range(72))
    grad_b = bytes(71 - i for i in range(72))
    h_a = compute_dhash_from_gray_9x8(grad_a)
    h_b = compute_dhash_from_gray_9x8(grad_b)
    assert hamming_distance_64(h_a, h_a) == 0
    assert hamming_distance_64(h_a, h_b) > MIN_FRAME_DHASH_HAMMING_DISTANCE

    import struct

    pcm_a = struct.pack("<640h", *([12000] * 160 + [2000] * 480))
    pcm_b = struct.pack("<640h", *([1000] * 320 + [15000] * 320))
    fp_a = compute_audio_fingerprint_from_pcm_s16le(pcm_a)
    fp_b = compute_audio_fingerprint_from_pcm_s16le(pcm_b)
    assert audio_fingerprint_similarity(fp_a, fp_a) == pytest.approx(1.0)
    assert (audio_fingerprint_similarity(fp_a, fp_b) or 0.0) < MAX_AUDIO_FINGERPRINT_SIMILARITY

    blocked = evaluate_media_originality(
        reference_sha256="a" * 64,
        reference_dhashes=[h_a],
        reference_audio_fp=fp_a,
        output_sha256="a" * 64,
        output_dhashes=[h_a],
        output_audio_fp=fp_a,
    )
    assert not blocked.passed
    assert "MEDIA_SHA256_IDENTICAL" in blocked.violations
    assert "FRAME_DHASH_TOO_SIMILAR" in blocked.violations
    assert "AUDIO_FINGERPRINT_TOO_SIMILAR" in blocked.violations

    passed = evaluate_media_originality(
        reference_sha256="a" * 64,
        reference_dhashes=[h_a],
        reference_audio_fp=fp_a,
        output_sha256="b" * 64,
        output_dhashes=[h_b],
        output_audio_fp=fp_b,
    )
    assert passed.passed


def test_fact_mapping_and_unconfirmed_fact_rejection() -> None:
    snap_id = uuid4()
    f_conf = _fact(snap_id, "食品级硅胶材质", status=FactStatus.CONFIRMED, claim_type="feature")
    f_lock = _fact(snap_id, "单手开合更便携", status=FactStatus.LOCKED, claim_type="usage")
    f_prop = _fact(snap_id, "未经确认的卖点", status=FactStatus.PROPOSED, claim_type="feature")

    # Proposed fact MUST be rejected.
    with pytest.raises(UnconfirmedFactBindingError):
        validate_selected_fact_ids_confirmed(
            selected_fact_ids=[f_prop.id],
            excluded_fact_ids=[],
            snapshot_facts={f_conf.id: f_conf, f_prop.id: f_prop},
            snapshot_id=snap_id,
        )

    # M-1: same claim_type alone MUST NOT bind an unrelated seller fact as supported.
    mapped = map_reference_claims_to_facts(
        claim_candidates=[
            {
                "claim_id": "c1",
                "start_seconds": 0.0,
                "end_seconds": 3.0,
                "claim_type": "feature",
                "claim_hash": None,
            },
            {
                "claim_id": "c2",
                "start_seconds": 3.0,
                "end_seconds": 6.0,
                "claim_type": "nonexistent_claim_type",
                "claim_hash": None,
            },
        ],
        selected_facts={f_conf.id: f_conf, f_lock.id: f_lock},
    )
    by_id = {e.claim_id: e for e in mapped.entries}
    assert by_id["c1"].disposition == "unsupported"
    assert by_id["c1"].fact_id is None
    assert by_id["c2"].disposition == "unsupported"
    assert len(mapped.unsupported_labels) == 2
    assert all("无法支持" in lbl for lbl in mapped.unsupported_labels)
    # Explicitly selected confirmed/locked facts remain bound under seller-fact-*.
    assert f_conf.id in mapped.bound_fact_ids
    assert f_lock.id in mapped.bound_fact_ids

    # Script adapter uses ONLY confirmed/locked facts and passes validate_script().
    compiled, draft = build_adapted_script_draft(
        primary_mechanism="proof-demonstration",
        target_duration_seconds=15,
        language="zh-CN",
        snapshot_id=snap_id,
        selected_facts=[f_conf, f_lock],
    )
    assert compiled.duration_seconds == 15
    assert len(draft.shots) <= 6
    for shot in draft.shots:
        assert shot.voiceover in {f_conf.claim, f_lock.claim}
        assert "无法支持" not in shot.voiceover
        assert "未经确认" not in shot.voiceover


def test_rights_declaration_policy_version_and_rejection() -> None:
    assert CURRENT_RIGHTS_POLICY_VERSION in RIGHTS_POLICY_VERSIONS
    assert RIGHTS_POLICY_VERSIONS[CURRENT_RIGHTS_POLICY_VERSION]["status"] == "pending_owner_approval"
    uid = uuid4()
    sha = "c" * 64
    decl = validate_rights_declaration(
        accepted=True,
        policy_version=CURRENT_RIGHTS_POLICY_VERSION,
        reference_upload_id=uid,
        reference_sha256=sha,
        declared_by_user_id="usr_1",
    )
    assert decl.reference_upload_id == uid
    assert decl.reference_sha256 == sha

    with pytest.raises(RightsDeclarationError):
        validate_rights_declaration(
            accepted=False,
            policy_version=CURRENT_RIGHTS_POLICY_VERSION,
            reference_upload_id=uid,
            reference_sha256=sha,
            declared_by_user_id="usr_1",
        )


def test_sell_price_card_v2_preserves_v1_and_adds_viral_replication_quotes() -> None:
    reg = get_default_sell_price_card_registry()
    assert reg.default_version == "sell-provisional-v1"
    v1 = reg.get_card("sell-provisional-v1")
    v2 = reg.get_card("sell-provisional-v2")
    assert v1.provisional is True
    assert v2.provisional is True
    assert v2.storyboard_credits == v1.storyboard_credits == 150
    assert v2.video_credits_per_request_second == v1.video_credits_per_request_second
    assert v2.mcp_workflow_credits == v1.mcp_workflow_credits

    with pytest.raises(SellPriceSpecNotFound):
        reg.quote_viral_replication_decompose(version="sell-provisional-v1")

    q_dec = reg.quote_viral_replication_decompose(version="sell-provisional-v2")
    q_adp = reg.quote_viral_replication_adapt(version="sell-provisional-v2")
    assert q_dec.credits == 60
    assert q_adp.credits == 120

    # D-75 cap check: 60 credits * 0.025 = ¥1.50 max.
    reg.assert_cost_within_cap(
        sell_credits=60,
        estimated_cost_cny=Decimal("1.50"),
        version="sell-provisional-v2",
    )
    with pytest.raises(CostCapExceeded):
        reg.assert_cost_within_cap(
            sell_credits=60,
            estimated_cost_cny=Decimal("1.51"),
            version="sell-provisional-v2",
        )


def test_text_fingerprints_use_keyed_hmac_sha256() -> None:
    text_sample = [(0.0, 3.0, "纯钛双层保温轻便防腐蚀日常通勤")]
    fp_k1 = build_text_fingerprints(text_sample, hmac_key=b"key-one-secret")
    fp_k2 = build_text_fingerprints(text_sample, hmac_key=b"key-two-secret")
    assert fp_k1["hash_scheme"] == "hmac-sha256"
    assert fp_k1["cjk_ngram_hashes"]
    assert fp_k1["cjk_ngram_hashes"] != fp_k2["cjk_ngram_hashes"]
    # Same key detects copy; different key does not leak dictionary match.
    assert not check_text_originality(
        ["纯钛双层保温轻便防腐蚀"], fp_k1, hmac_key=b"key-one-secret"
    ).passed
    assert check_text_originality(
        ["纯钛双层保温轻便防腐蚀"], fp_k1, hmac_key=b"key-two-secret"
    ).passed


def test_resolve_fingerprint_hmac_key_reuses_identity_hash_key_and_fails_closed_in_prod() -> None:
    from pydantic import SecretStr

    from app.domain.identity.hashing import resolve_identity_hash_key
    from app.domain.viral_replication.originality import resolve_fingerprint_hmac_key
    from app.settings import Settings

    # Production fail-closed when unset or whitespace.
    prod_missing = Settings(environment="production", identity_hash_key=None)
    with pytest.raises(RuntimeError, match="REM_IDENTITY_HASH_KEY"):
        resolve_fingerprint_hmac_key(prod_missing)

    prod_blank = Settings(environment="production", identity_hash_key=SecretStr("   "))
    with pytest.raises(RuntimeError, match="REM_IDENTITY_HASH_KEY"):
        resolve_fingerprint_hmac_key(prod_blank)

    # Configured key matches resolve_identity_hash_key identically.
    prod_ok = Settings(environment="production", identity_hash_key=SecretStr("prod-hmac-key-xyz"))
    assert resolve_fingerprint_hmac_key(prod_ok) == b"prod-hmac-key-xyz"
    assert resolve_fingerprint_hmac_key(prod_ok) == resolve_identity_hash_key(prod_ok)

    # Dev/test unset matches ephemeral identity hash key (no hardcoded literal fallback).
    dev_unset = Settings(environment="development", identity_hash_key=None)
    dev_key = resolve_fingerprint_hmac_key(dev_unset)
    assert dev_key == resolve_identity_hash_key(dev_unset)
    assert dev_key != b"sv-agent-viral-replication-local-v1"

    # In-process fingerprints without explicit key still detect copies.
    fps = build_text_fingerprints([(0.0, 3.0, "便携随行杯长效保温六小时防漏")])
    assert not check_text_originality(["便携随行杯长效保温六小时防漏"], fps).passed

