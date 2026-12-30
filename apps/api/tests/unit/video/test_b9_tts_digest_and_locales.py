"""Unit tests for B9 golden digests, BCP-47 locales, region rules, AI disclosure, and translation cost card validation."""

from __future__ import annotations

from uuid import UUID

import pytest

from app.application.video_batches import compute_shared_artifact_digest
from app.application.video_shots import compute_shot_version_input_digest
from app.domain.billing.price_card import PriceCardError, parse_price_card
from app.domain.common.canonical import canonical_digest
from app.domain.video.avatar_rights import AiDisclosureError, resolve_ai_disclosure_policy
from app.domain.video.locales import (
    LocaleNotSupportedError,
    TargetRegionInvalidError,
    TargetRegionRequiredError,
    normalize_locale_bcp47,
    validate_supported_dubbing_locale,
    validate_target_region,
)
from app.ports.tts_provider import TtsRequest

# Hardcoded c76600d golden digests captured BEFORE B9 edits (Correction #2).
GOLDEN_TTS_DIGEST_C76600D = "6dc3589f0541038452a622ea9049c014a42e651c5a44c30d94e7f5063db7a46d"
GOLDEN_SHOT_DIGEST_C76600D = "f8bff00848621db4e395d1cac9005ecd9cdab7d4cb0ff66d27036638084affeb"


def test_c76600d_golden_tts_digest_unchanged_for_default_zh_cn() -> None:
    req = TtsRequest(
        model="tts-l1-v3",
        text="温和舒适，适合敏感肌",
        voice="voice-warm-zh-1",
        response_format="mp3",
        speed=1.0,
    )
    assert req.language == "zh-CN"
    assert "language" not in req.digest_payload()
    assert canonical_digest(req.digest_payload()) == GOLDEN_TTS_DIGEST_C76600D


def test_c76600d_golden_shot_input_digest_unchanged_for_standard_gen_zh_cn() -> None:
    digest = compute_shot_version_input_digest(
        shot_id=UUID("11111111-1111-4111-8111-111111111111"),
        version=1,
        visual_prompt="Close-up of product bottle",
        voiceover_text="温和舒适，适合敏感肌",
        caption_text="温和舒适，适合敏感肌",
        duration_seconds=5,
        bound_fact_ids=[UUID("22222222-2222-4222-8222-222222222222")],
        model="minimax-video-h3",
        resolution="768P",
        aspect_ratio="9:16",
        seed=42,
    )
    assert digest == GOLDEN_SHOT_DIGEST_C76600D


def test_cross_locale_tts_digests_differ_and_stay_separate_from_batch_shared_digest() -> None:
    zh_req = TtsRequest(
        model="fake-dubbing-tts-v1",
        text="Hello world",
        voice="voice-1",
        response_format="mp3",
        speed=1.0,
        language="zh-CN",
    )
    en_req = TtsRequest(
        model="fake-dubbing-tts-v1",
        text="Hello world",
        voice="voice-1",
        response_format="mp3",
        speed=1.0,
        language="en-US",
    )
    assert "language" in en_req.digest_payload()
    assert canonical_digest(zh_req.digest_payload()) != canonical_digest(en_req.digest_payload())

    batch_zh = compute_shared_artifact_digest(
        "tts",
        {
            "voiceover_text": "Hello world",
            "voice_id": "voice-1",
            "tts_speed": "1.00",
            "language": "zh-CN",
            "tts_model": "fake-dubbing-tts-v1",
            "provider": "fake-dubbing-tts",
        },
    )
    batch_en = compute_shared_artifact_digest(
        "tts",
        {
            "voiceover_text": "Hello world",
            "voice_id": "voice-1",
            "tts_speed": "1.00",
            "language": "en-US",
            "tts_model": "fake-dubbing-tts-v1",
            "provider": "fake-dubbing-tts",
        },
    )
    assert batch_zh != batch_en
    assert canonical_digest(en_req.digest_payload()) != batch_en


def test_bcp47_normalization_supported_locales_and_region_validation() -> None:
    assert normalize_locale_bcp47("zh") == "zh-CN"
    assert normalize_locale_bcp47("en") == "en-US"
    assert normalize_locale_bcp47("en_us") == "en-US"
    assert validate_supported_dubbing_locale("zh") == "zh-CN"
    assert validate_supported_dubbing_locale("en-US") == "en-US"

    for unsupported in ("ja-JP", "ko-KR", "fr-FR", ""):
        with pytest.raises(LocaleNotSupportedError):
            validate_supported_dubbing_locale(unsupported)

    assert validate_target_region("cn") == "CN"
    assert validate_target_region("us") == "US"
    assert validate_target_region("global") == "GLOBAL"
    with pytest.raises(TargetRegionRequiredError):
        validate_target_region(None, required=True)
    with pytest.raises(TargetRegionRequiredError):
        validate_target_region("  ", required=True)
    for bad_region in ("EU", "APAC", "USA", "1"):
        with pytest.raises(TargetRegionInvalidError):
            validate_target_region(bad_region, required=True)


def test_ai_disclosure_policy_cn_mandatory_and_non_cn_explicit_ack() -> None:
    cn_default = resolve_ai_disclosure_policy(target_region="CN", locale="zh-CN")
    assert cn_default.implicit_metadata_applied is True
    assert cn_default.visible_badge_applied is True
    assert cn_default.badge_text == "AI 生成"
    assert cn_default.user_opted_out_visible_badge is False

    with pytest.raises(AiDisclosureError) as exc_cn:
        resolve_ai_disclosure_policy(
            target_region="CN",
            locale="zh-CN",
            visible_badge=False,
            acknowledge_disclosure_responsibility=True,
        )
    assert exc_cn.value.code == "AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION"

    us_default = resolve_ai_disclosure_policy(target_region="US", locale="en-US")
    assert us_default.visible_badge_applied is True
    assert us_default.badge_text == "AI-generated"

    with pytest.raises(AiDisclosureError) as exc_us:
        resolve_ai_disclosure_policy(
            target_region="US",
            locale="en-US",
            visible_badge=False,
            acknowledge_disclosure_responsibility=False,
        )
    assert exc_us.value.code == "AI_DISCLOSURE_ACK_REQUIRED"

    us_opt_out = resolve_ai_disclosure_policy(
        target_region="US",
        locale="en-US",
        visible_badge=False,
        acknowledge_disclosure_responsibility=True,
    )
    assert us_opt_out.implicit_metadata_applied is True
    assert us_opt_out.visible_badge_applied is False
    assert us_opt_out.badge_text is None
    assert us_opt_out.user_opted_out_visible_badge is True


def test_price_card_requires_input_and_output_unit_prices_for_translation() -> None:
    base = {
        "version": "test-b9-card",
        "effective_from": "2026-12-29T00:00:00Z",
        "credit_rate_cny": "0.10",
        "fx_rates_to_cny": {"CNY": "1.0"},
        "max_cost_per_credit_cny": "0.025",
    }
    with pytest.raises(PriceCardError):
        parse_price_card(
            {
                **base,
                "rules": [
                    {
                        "operation": "translation",
                        "model": "fake-translation-v1",
                        "currency": "CNY",
                        "unit": "1k_tokens",
                        "unit_price": "0.002000",
                    }
                ],
            }
        )
    with pytest.raises(PriceCardError):
        parse_price_card(
            {
                **base,
                "rules": [
                    {
                        "operation": "translation",
                        "model": "fake-translation-v1",
                        "currency": "CNY",
                        "unit": "1k_tokens",
                        "input_unit_price": "0.002000",
                    }
                ],
            }
        )
    parsed = parse_price_card(
        {
            **base,
            "rules": [
                {
                    "operation": "translation",
                    "model": "fake-translation-v1",
                    "currency": "CNY",
                    "unit": "1k_tokens",
                    "input_unit_price": "0.002000",
                    "output_unit_price": "0.004000",
                }
            ],
        }
    )
    assert len(parsed.rules) == 1
