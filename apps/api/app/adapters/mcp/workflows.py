"""Workflow catalog constants aligned with `Sage-Native-soul` and scene keys."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.domain.billing.price_card import PriceCardError
from app.domain.billing.sell_price_card import (
    SellPriceSpecNotFound,
    SellQuote,
    get_default_sell_price_card_registry,
)
from app.domain.video.scenes import SceneKey

IDEMPOTENCY_WINDOW = timedelta(hours=24)


def get_workflow_unit_credits(slug: str, *, version: str | None = None) -> int:
    """Resolve MCP workflow unit credits from the versioned sell price card (B4 / AD-6)."""
    return quote_workflow_from_sell_card(slug, version=version).credits


def quote_workflow_from_sell_card(slug: str, *, version: str | None = None) -> SellQuote:
    """Resolve SellQuote (version, provisional flag, credits) dynamically from SellPriceCardRegistry."""
    return get_default_sell_price_card_registry(version_override=version).quote_mcp_workflow(
        workflow=slug,
        version=version,
    )


def _build_workflow_catalog() -> tuple[dict[str, Any], ...]:
    items = (
    {
        "slug": "s1-product-direct",
        "scene": "product_direct",
        "scene_key": SceneKey.S1_PRODUCT_DIRECT,
        "name_zh": "商品直出短视频",
        "name_en": "Product Direct Short Video",
        "result_unit": "video_project",
        "unit_credits": 0,
        "status": "active",
        "available": True,
        "provisional": True,
        "inputs": {
            "required": ["product_id", "product_name", "selling_points"],
            "optional": ["usage_scene", "tone", "language", "context_pointers"],
        },
        "deliverables": ["final.mp4", "delivery.sagepack", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["技术评审不通过且无结果不明预扣时按规则免扣；未确认卖点在运行前阻断且不计费。"],
        "non_charging_rules_en": [
            "Technical review failures waive settled charges under daily limits; unconfirmed selling points are blocked prior to charging."
        ],
        "appeal_rules": "交付后 72 小时（3 天）内可发起申诉并附最多 5 张 <=5 MB 图片。",
        "appeal_rules_en": "Appeals may be filed within 72 hours (3 days) of delivery with up to 5 images (<=5 MB each).",
    },
    {
        "slug": "s2-brand-campaign",
        "scene": "brand_campaign",
        "scene_key": SceneKey.S2_BRAND_CAMPAIGN,
        "name_zh": "品牌战役短视频",
        "name_en": "Brand Campaign Short Video",
        "result_unit": "video_project",
        "unit_credits": 560,
        "status": "active",
        "available": True,
        "provisional": True,
        "inputs": {
            "required": ["product_id", "campaign_theme", "key_message"],
            "optional": ["brand_package", "target_audience", "context_pointers"],
        },
        "deliverables": ["final.mp4", "delivery.sagepack", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["未通过脚本与事实校验前不触发视频生成。"],
        "non_charging_rules_en": [
            "No video generation is dispatched before script and confirmed-fact validation pass."
        ],
        "appeal_rules": "交付后 72 小时（3 天）内可发起申诉。",
        "appeal_rules_en": "Appeals may be filed within 72 hours (3 days) of delivery.",
    },
    {
        "slug": "s3-influencer-remix",
        "scene": "influencer_remix",
        "scene_key": SceneKey.S3_INFLUENCER_REMIX,
        "name_zh": "达人动作二创短视频",
        "name_en": "Influencer Remix Short Video",
        "result_unit": "video_project",
        "unit_credits": 620,
        "status": "active",
        "available": True,
        "provisional": True,
        "inputs": {
            "required": ["product_id", "product_name"],
            "optional": ["motion_video_url", "cta_text", "context_pointers"],
        },
        "deliverables": ["final.mp4", "delivery.sagepack", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["未授权或无法访问的参考视频在执行前拦截。"],
        "non_charging_rules_en": ["Unauthorized or unreachable reference videos are rejected before execution."],
        "appeal_rules": "交付后 72 小时（3 天）内可发起申诉。",
        "appeal_rules_en": "Appeals may be filed within 72 hours (3 days) of delivery.",
    },
    {
        "slug": "s4-live-shoot",
        "scene": "live_shoot_to_video",
        "scene_key": SceneKey.S4_LIVE_SHOOT,
        "name_zh": "实拍转成片短视频",
        "name_en": "Live Shoot to Video",
        "result_unit": "video_project",
        "unit_credits": 520,
        "status": "active",
        "available": True,
        "provisional": True,
        "inputs": {
            "required": ["product_id", "product_name", "brand_package"],
            "optional": ["story_direction", "cta_text", "context_pointers"],
        },
        "deliverables": ["final.mp4", "delivery.sagepack", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["素材探针失败时不计费。"],
        "non_charging_rules_en": ["Probe failures incur zero charges."],
        "appeal_rules": "交付后 72 小时（3 天）内可发起申诉。",
        "appeal_rules_en": "Appeals may be filed within 72 hours (3 days) of delivery.",
    },
    {
        "slug": "s5-brand-vlog",
        "scene": "brand_vlog",
        "scene_key": SceneKey.S5_BRAND_VLOG,
        "name_zh": "品牌 Vlog 短视频",
        "name_en": "Brand Vlog Short Video",
        "result_unit": "video_project",
        "unit_credits": 680,
        "status": "active",
        "available": True,
        "provisional": True,
        "inputs": {
            "required": ["product_id", "product_sku", "story_direction"],
            "optional": ["model_identity", "scene", "context_pointers"],
        },
        "deliverables": ["final.mp4", "delivery.sagepack", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["技术评审不通过且无外部未知提交时按规则免扣。"],
        "non_charging_rules_en": ["Technical review failures waive eligible settled charges."],
        "appeal_rules": "交付后 72 小时（3 天）内可发起申诉。",
        "appeal_rules_en": "Appeals may be filed within 72 hours (3 days) of delivery.",
    },
    {
        "slug": "fast-draft",
        "scene": "fast_mode",
        "scene_key": SceneKey.FAST_MODE,
        "name_zh": "快速成片草稿",
        "name_en": "Fast Draft Video",
        "result_unit": "video_project",
        "unit_credits": 100,
        "status": "active",
        "available": True,
        "provisional": True,
        "inputs": {"required": ["prompt"], "optional": ["duration_seconds", "context_pointers"]},
        "deliverables": ["final.mp4", "delivery.sagepack", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["仅按实际成功提交步骤核算，无人工闸门自动跑完。"],
        "non_charging_rules_en": [
            "Charges reflect settled generation steps only; fast-draft executes end-to-end without human gates."
        ],
        "appeal_rules": "交付后 72 小时（3 天）内可发起申诉。",
        "appeal_rules_en": "Appeals may be filed within 72 hours (3 days) of delivery.",
    },
    {
        "slug": "video-quality-review",
        "scene": "quality_review",
        "scene_key": None,
        "name_zh": "13 项视频技术质检",
        "name_en": "13-Check Video Technical Review",
        "result_unit": "review_report",
        "unit_credits": 0,
        "status": "active",
        "available": True,
        "provisional": True,
        "inputs": {"required": ["project_id"], "optional": []},
        "deliverables": ["review.json"],
        "large_media_note": "Read-only inspection of an existing video project.",
        "non_charging_rules": ["只读质检不收取 credits。"],
        "non_charging_rules_en": ["Read-only technical inspection charges 0 credits."],
        "appeal_rules": "如对质检结论有异议可附说明复核。",
        "appeal_rules_en": "Appeals may request manual review within 72 hours.",
    },
    {
        "slug": "script-fact-validation",
        "scene": "fact_validation",
        "scene_key": None,
        "name_zh": "脚本事实校验",
        "name_en": "Script Fact Validation",
        "result_unit": "validation_report",
        "unit_credits": 0,
        "status": "active",
        "available": True,
        "provisional": True,
        "inputs": {"required": ["script_text"], "optional": ["product_id"]},
        "deliverables": ["validation_findings.json"],
        "large_media_note": "Read-only validation against confirmed/locked facts.",
        "non_charging_rules": ["只读事实校验不收取 credits。"],
        "non_charging_rules_en": ["Read-only fact validation charges 0 credits."],
        "appeal_rules": "支持补充确认事实后重新校验。",
        "appeal_rules_en": "Re-validate after confirming product facts in Web Studio.",
    },
    {
        "slug": "avatar-product-direct",
        "scene": "product_direct",
        "scene_key": SceneKey.S1_PRODUCT_DIRECT,
        "name_zh": "数字人商品直出短视频",
        "name_en": "Avatar Product Direct Short Video",
        "result_unit": "video_project",
        "unit_credits": 720,
        "status": "active",
        "available": False,
        "provisional": True,
        "inputs": {
            "required": ["product_id", "product_name", "selling_points", "avatar_asset_id", "voice_asset_id", "target_region"],
            "optional": ["locale", "visible_ai_badge", "acknowledge_disclosure_responsibility", "context_pointers"],
        },
        "deliverables": ["final.mp4", "delivery.sagepack", "review.json"],
        "large_media_note": "Requires approved platform-licensed avatar asset; tenant uploads disabled.",
        "non_charging_rules": ["授权校验失败在报价与预扣前阻断，零扣费并落审计。"],
        "non_charging_rules_en": ["Unauthorized avatar/voice assets are blocked prior to quoting and charging with audit trail."],
        "appeal_rules": "交付后 72 小时（3 天）内可发起申诉。",
        "appeal_rules_en": "Appeals may be filed within 72 hours (3 days) of delivery.",
    },
    {
        "slug": "multilingual-dubbing",
        "scene": "product_direct",
        "scene_key": SceneKey.S1_PRODUCT_DIRECT,
        "name_zh": "多语言配音派生视频",
        "name_en": "Multilingual Dubbing Derived Video",
        "result_unit": "video_project",
        "unit_credits": 120,
        "status": "active",
        "available": False,
        "provisional": True,
        "inputs": {
            "required": ["project_id", "target_locale", "target_region", "voice_asset_id"],
            "optional": ["avatar_asset_id", "derivation_mode", "visible_ai_badge", "acknowledge_disclosure_responsibility", "context_pointers"],
        },
        "deliverables": ["final.mp4", "delivery.sagepack", "review.json"],
        "large_media_note": "First batch supports zh-CN and en-US only; fact translations must be human-confirmed.",
        "non_charging_rules": ["译文未经人工确认或音色未获授权时阻断，零扣费。"],
        "non_charging_rules_en": ["Blocked at 0 credits when translations lack human confirmation or voice license is invalid."],
        "appeal_rules": "交付后 72 小时（3 天）内可发起申诉。",
        "appeal_rules_en": "Appeals may be filed within 72 hours (3 days) of delivery.",
    },
    )
    from app.settings import settings

    registry = get_default_sell_price_card_registry()
    b9_slugs = {"avatar-product-direct", "multilingual-dubbing"}
    resolved: list[dict[str, Any]] = []
    for entry in items:
        item = dict(entry)
        ver = settings.avatar_dubbing_sell_price_card_version if item["slug"] in b9_slugs else None
        if item["slug"] in b9_slugs and not settings.studio_feature_avatar_dubbing:
            try:
                sq = registry.quote_mcp_workflow(workflow=str(item["slug"]), version=ver)
                item["unit_credits"] = sq.credits
                item["price_card_version"] = sq.version
                item["provisional"] = sq.provisional
            except (PriceCardError, SellPriceSpecNotFound):
                # Dynamic override catalogs without v3 must not break disabled B9 catalog listing.
                item["price_card_version"] = ver or registry.default_version
            item["available"] = False
            resolved.append(item)
            continue
        sq = registry.quote_mcp_workflow(workflow=str(item["slug"]), version=ver)
        item["unit_credits"] = sq.credits
        item["price_card_version"] = sq.version
        item["provisional"] = sq.provisional
        if item["slug"] in b9_slugs:
            item["available"] = bool(settings.studio_feature_avatar_dubbing)
        resolved.append(item)
    return tuple(resolved)


def list_workflow_catalog(*, version: str | None = None) -> tuple[dict[str, Any], ...]:
    """Build workflow catalog resolved against current SellPriceCardRegistry settings."""
    from app.settings import settings

    registry = get_default_sell_price_card_registry(version_override=version)
    b9_slugs = {"avatar-product-direct", "multilingual-dubbing"}
    resolved: list[dict[str, Any]] = []
    for entry in WORKFLOW_CATALOG:
        item = dict(entry)
        ver = (
            version
            if version is not None
            else (
                settings.avatar_dubbing_sell_price_card_version
                if item["slug"] in b9_slugs
                else None
            )
        )
        if item["slug"] in b9_slugs and not settings.studio_feature_avatar_dubbing:
            try:
                sq = registry.quote_mcp_workflow(workflow=str(item["slug"]), version=ver)
                item["unit_credits"] = sq.credits
                item["price_card_version"] = sq.version
                item["provisional"] = sq.provisional
            except (PriceCardError, SellPriceSpecNotFound):
                # Dynamic override catalogs without v3 must not break disabled B9 catalog listing.
                item["price_card_version"] = ver or registry.default_version
            item["available"] = False
            resolved.append(item)
            continue
        sq = registry.quote_mcp_workflow(workflow=str(item["slug"]), version=ver)
        item["unit_credits"] = sq.credits
        item["price_card_version"] = sq.version
        item["provisional"] = sq.provisional
        if item["slug"] in b9_slugs:
            item["available"] = bool(settings.studio_feature_avatar_dubbing)
        resolved.append(item)
    return tuple(resolved)


def get_workflow_by_slug(slug: str, *, version: str | None = None) -> dict[str, Any] | None:
    """Look up a single workflow entry hydrated with current SellPriceCardRegistry quote."""
    from app.settings import settings

    base = WORKFLOW_BY_SLUG.get(slug)
    if base is None:
        return None
    b9_slugs = {"avatar-product-direct", "multilingual-dubbing"}
    ver = (
        version
        if version is not None
        else (settings.avatar_dubbing_sell_price_card_version if slug in b9_slugs else None)
    )
    sq = quote_workflow_from_sell_card(slug, version=ver)
    item = dict(base)
    item["unit_credits"] = sq.credits
    item["price_card_version"] = sq.version
    item["provisional"] = sq.provisional
    if slug in b9_slugs:
        item["available"] = bool(settings.studio_feature_avatar_dubbing)
    return item


WORKFLOW_CATALOG: tuple[dict[str, Any], ...] = _build_workflow_catalog()

WORKFLOW_BY_SLUG: dict[str, dict[str, Any]] = {
    item["slug"]: item for item in WORKFLOW_CATALOG
}


def localize_workflow_summary(wf: dict[str, Any], *, lang: str) -> dict[str, Any]:
    use_en = lang == "en"
    return {
        "slug": wf["slug"],
        "scene": wf["scene"],
        "name": wf["name_en"] if use_en else wf["name_zh"],
        "name_zh": wf["name_zh"],
        "name_en": wf["name_en"],
        "result_unit": wf["result_unit"],
        "unit_credits": wf["unit_credits"],
        "price_card_version": wf["price_card_version"],
        "provisional": bool(wf.get("provisional", True)),
        "status": wf["status"],
        "available": wf["available"],
    }


def localize_workflow_description(wf: dict[str, Any], *, lang: str) -> dict[str, Any]:
    use_en = lang == "en"
    return {
        "slug": wf["slug"],
        "scene": wf["scene"],
        "name": wf["name_en"] if use_en else wf["name_zh"],
        "name_zh": wf["name_zh"],
        "name_en": wf["name_en"],
        "result_unit": wf["result_unit"],
        "unit_credits": wf["unit_credits"],
        "price_card_version": wf["price_card_version"],
        "provisional": bool(wf.get("provisional", True)),
        "inputs": wf["inputs"],
        "deliverables": wf["deliverables"],
        "large_media_note": wf["large_media_note"],
        "non_charging_rules": wf["non_charging_rules_en"] if use_en else wf["non_charging_rules"],
        "appeal_rules": wf["appeal_rules_en"] if use_en else wf["appeal_rules"],
    }
