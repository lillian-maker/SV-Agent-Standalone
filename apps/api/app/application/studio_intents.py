"""One-sentence creation intent service (B3 / AD-4).

All extracted selling points from user text or media are ALWAYS persisted as
``status="proposed"`` and ``evidence_kind="user_assertion"``. Never calls paid LLMs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.direct_uploads import require_verified_uploads
from app.application.product_imports import ProductImportService
from app.application.products import FactCommand, ProductService
from app.application.studio_credits import estimate_studio_credits
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import derive_studio_project_status
from app.domain.video.stream_events import (
    EVENT_PROJECT_CREATED,
    build_project_created_payload,
)
from app.settings import settings

_CLAIM_SPLIT_RE = re.compile(r"[\r\n;；。!！?？]+")


class StudioIntentError(Exception):
    def __init__(self, code: str, status: int, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.status = status
        self.detail = detail


@dataclass(frozen=True, slots=True)
class CreationIntentResult:
    product_id: UUID | None
    project_id: UUID | None
    import_job_id: UUID | None
    next_step: str
    proposed_fact_count: int
    estimated_credits: int
    provisional: bool = True
    replication_job_id: UUID | None = None
    next_actions: tuple[str, ...] = ()


def extract_proposed_claims(idea_text: str, *, max_claims: int = 8) -> list[str]:
    """Deterministic zero-cost clause splitter; output is always unconfirmed proposals."""
    cleaned = idea_text.strip()
    if not cleaned:
        return []
    parts = [
        part.strip(" -•*·\t")
        for part in _CLAIM_SPLIT_RE.split(cleaned)
        if part.strip(" -•*·\t")
    ]
    seen: list[str] = []
    for part in parts:
        candidate = part[:500]
        if candidate not in seen:
            seen.append(candidate)
        if len(seen) >= max_claims:
            break
    if not seen:
        seen.append(cleaned[:500])
    return seen


def _draft_brief_for_scene(
    scene: SceneKey,
    *,
    title: str,
    target_duration_seconds: int,
    aspect_ratio: str,
    intent_kind: str,
    pending_product_id: UUID,
    selling_points: list[str],
    prompt_text: str,
) -> dict[str, object]:
    base: dict[str, object] = {
        "duration_seconds": target_duration_seconds,
        "aspect_ratio": aspect_ratio,
        "intent_kind": intent_kind,
        "pending_product_id": str(pending_product_id),
    }
    if scene is SceneKey.FAST_MODE:
        base["prompt"] = prompt_text[:500] or title[:200]
    else:
        # B8 item #10: NEVER copy proposed/unconfirmed selling points into brief.selling_points
        # or leak an unconfirmed claim verbatim via brief.product_name before seller confirmation.
        base["product_name"] = "待确认商品"
        base["selling_points"] = []
        base["usage_scene"] = "日常电商展示"
        base["tone"] = "简洁真诚"
    return base


async def submit_creation_intent(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    user_id: str | None,
    intent_kind: str,
    product_url: str | None,
    idea_text: str | None,
    upload_ids: list[UUID],
    target_duration_seconds: int,
    aspect_ratio: str,
    fast_mode: bool,
    idempotency_key: str,
    ssrf_guard: SsrfGuard,
) -> CreationIntentResult:
    """Create a product (proposed facts only) and a draft video project from one intent."""
    if intent_kind == "reference_video":
        if not settings.viral_replication_enabled:
            raise StudioIntentError(
                "INTENT_KIND_NOT_ENABLED",
                422,
                "Reference video creation is not enabled in this release.",
            )
        if len(upload_ids) != 1:
            raise StudioIntentError(
                "INTENT_INPUT_INVALID",
                422,
                "Exactly one verified reference_video upload_id is required.",
            )
        from app.application.viral_replication import (
            ViralReplicationError,
            ViralReplicationService,
        )
        from app.domain.billing.sell_price_card import get_default_sell_price_card_registry

        try:
            vr_job = await ViralReplicationService(session, tenant_id=tenant_id).create_job(
                reference_upload_id=upload_ids[0],
                target_duration_seconds=target_duration_seconds,
                aspect_ratio=aspect_ratio,
                language="zh-CN",
                created_by_user_id=user_id,
                idempotency_key=f"intent:{idempotency_key}"[:255],
            )
        except ViralReplicationError as exc:
            raise StudioIntentError(exc.code, exc.status, exc.detail) from exc
        reg = get_default_sell_price_card_registry()
        q_dec = reg.quote_viral_replication_decompose(version=vr_job.sell_price_card_version)
        q_adp = reg.quote_viral_replication_adapt(version=vr_job.sell_price_card_version)
        return CreationIntentResult(
            product_id=None,
            project_id=None,
            import_job_id=None,
            replication_job_id=vr_job.id,
            next_step="viral_replication_setup",
            next_actions=("confirm_rights_declaration", "select_product"),
            proposed_fact_count=0,
            estimated_credits=q_dec.credits + q_adp.credits,
            provisional=q_dec.provisional or q_adp.provisional,
        )

    scene = SceneKey.FAST_MODE if fast_mode else SceneKey.S1_PRODUCT_DIRECT
    default_shots = 5 if target_duration_seconds == 15 else 10
    estimate = estimate_studio_credits(
        target_duration_seconds=target_duration_seconds,
        aspect_ratio=aspect_ratio,
        shot_count=default_shots,
        quality_tier="standard",
        include_voiceover=True,
    )
    now = datetime.now(UTC)
    import_job_id: UUID | None = None
    product_id: UUID
    proposed_fact_count = 0
    project_title: str
    selling_points: list[str] = []
    prompt_text = ""

    if intent_kind == "product_url":
        raw_url = (product_url or "").strip()
        if not raw_url:
            raise StudioIntentError(
                "INTENT_INPUT_INVALID",
                422,
                "product_url is required when intent_kind is product_url.",
            )
        # Reuses existing SsrfGuard (blocks private/loopback/metadata/non-public IPs).
        validated = await ssrf_guard.validate(raw_url, strip_tracking=True)
        job = await ProductImportService(session).queue(
            url=validated.url,
            idempotency_key=f"intent:{idempotency_key}"[:255],
        )
        import_job_id = job.id
        product_id = job.source_id
        project_title = "待导入商品视频草稿"
        prompt_text = f"基于链接 {validated.url} 的商品短视频"
    elif intent_kind == "product_media":
        if not upload_ids:
            raise StudioIntentError(
                "INTENT_INPUT_INVALID",
                422,
                "At least one verified upload_id is required when intent_kind is product_media.",
            )
        uploads = await require_verified_uploads(
            session,
            tenant_id=tenant_id,
            upload_ids=upload_ids,
            allowed_purposes=frozenset({"product_image", "shot_media"}),
        )
        claims = extract_proposed_claims(idea_text or "")
        facts = [
            FactCommand(
                claim_type="feature",
                claim=claim,
                value={},
                evidence_kind="user_assertion",
                evidence_locator="studio-intent:product_media",
                evidence_excerpt=claim,
                confidence=Decimal(1),
            )
            for claim in claims
        ]
        product_title = (claims[0][:80] if claims else uploads[0].filename[:80]) or "图文商品草稿"
        # B8 item #17: keep project.title neutral before seller confirms proposed facts.
        project_title = (
            product_title if fast_mode else "图文商品视频草稿"
        )
        image_refs = tuple(f"/api/v1/uploads/{u.id}/file" for u in uploads)
        view = await ProductService(session).create_manual_product(
            title=product_title,
            description=idea_text.strip() if idea_text and idea_text.strip() else None,
            category_path=(),
            images=image_refs,
            price_amount=None,
            price_currency=None,
            facts=facts,
        )
        product_id = view.product_id
        proposed_fact_count = len(view.facts)
        # B8 item #10: keep proposed facts out of brief.selling_points until confirmed.
        selling_points = []
        prompt_text = idea_text.strip() if idea_text else project_title
    elif intent_kind == "idea_text":
        raw_idea = (idea_text or "").strip()
        if not raw_idea:
            raise StudioIntentError(
                "INTENT_INPUT_INVALID",
                422,
                "idea_text is required when intent_kind is idea_text.",
            )
        claims = extract_proposed_claims(raw_idea)
        facts = [
            FactCommand(
                claim_type="feature",
                claim=claim,
                value={},
                evidence_kind="user_assertion",
                evidence_locator="studio-intent:idea_text",
                evidence_excerpt=claim,
                confidence=Decimal(1),
            )
            for claim in claims
        ]
        product_title = claims[0][:80] if claims else raw_idea[:80]
        # B8 item #17: keep project.title neutral before seller confirms proposed facts.
        project_title = (
            product_title if fast_mode else "待确认商品视频草稿"
        )
        view = await ProductService(session).create_manual_product(
            title=product_title,
            description=raw_idea[:5000],
            category_path=(),
            images=(),
            price_amount=None,
            price_currency=None,
            facts=facts,
        )
        product_id = view.product_id
        proposed_fact_count = len(view.facts)
        # B8 item #10: keep proposed facts out of brief.selling_points until confirmed.
        selling_points = []
        prompt_text = raw_idea
    else:
        raise StudioIntentError(
            "INTENT_INPUT_INVALID",
            422,
            f"Unsupported intent_kind: {intent_kind}",
        )

    brief = _draft_brief_for_scene(
        scene,
        title=project_title,
        target_duration_seconds=target_duration_seconds,
        aspect_ratio=aspect_ratio,
        intent_kind=intent_kind,
        pending_product_id=product_id,
        selling_points=selling_points,
        prompt_text=prompt_text,
    )
    if intent_kind == "product_media":
        brief["verified_upload_ids"] = [str(uid) for uid in upload_ids]
        brief["product_images"] = [f"/api/v1/uploads/{uid}/file" for uid in upload_ids]

    project = VideoProject.create(
        scene=scene,
        title=project_title,
        brief=brief,
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
        created_by_user_id=user_id,
        target_duration_seconds=target_duration_seconds,
        sell_price_card_version=settings.sell_price_card_version,
    )
    await VideoProjectRepository(session, tenant_id=tenant_id).add(project)
    await VideoShotRepository(session, tenant_id=tenant_id).append_stream_event(
        project.id,
        EVENT_PROJECT_CREATED,
        build_project_created_payload(
            title=project.title,
            status=derive_studio_project_status(project, ()).value,
            target_duration_seconds=target_duration_seconds,
            aspect_ratio=aspect_ratio,
            shot_count=0,
            storyboard_id=None,
        ),
        occurred_at=now,
    )

    return CreationIntentResult(
        product_id=product_id,
        project_id=project.id,
        import_job_id=import_job_id,
        next_step="confirm_facts",
        proposed_fact_count=proposed_fact_count,
        estimated_credits=estimate.estimated_credits,
        provisional=estimate.provisional,
    )
