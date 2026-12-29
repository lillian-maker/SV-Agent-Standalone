"""TDD unit tests for versioned sell price card, D-75 cap, and MCP catalog pricing (B4 / AD-6)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.adapters.mcp.workflows import WORKFLOW_BY_SLUG, get_workflow_unit_credits
from app.domain.billing.price_card import CostCapExceeded
from app.domain.billing.sell_price_card import (
    DEFAULT_SELL_PRICE_CARD_VERSION,
    SellPriceCard,
    SellPriceSpecNotFound,
    get_default_sell_price_card_registry,
    parse_sell_price_card,
    quote_mcp_workflow_with_confirmation,
)
from app.domain.video.consistency import resolve_provider_duration


def test_quotes_all_sellable_specs_and_rejects_unknown_spec() -> None:
    registry = get_default_sell_price_card_registry()
    card = registry.get_card(DEFAULT_SELL_PRICE_CARD_VERSION)
    assert card.provisional is True
    assert card.version == "sell-provisional-v1"

    # Storyboard plan (scheme A provisional = 150)
    sb_quote = registry.quote_storyboard()
    assert sb_quote.credits == 150
    assert sb_quote.provisional is True
    assert isinstance(sb_quote.credits, int)

    # All 15s/30s x standard/high x 9:16/16:9/1:1 specs
    for duration, shots, expected_std, expected_high in (
        (15, 5, 520, 920),
        (30, 10, 1040, 1840),
    ):
        per_shot = duration // shots
        model_id = "minimax-video-h3"
        req_secs = [int(resolve_provider_duration(model_id, float(per_shot))) for _ in range(shots)]
        for aspect in ("9:16", "16:9", "1:1"):
            q_std = registry.quote_video_project(
                shot_provider_durations=req_secs,
                aspect_ratio=aspect,
                quality_tier="standard",
                include_voiceover=True,
            )
            q_high = registry.quote_video_project(
                shot_provider_durations=req_secs,
                aspect_ratio=aspect,
                quality_tier="high",
                include_voiceover=True,
            )
            assert q_std.credits == expected_std
            assert q_high.credits == expected_high
            assert q_std.provisional is True
            assert q_high.provisional is True

    # Single-shot regen (3s -> 4s requested on minimax-video-h3 = 100 standard)
    q_regen = registry.quote_shot_video(
        provider_duration_seconds=4,
        quality_tier="standard",
        aspect_ratio="9:16",
    )
    assert q_regen.credits == 100
    assert isinstance(q_regen.credits, int)

    # Unknown specs fail closed with PRICE_SPEC_NOT_FOUND
    with pytest.raises(SellPriceSpecNotFound) as exc_info:
        registry.quote_shot_video(
            provider_duration_seconds=4,
            quality_tier="ultra_8k",
            aspect_ratio="9:16",
        )
    assert exc_info.value.code == "PRICE_SPEC_NOT_FOUND"

    with pytest.raises(SellPriceSpecNotFound) as exc_info2:
        registry.quote_video_project(
            shot_provider_durations=[4, 4, 4],
            aspect_ratio="21:9",
            quality_tier="standard",
            include_voiceover=False,
        )
    assert exc_info2.value.code == "PRICE_SPEC_NOT_FOUND"


def test_upgrade_preserves_old_version_and_inflight_project_lock() -> None:
    base_reg = get_default_sell_price_card_registry()
    v1_quote = base_reg.quote_shot_video(
        provider_duration_seconds=4,
        quality_tier="standard",
        aspect_ratio="9:16",
    )
    assert v1_quote.credits == 100
    assert v1_quote.version == "sell-provisional-v1"

    v2_card: SellPriceCard = parse_sell_price_card(
        {
            "version": "sell-provisional-v2",
            "effective_from": "2027-01-01T00:00:00Z",
            "provisional": False,
            "max_variable_cost_per_credit_cny": "0.025",
            "storyboard_credits": 200,
            "tts_assembly_credits_per_shot": 5,
            "video_credits_per_request_second": {
                "standard": 30,
                "high": 50,
            },
            "allowed_aspect_ratios": ["9:16", "16:9", "1:1"],
            "mcp_workflow_credits": {
                "s1-product-direct": 620,
                "s2-brand-campaign": 640,
                "s3-influencer-remix": 680,
                "s4-live-shoot": 620,
                "s5-brand-vlog": 700,
                "fast-draft": 150,
                "video-quality-review": 0,
                "script-fact-validation": 0,
            },
        }
    )
    upgraded = base_reg.with_card(v2_card, make_default=True)

    # New default uses v2
    assert (
        upgraded.quote_shot_video(
            provider_duration_seconds=4,
            quality_tier="standard",
            aspect_ratio="9:16",
        ).credits
        == 120
    )
    # Historical v1 recomputes identically
    assert (
        upgraded.quote_shot_video(
            provider_duration_seconds=4,
            quality_tier="standard",
            aspect_ratio="9:16",
            version="sell-provisional-v1",
        ).credits
        == v1_quote.credits
    )


def test_cost_cap_exceeded_fails_closed_without_raising_seller_price() -> None:
    reg = get_default_sell_price_card_registry()
    # 100 credits * ¥0.025 = ¥2.50 cap; ¥2.51 must fail closed with COST_CAP_EXCEEDED
    reg.assert_cost_within_cap(sell_credits=100, estimated_cost_cny=Decimal("2.50"))
    with pytest.raises(CostCapExceeded) as exc_info:
        reg.assert_cost_within_cap(sell_credits=100, estimated_cost_cny=Decimal("2.51"))
    assert exc_info.value.code == "COST_CAP_EXCEEDED"


def test_mcp_catalog_reads_sell_price_card_and_builds_confirmation_url() -> None:
    # Ensure MCP catalog unit_credits come from sell price card, not legacy hardcoded 5..15
    assert get_workflow_unit_credits("s1-product-direct") == 520
    assert WORKFLOW_BY_SLUG["s1-product-direct"]["unit_credits"] == 520
    assert get_workflow_unit_credits("video-quality-review") == 0
    assert get_workflow_unit_credits("script-fact-validation") == 0

    below = quote_mcp_workflow_with_confirmation(
        workflow="fast-draft",
        single_run_cap=200,
        confirmation_base_url="https://video.sagegogo.com",
    )
    assert below["estimated_credits"] == 100
    assert below["provisional"] is True
    assert below["confirmation_url"] is None
    assert below["requires_user_confirmation"] is True

    above = quote_mcp_workflow_with_confirmation(
        workflow="s1-product-direct",
        single_run_cap=200,
        confirmation_base_url="https://video.sagegogo.com",
    )
    assert above["estimated_credits"] == 520
    assert above["provisional"] is True
    assert above["requires_user_confirmation"] is True
    assert isinstance(above["confirmation_url"], str)
    assert above["confirmation_url"].startswith("https://video.sagegogo.com/")


def test_included_operation_max_cost_cny_per_project_provisional_and_validation() -> None:
    """W3-FIX1: v1 & v2 explicitly declare provisional per-project included cap and validate strictly."""
    import json
    from pathlib import Path

    from app.domain.billing.price_card import PriceCardError

    catalog_path = Path(__file__).resolve().parents[3] / "app" / "domain" / "billing" / "sell_price_cards.json"
    raw_catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    raw_by_version = {entry["version"]: entry for entry in raw_catalog["cards"]}
    assert "sell-provisional-v1" in raw_by_version
    assert "sell-provisional-v2" in raw_by_version
    for ver in ("sell-provisional-v1", "sell-provisional-v2"):
        assert "included_operation_max_cost_cny_per_project" in raw_by_version[ver]
        assert raw_by_version[ver]["provisional"] is True

    reg = get_default_sell_price_card_registry()
    for ver in ("sell-provisional-v1", "sell-provisional-v2"):
        card = reg.get_card(ver)
        assert card.provisional is True
        assert card.included_operation_max_cost_cny_per_project == Decimal("9.00")

    base_payload = {
        "version": "sell-test-cap-v1",
        "effective_from": "2026-12-28T00:00:00Z",
        "provisional": True,
        "max_variable_cost_per_credit_cny": "0.025",
        "storyboard_credits": 150,
        "tts_assembly_credits_per_shot": 4,
        "video_credits_per_request_second": {"standard": 25, "high": 45},
        "allowed_aspect_ratios": ["9:16", "16:9", "1:1"],
        "mcp_workflow_credits": {},
    }
    for bad_value in (None, 0, "0", "-1", "-0.01", 1.5, True, "NaN", "Infinity", "not-a-number"):
        with pytest.raises(PriceCardError):
            parse_sell_price_card({**base_payload, "included_operation_max_cost_cny_per_project": bad_value})

    for bad_decimal in (Decimal(0), Decimal("-0.01"), Decimal("NaN")):
        with pytest.raises(PriceCardError):
            SellPriceCard(
                version="sell-bad-dc",
                effective_from=reg.get_card("sell-provisional-v1").effective_from,
                provisional=True,
                storyboard_credits=150,
                tts_assembly_credits_per_shot=4,
                video_credits_per_request_second={"standard": 25},
                allowed_aspect_ratios=frozenset({"9:16"}),
                mcp_workflow_credits={},
                included_operation_max_cost_cny_per_project=bad_decimal,
            )

    small_card = parse_sell_price_card(
        {**base_payload, "included_operation_max_cost_cny_per_project": "0.25"}
    )
    small_reg = reg.with_card(small_card)
    assert (
        small_reg.assert_included_cost_within_cap(
            projected_project_included_cost_cny=Decimal("0.250000"),
            version="sell-test-cap-v1",
        )
        == Decimal("0.25")
    )
    with pytest.raises(CostCapExceeded) as exc_info:
        small_reg.assert_included_cost_within_cap(
            projected_project_included_cost_cny=Decimal("0.250001"),
            version="sell-test-cap-v1",
        )
    assert exc_info.value.code == "COST_CAP_EXCEEDED"


def test_b9_sell_provisional_v3_quotes_and_never_included() -> None:
    """B9 / Q-M1: sell-provisional-v3 appends Scheme A placeholder prices without altering v1/v2."""
    from app.domain.billing.sell_price_card import SellPriceSpecNotFound

    reg = get_default_sell_price_card_registry()
    assert reg.default_version == "sell-provisional-v1"
    v3 = reg.get_card("sell-provisional-v3")
    assert v3.provisional is True

    av_std = reg.quote_avatar_video(
        provider_duration_seconds=5, quality_tier="standard", aspect_ratio="9:16", version="sell-provisional-v3"
    )
    assert av_std.credits == 200 and not av_std.spec_key.endswith(":included")
    av_hi = reg.quote_avatar_video(
        provider_duration_seconds=5, quality_tier="high", aspect_ratio="9:16", version="sell-provisional-v3"
    )
    assert av_hi.credits == 325 and not av_hi.spec_key.endswith(":included")
    ls = reg.quote_lip_sync(provider_duration_seconds=4, version="sell-provisional-v3")
    assert ls.credits == 80 and not ls.spec_key.endswith(":included")
    dub = reg.quote_dubbing_tts(version="sell-provisional-v3")
    assert dub.credits == 8 and not dub.spec_key.endswith(":included")
    tr = reg.quote_translation(target_locale="en-US", version="sell-provisional-v3")
    assert tr.credits == 15 and not tr.spec_key.endswith(":included")
    assert reg.quote_mcp_workflow(workflow="avatar-product-direct", version="sell-provisional-v3").credits == 720
    assert reg.quote_mcp_workflow(workflow="multilingual-dubbing", version="sell-provisional-v3").credits == 120

    # v1 and v2 fail closed for B9 operations instead of silently falling to :included.
    for old_ver in ("sell-provisional-v1", "sell-provisional-v2"):
        with pytest.raises(SellPriceSpecNotFound):
            reg.quote_avatar_video(
                provider_duration_seconds=5, quality_tier="standard", aspect_ratio="9:16", version=old_ver
            )
        with pytest.raises(SellPriceSpecNotFound):
            reg.quote_translation(target_locale="en-US", version=old_ver)
