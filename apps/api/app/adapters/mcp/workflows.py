"""Workflow catalog exposed through the closed `/mcp/v1` orchestration tools."""

from __future__ import annotations

from typing import Any

from app.domain.billing.sell_price_card import get_default_sell_price_card_registry


def get_workflow_unit_credits(slug: str, *, version: str | None = None) -> int:
    """Resolve MCP workflow unit credits from the versioned sell price card (B4 / AD-6)."""
    return get_default_sell_price_card_registry(version_override=version).quote_mcp_workflow(
        workflow=slug,
        version=version,
    ).credits


def _build_workflow_catalog() -> tuple[dict[str, Any], ...]:
    items = (
    {
        "slug": "s1-product-direct",
        "scene": "product_direct",
        "name_zh": "商品直出短视频",
        "name_en": "Product Direct Short Video",
        "result_unit": "video_project",
        "unit_credits": 0,
        "status": "active",
        "available": True,
        "inputs": {"required": ["product_name", "selling_points"], "optional": ["language"]},
        "deliverables": ["final.mp4", "captions.srt", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["技术质检失败且无外部付费提交时不计费。"],
        "appeal_rules": "交付后 7 天内可发起申诉并附最多 5 张 <=5 MB 图片。",
    },
    {
        "slug": "s2-brand-campaign",
        "scene": "brand_campaign",
        "name_zh": "品牌战役短视频",
        "name_en": "Brand Campaign Short Video",
        "result_unit": "video_project",
        "unit_credits": 12,
        "status": "active",
        "available": True,
        "inputs": {"required": ["campaign_theme", "key_message"], "optional": ["brand_name"]},
        "deliverables": ["final.mp4", "captions.srt", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["未通过脚本前置校验时不触发视频生成。"],
        "appeal_rules": "交付后 7 天内可发起申诉。",
    },
    {
        "slug": "s3-influencer-remix",
        "scene": "influencer_remix",
        "name_zh": "达人动作二创短视频",
        "name_en": "Influencer Remix Short Video",
        "result_unit": "video_project",
        "unit_credits": 14,
        "status": "active",
        "available": True,
        "inputs": {"required": ["product_name"], "optional": ["motion_video_url"]},
        "deliverables": ["final.mp4", "captions.srt", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["未授权或无法访问的参考视频在执行前拦截。"],
        "appeal_rules": "交付后 7 天内可发起申诉。",
    },
    {
        "slug": "s4-live-shoot",
        "scene": "live_shoot_to_video",
        "name_zh": "实拍转成片短视频",
        "name_en": "Live Shoot to Video",
        "result_unit": "video_project",
        "unit_credits": 10,
        "status": "active",
        "available": True,
        "inputs": {"required": ["product_name", "scene"], "optional": ["story_direction"]},
        "deliverables": ["final.mp4", "captions.srt", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["素材探针失败时不计费。"],
        "appeal_rules": "交付后 7 天内可发起申诉。",
    },
    {
        "slug": "s5-brand-vlog",
        "scene": "brand_vlog",
        "name_zh": "品牌 Vlog 短视频",
        "name_en": "Brand Vlog Short Video",
        "result_unit": "video_project",
        "unit_credits": 15,
        "status": "active",
        "available": True,
        "inputs": {"required": ["brand_name", "story_direction"], "optional": ["tone"]},
        "deliverables": ["final.mp4", "captions.srt", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["技术质检失败且无外部付费提交时不计费。"],
        "appeal_rules": "交付后 7 天内可发起申诉。",
    },
    {
        "slug": "fast-draft",
        "scene": "fast_mode",
        "name_zh": "快速成片草稿",
        "name_en": "Fast Draft Video",
        "result_unit": "video_project",
        "unit_credits": 5,
        "status": "active",
        "available": True,
        "inputs": {"required": ["prompt"], "optional": ["duration_seconds"]},
        "deliverables": ["final.mp4", "review.json"],
        "large_media_note": "Videos up to 200 MiB use POST /api/v1/video-projects/{project_id}/assets.",
        "non_charging_rules": ["仅按实际成功提交步骤核算。"],
        "appeal_rules": "交付后 7 天内可发起申诉。",
    },
    {
        "slug": "video-quality-review",
        "scene": "quality_review",
        "name_zh": "13 项视频技术质检",
        "name_en": "13-Check Video Technical Review",
        "result_unit": "review_report",
        "unit_credits": 0,
        "status": "active",
        "available": True,
        "inputs": {"required": ["project_id"], "optional": []},
        "deliverables": ["review.json"],
        "large_media_note": "Read-only inspection of an existing video project.",
        "non_charging_rules": ["只读质检不收取 credits。"],
        "appeal_rules": "如对质检结论有异议可附说明复核。",
    },
    {
        "slug": "script-fact-validation",
        "scene": "fact_validation",
        "name_zh": "脚本事实校验",
        "name_en": "Script Fact Validation",
        "result_unit": "validation_report",
        "unit_credits": 0,
        "status": "active",
        "available": True,
        "inputs": {"required": ["script_text"], "optional": ["product_id"]},
        "deliverables": ["validation_findings.json"],
        "large_media_note": "Read-only validation against confirmed/locked facts.",
        "non_charging_rules": ["只读事实校验不收取 credits。"],
        "appeal_rules": "支持补充确认事实后重新校验。",
    },
    )
    registry = get_default_sell_price_card_registry()
    resolved: list[dict[str, Any]] = []
    for entry in items:
        item = dict(entry)
        item["unit_credits"] = registry.quote_mcp_workflow(workflow=str(item["slug"])).credits
        resolved.append(item)
    return tuple(resolved)


WORKFLOW_CATALOG: tuple[dict[str, Any], ...] = _build_workflow_catalog()

WORKFLOW_BY_SLUG: dict[str, dict[str, Any]] = {
    item["slug"]: item for item in WORKFLOW_CATALOG
}
