"""Unit tests for versioned synthetic price cards, D-75 unit economics, and cost cap."""

from decimal import Decimal

import pytest

from app.domain.billing.price_card import (
    DEFAULT_FX_USD_CNY,
    DEFAULT_MAX_COST_PER_CREDIT_CNY,
    CostCapExceeded,
    PriceCardError,
    PriceCardModelUnpriced,
    estimate_text_tokens,
    extract_text_usage_tokens,
    load_synthetic_price_card_registry,
    normalize_image_resolution,
    parse_price_card,
)


def test_synthetic_price_card_loads_and_respects_d75_anchors() -> None:
    registry = load_synthetic_price_card_registry()
    card = registry.get_card("synthetic-2026-12-v1")
    assert card.is_synthetic is True
    assert card.fx_usd_cny == DEFAULT_FX_USD_CNY == Decimal("7.30")
    assert card.max_variable_cost_per_credit_cny == DEFAULT_MAX_COST_PER_CREDIT_CNY == Decimal(
        "0.025"
    )
    assert card.rounding_rule == "ceil_to_integer_credit"


def test_all_four_operations_quote_and_use_ceil_rounding() -> None:
    registry = load_synthetic_price_card_registry()

    video = registry.quote(
        operation="video",
        model="pixverse-video-c1",
        resolution="540p",
        units={"seconds": 5},
    )
    assert video.price_card_version == "synthetic-2026-12-v1"
    assert video.estimated_cost_cny == Decimal("1.200000")
    assert video.credits == 60
    assert video.cost_per_credit_cny <= Decimal("0.025")

    image = registry.quote(
        operation="image",
        model="OG:image2_high",
        resolution="1024x1024",
        units={"images": 2},
    )
    assert image.resolution == "1K"
    assert image.estimated_cost_cny == Decimal("0.400000")
    assert image.credits == 20

    tts = registry.quote(
        operation="tts",
        model="tts-l1-v3",
        units={"characters": 55},
    )
    assert tts.estimated_cost_cny == Decimal("0.011000")
    assert tts.credits == 1  # ceil_to_integer_credit

    # USD-denominated text model uses FX 7.30.
    text = registry.quote(
        operation="text",
        model="gpt-5.5",
        units={"prompt_tokens": 1000, "completion_tokens": 500},
    )
    # (1 * 0.002 + 0.5 * 0.008) * 7.30 = 0.006 * 7.30 = 0.043800
    assert text.estimated_cost_cny == Decimal("0.043800")
    assert text.credits == 3
    assert text.cost_per_credit_cny <= Decimal("0.025")


def test_deterministic_model_is_exempt_zero_credits() -> None:
    registry = load_synthetic_price_card_registry()
    quote = registry.quote(
        operation="text",
        model="deterministic-v1",
        units={"prompt_tokens": 500, "completion_tokens": 500},
    )
    assert quote.credits == 0
    assert quote.estimated_cost_cny == Decimal(0)
    assert quote.cost_basis == "deterministic_exempt"


def test_unknown_model_fails_closed_q3_a() -> None:
    registry = load_synthetic_price_card_registry()
    with pytest.raises(PriceCardModelUnpriced) as exc:
        registry.quote(
            operation="video",
            model="nonexistent-expensive-model-x",
            resolution="1080p",
            units={"seconds": 5},
        )
    assert exc.value.code == "PRICE_CARD_MODEL_UNPRICED"


def test_cost_cap_circuit_breaker_blocks_above_0025_cny_per_credit() -> None:
    registry = load_synthetic_price_card_registry()
    overpriced_card = parse_price_card(
        {
            "version": "synthetic-overpriced-test",
            "effective_from": "2026-12-26T00:00:00Z",
            "is_synthetic": True,
            "fx_usd_cny": "7.30",
            "max_variable_cost_per_credit_cny": "0.025",
            "target_cost_per_credit_cny": "0.020",
            "rules": [
                {
                    "operation": "video",
                    "model": "expensive-video",
                    "resolution": "1080p",
                    "currency": "CNY",
                    "unit": "second",
                    "unit_price": "1.000000",
                    # 10 credits per second => ¥0.10/credit > ¥0.025 cap.
                    "credits_per_unit": "10",
                }
            ],
        }
    )
    custom_registry = registry.with_card(overpriced_card, make_default=True)
    with pytest.raises(CostCapExceeded) as exc:
        custom_registry.quote(
            operation="video",
            model="expensive-video",
            resolution="1080p",
            units={"seconds": 5},
        )
    assert exc.value.code == "COST_CAP_EXCEEDED"

    # Post-hoc accounting mode records the breach flag instead of dropping the cost.
    post_hoc = custom_registry.quote(
        operation="video",
        model="expensive-video",
        resolution="1080p",
        units={"seconds": 5},
        enforce_cost_cap=False,
    )
    assert post_hoc.cost_cap_breach_post_hoc is True
    assert post_hoc.cost_per_credit_cny == Decimal("0.100000")


def test_price_card_upgrade_preserves_old_receipt_recomputation() -> None:
    v1_registry = load_synthetic_price_card_registry(
        default_version_override="synthetic-2026-12-v1"
    )
    v2_registry = load_synthetic_price_card_registry(
        default_version_override="synthetic-2026-12-v2"
    )

    old_quote = v1_registry.quote(
        operation="video",
        model="minimax-video-h3",
        resolution="768P",
        units={"seconds": 6},
    )
    new_quote = v2_registry.quote(
        operation="video",
        model="minimax-video-h3",
        resolution="768P",
        units={"seconds": 6},
    )
    assert old_quote.price_card_version == "synthetic-2026-12-v1"
    assert new_quote.price_card_version == "synthetic-2026-12-v2"
    assert new_quote.estimated_cost_cny > old_quote.estimated_cost_cny

    recomputed = v2_registry.recompute_from_receipt(
        version=old_quote.price_card_version,
        operation="video",
        model="minimax-video-h3",
        resolution="768P",
        units={"seconds": 6},
    )
    assert recomputed.credits == old_quote.credits
    assert recomputed.estimated_cost_cny == old_quote.estimated_cost_cny


def test_helpers_and_invalid_price_card() -> None:
    assert normalize_image_resolution("1024x1024") == "1K"
    assert normalize_image_resolution("2048x1152") == "2K"
    assert normalize_image_resolution("4096x2160") == "4K"
    p_in, p_out = estimate_text_tokens("hello world", max_output_tokens=100)
    assert p_in >= 1 and p_out == 100
    in_tok, out_tok, estimated = extract_text_usage_tokens(
        {"prompt_tokens": 120, "completion_tokens": 80}
    )
    assert (in_tok, out_tok, estimated) == (120, 80, False)
    _, _, est_flag = extract_text_usage_tokens(None, prompt_text="abc", output_text="def")
    assert est_flag is True

    with pytest.raises(PriceCardError):
        parse_price_card({"version": "bad", "effective_from": "2026-12-01T00:00:00Z", "rules": []})
