"""Seller-facing Web Studio storyboard generation wrapper routes (FACC-FIX-P).

Provides two _WEB_ONLY sanitized endpoints:
- POST /api/v1/studio/storyboard-generations (202 Accepted)
- GET  /api/v1/studio/storyboard-generations/{job_id} (200 OK)

Never exposes provider, model, prompt_contract_version, digests, internal actor_kind,
cost figures, or raw upstream error_detail.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import (
    JobRecord,
    ProductFactRecord,
    ProductSnapshotRecord,
    ProductSourceRecord,
    ScriptVersionRecord,
    StoryboardVersionRecord,
)
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.repositories import ProductRepository, ScriptRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.application.generations import (
    AudienceProfileUnsupportedError,
    CreativePatternNotFoundError,
    DurationNotSupportedError,
    FactSelectionInvalidError,
    FactsNotReadyError,
    GenerationCommand,
    GenerationIdempotencyConflictError,
    GenerationProductNotFoundError,
    GenerationService,
    LanguageNotSupportedError,
)
from app.application.outbox import publish_job_outbox
from app.application.storyboard_reviews import StoryboardNotFoundError, StoryboardReviewService
from app.application.studio_idempotency import (
    StudioIdempotencyConflictError,
    lookup_idempotency_record,
    store_idempotency_record,
)
from app.application.studio_limits import (
    BUCKET_STUDIO_HIGH_COST,
    RateLimitExceededError,
    enforce_tenant_rate_limit_committed,
)
from app.application.tenant_quotas import TenantQuotaService
from app.domain.products.entities import FactStatus
from app.domain.sage_contracts.error_codes import ERROR_CODE_MAPPINGS
from app.domain.scripts.audience import AudienceProfileKey
from app.domain.scripts.models import ScriptDraft
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import derive_studio_project_status
from app.domain.video.stream_events import EVENT_PROJECT_CREATED, build_project_created_payload
from app.ports.tenant_quota import QuotaExceededError
from app.settings import settings
from app.worker.tasks import dispatch_job

LOGGER = logging.getLogger(__name__)
router = APIRouter(tags=["studio"])
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]

AspectRatioLiteral = Literal["9:16", "16:9", "1:1"]
GenerationStateLiteral = Literal[
    "queued", "generating", "validating", "succeeded", "failed", "validation_failed"
]

_SELLER_JOB_ERROR_MESSAGES: dict[str, str] = {
    "FACTS_NOT_READY": "部分已选卖点不再是已确认或已锁定状态，请返回商品页确认后再试。",
    "COST_CAP_EXCEEDED": "当前项目内脚本与分镜累计调用已达安全上限，本次未继续执行且未额外扣点。",
    "QUOTA_DAILY_CREDITS_EXCEEDED": "今日可用额度已达上限，本次未扣点。",
    "QUOTA_MONTHLY_CREDITS_EXCEEDED": "本月可用额度已达上限，本次未扣点。",
    "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED": "当前账户单次生成额度已停用，本次未扣点。",
    "PROJECT_CANCELLED": "关联草稿项目已取消，无法继续生成分镜。",
    "PROJECT_ARCHIVED": "关联草稿项目已归档，无法继续生成分镜。",
    "DRAFT_PROJECT_ALREADY_PROMOTED": "该草稿项目已转正为正式项目，请前往新项目查看。",
    "RATE_LIMITED": "操作过于频繁，请稍后再试。",
    "STUDIO_RATE_LIMITED": "操作过于频繁，请稍后再试。",
    "PAID_CALLS_DISABLED": "生成服务暂不可用，请稍后再试，本次未扣点。",
    "PLATFORM_CREDENTIALS_DISABLED": "生成服务暂不可用，请稍后再试，本次未扣点。",
    "PROVIDER_MISCONFIGURED": "生成服务暂不可用，请稍后再试，本次未扣点。",
    "GENERATION_FAILED": "分镜生成未完成，本次未扣点，请稍后重试。",
}


def _utc_iso(dt: datetime | None) -> str:
    ref = dt or datetime.now(UTC)
    return ref.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _seller_error_message(error_code: str | None) -> str | None:
    if not error_code:
        return None
    if error_code in _SELLER_JOB_ERROR_MESSAGES:
        return _SELLER_JOB_ERROR_MESSAGES[error_code]
    mapping = ERROR_CODE_MAPPINGS.get(error_code)
    if mapping is not None and mapping.seller_message:
        return mapping.seller_message
    return "分镜生成未完成，本次未扣点，请稍后重试。"


def _actor_id(ctx: AccountContextDependency) -> str | None:
    return ctx.user_id


class StudioStoryboardGenerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    project_id: UUID | None = None
    target_duration_seconds: Literal[15, 30] = 15
    aspect_ratio: AspectRatioLiteral = "9:16"
    language: Literal["zh-CN", "en"] = "zh-CN"
    audience: AudienceProfileKey = "general"
    creative_pattern_key: str = Field(default="problem_solution", min_length=1, max_length=64)
    selected_fact_ids: list[UUID] | None = None


class StudioStoryboardGenerationOutput(BaseModel):
    job_id: UUID
    project_id: UUID
    product_id: UUID
    state: GenerationStateLiteral
    storyboard_id: UUID | None = None
    error_code: str | None = None
    error_message: str | None = None
    credits_charged: int = 0
    provisional: bool = True
    created_at: str
    updated_at: str


class StudioStoryboardBoundFactItem(BaseModel):
    fact_id: UUID
    claim: str
    status: Literal["proposed", "confirmed", "rejected", "locked"]


class StudioStoryboardShotPreview(BaseModel):
    position: int
    phase_key: str
    duration_seconds: int
    visual_prompt: str
    voiceover_text: str
    caption_text: str
    bound_facts: list[StudioStoryboardBoundFactItem]


class StudioStoryboardPreviewOutput(BaseModel):
    id: UUID
    product_id: UUID
    approval_status: Literal["unreviewed", "approved", "rejected", "stale"]
    target_duration_seconds: Literal[15, 30]
    language: Literal["zh-CN", "en"]
    titles: list[str]
    shots: list[StudioStoryboardShotPreview]
    stale_fact_ids: list[UUID]
    created_at: str


class StudioStoryboardGenerationDetailOutput(StudioStoryboardGenerationOutput):
    storyboard: StudioStoryboardPreviewOutput | None = None


def _raise_rate_limit(exc: RateLimitExceededError) -> ApiProblem:
    return ApiProblem(
        status=429,
        code=exc.code,
        title="Rate limit exceeded",
        detail=exc.detail,
        headers={"Retry-After": str(exc.retry_after_seconds)},
    )


def _raise_quota(exc: QuotaExceededError) -> ApiProblem:
    headers = {"Retry-After": str(exc.retry_after_seconds)} if exc.retry_after_seconds else None
    return ApiProblem(
        status=exc.http_status,
        code=exc.code,
        title="Quota limit reached",
        detail=_seller_error_message(exc.code) or "Quota limit reached.",
        headers=headers,
    )


def _normalize_job_state(raw: str) -> GenerationStateLiteral:
    if raw in {"queued", "generating", "validating", "succeeded", "failed", "validation_failed"}:
        return raw  # type: ignore[return-value]
    return "failed"


@router.post(
    "/api/v1/studio/storyboard-generations",
    response_model=StudioStoryboardGenerationOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_studio_storyboard_generation(
    payload: StudioStoryboardGenerationInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> StudioStoryboardGenerationOutput | JSONResponse:
    req_dump = payload.model_dump(mode="json")
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_HIGH_COST,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="studio_storyboard_generation",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                st, body = cached
                return JSONResponse(status_code=st, content=body)

            # Enforce B8 tenant credit quota even for 0-credit :included script LLM calls.
            await PointsLedgerRepository(
                session, tenant_id=account_context.tenant_id
            ).lock_tenant_account()
            await TenantQuotaService(
                session, tenant_id=account_context.tenant_id
            ).enforce_included_operation_quota(
                project_id=payload.project_id,
                channel="studio",
            )

            products = ProductRepository(session, tenant_id=account_context.tenant_id)
            snapshot = await products.get_latest_snapshot(payload.product_id)
            if snapshot is None:
                raise ApiProblem(
                    status=404,
                    code="PRODUCT_NOT_FOUND",
                    title="Product not found",
                    detail="The requested product does not exist.",
                )

            all_facts = list(await products.list_facts(snapshot.id))
            non_promo = [f for f in all_facts if f.claim_type != "promotion"]
            eligible_ids = [
                f.id for f in non_promo if f.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
            ]
            if payload.selected_fact_ids is not None:
                selected_ids = list(payload.selected_fact_ids)
                if not selected_ids:
                    raise FactsNotReadyError("No confirmed facts selected.")
                selected_set = set(selected_ids)
                excluded_ids = [f.id for f in non_promo if f.id not in selected_set]
            else:
                if not eligible_ids:
                    raise FactsNotReadyError("No confirmed non-promotion facts available.")
                selected_ids = eligible_ids
                selected_set = set(selected_ids)
                excluded_ids = [f.id for f in non_promo if f.id not in selected_set]

            project_repo = VideoProjectRepository(session, tenant_id=account_context.tenant_id)
            shot_repo = VideoShotRepository(session, tenant_id=account_context.tenant_id)
            now = datetime.now(UTC)

            if payload.project_id is not None:
                draft = await project_repo.get_for_update(payload.project_id)
                if draft is None:
                    raise ApiProblem(
                        status=404,
                        code="VIDEO_PROJECT_NOT_FOUND",
                        title="Project not found",
                        detail="The requested draft project does not exist.",
                    )
                if draft.cancelled_at is not None or draft.cancel_requested_at is not None:
                    raise ApiProblem(
                        status=409,
                        code="PROJECT_CANCELLED",
                        title="Project cancelled",
                        detail="This project was cancelled and cannot generate a storyboard.",
                    )
                promoted_id = (
                    draft.brief.get("promoted_to_project_id")
                    if isinstance(draft.brief, dict)
                    else None
                )
                if isinstance(promoted_id, str) and promoted_id.strip():
                    raise ApiProblem(
                        status=409,
                        code="DRAFT_PROJECT_ALREADY_PROMOTED",
                        title="Draft already promoted",
                        detail="This draft project has already been promoted to an active project.",
                        extensions={"promoted_to_project_id": promoted_id.strip()},
                    )
                if draft.archived_at is not None:
                    raise ApiProblem(
                        status=409,
                        code="PROJECT_ARCHIVED",
                        title="Project archived",
                        detail="This project is archived and cannot generate a storyboard.",
                    )
                if draft.source_storyboard_version_id is not None:
                    raise ApiProblem(
                        status=409,
                        code="DRAFT_PROJECT_ALREADY_PROMOTED",
                        title="Project already bound",
                        detail="This project is already bound to a storyboard.",
                        extensions={"promoted_to_project_id": str(draft.id)},
                    )
                existing_shots = await shot_repo.list_shots(draft.id)
                if existing_shots:
                    raise ApiProblem(
                        status=409,
                        code="STORYBOARD_CONFLICT",
                        title="Project already has shots",
                        detail="Remove existing shots before generating a new storyboard on this draft.",
                    )
                pending_pid = (
                    draft.brief.get("pending_product_id")
                    if isinstance(draft.brief, dict)
                    else None
                )
                if pending_pid and str(pending_pid) != str(payload.product_id):
                    raise ApiProblem(
                        status=409,
                        code="STORYBOARD_BINDING_MISMATCH",
                        title="Product mismatch",
                        detail="The specified product does not match this draft project.",
                    )
                target_duration = int(payload.target_duration_seconds)
                aspect_ratio = payload.aspect_ratio
                draft_language = payload.language
            else:
                target_duration = int(payload.target_duration_seconds)
                aspect_ratio = payload.aspect_ratio
                draft_language = payload.language
                brief: dict[str, object] = {
                    "duration_seconds": target_duration,
                    "aspect_ratio": aspect_ratio,
                    "language": draft_language,
                    "intent_kind": "product_manual",
                    "pending_product_id": str(payload.product_id),
                    "product_name": snapshot.title[:200],
                    "selling_points": [],
                    "usage_scene": "日常电商展示",
                    "tone": "简洁真诚",
                }
                draft = VideoProject.create(
                    scene=SceneKey.S1_PRODUCT_DIRECT,
                    title=snapshot.title[:200] or "待确认商品视频草稿",
                    brief=brief,
                    now=now,
                    fact_binding_mode=FactBindingMode.EXEMPT,
                    created_by_user_id=_actor_id(account_context),
                    target_duration_seconds=target_duration,
                    sell_price_card_version=settings.sell_price_card_version,
                )
                await project_repo.add(draft)
                await shot_repo.append_stream_event(
                    draft.id,
                    EVENT_PROJECT_CREATED,
                    build_project_created_payload(
                        title=draft.title,
                        status=derive_studio_project_status(draft, ()).value,
                        target_duration_seconds=target_duration,
                        aspect_ratio=aspect_ratio,
                        shot_count=0,
                        storyboard_id=None,
                    ),
                    occurred_at=now,
                )

            queued = await GenerationService(
                session, tenant_id=account_context.tenant_id
            ).queue(
                product_id=payload.product_id,
                idempotency_key=f"studio-sb:{idempotency_key}"[:255],
                command=GenerationCommand(
                    target_duration_seconds=target_duration,
                    language=draft_language,
                    audience=payload.audience,
                    creative_pattern_key=payload.creative_pattern_key,
                    selected_fact_ids=tuple(selected_ids),
                    excluded_fact_ids=tuple(excluded_ids),
                    studio_context={
                        "project_id": str(draft.id),
                        "product_id": str(payload.product_id),
                        "auto_create_storyboard": True,
                        "sell_price_card_version": draft.sell_price_card_version
                        or settings.sell_price_card_version,
                    },
                ),
                provider=settings.script_provider,
                model="deterministic-v1"
                if settings.script_provider != "openai_compatible"
                else "openai_compatible",
            )
            job = queued.job

            from dataclasses import replace as dc_replace

            updated_brief = {
                **draft.brief,
                "pending_product_id": str(payload.product_id),
                "language": draft_language,
                "aspect_ratio": aspect_ratio,
                "storyboard_generation": {
                    "job_id": str(job.id),
                    "storyboard_id": None,
                    "updated_at": _utc_iso(now),
                },
            }
            updated_draft = dc_replace(
                draft,
                brief=updated_brief,
                target_duration_seconds=target_duration,
                revision=draft.revision + 1,
                updated_at=now,
            )
            await project_repo.save(updated_draft)

            out = StudioStoryboardGenerationOutput(
                job_id=job.id,
                project_id=draft.id,
                product_id=payload.product_id,
                state=_normalize_job_state(job.state.value),
                storyboard_id=None,
                error_code=job.error_code,
                error_message=_seller_error_message(job.error_code),
                credits_charged=0,
                provisional=True,
                created_at=_utc_iso(job.created_at),
                updated_at=_utc_iso(job.finished_at or job.started_at or job.created_at),
            )
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="studio_storyboard_generation",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=202,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except QuotaExceededError as exc:
        raise _raise_quota(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(
            status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)
        ) from exc
    except GenerationProductNotFoundError as exc:
        raise ApiProblem(
            status=404,
            code="PRODUCT_NOT_FOUND",
            title="Product not found",
            detail="The requested product does not exist.",
        ) from exc
    except FactsNotReadyError as exc:
        raise ApiProblem(
            status=409,
            code="FACTS_NOT_READY",
            title="Selling points not ready",
            detail="Confirm at least one non-promotion selling point before generating a storyboard.",
        ) from exc
    except (
        FactSelectionInvalidError,
        AudienceProfileUnsupportedError,
        CreativePatternNotFoundError,
        DurationNotSupportedError,
        LanguageNotSupportedError,
    ) as exc:
        code = "FACT_SELECTION_INVALID"
        if isinstance(exc, CreativePatternNotFoundError):
            code = "CREATIVE_PATTERN_NOT_FOUND"
        elif isinstance(exc, DurationNotSupportedError):
            code = "DURATION_NOT_SUPPORTED"
        elif isinstance(exc, LanguageNotSupportedError):
            code = "LANGUAGE_NOT_SUPPORTED"
        elif isinstance(exc, AudienceProfileUnsupportedError):
            code = "AUDIENCE_PROFILE_UNSUPPORTED"
        raise ApiProblem(status=422, code=code, title="Invalid generation input", detail=str(exc)) from exc
    except GenerationIdempotencyConflictError as exc:
        raise ApiProblem(
            status=409,
            code="IDEMPOTENCY_CONFLICT",
            title="Idempotency conflict",
            detail="This Idempotency-Key was already used with different input.",
        ) from exc

    try:
        await publish_job_outbox(session, dispatch_job, job_id=job.id)
    except (OSError, SQLAlchemyError):
        LOGGER.warning("immediate studio storyboard outbox dispatch deferred", exc_info=True)
    return out


@router.get(
    "/api/v1/studio/storyboard-generations/{job_id}",
    response_model=StudioStoryboardGenerationDetailOutput,
)
async def get_studio_storyboard_generation(
    job_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> StudioStoryboardGenerationDetailOutput:
    job = await session.scalar(
        select(JobRecord).where(
            JobRecord.id == job_id,
            JobRecord.tenant_id == account_context.tenant_id,
            JobRecord.job_type == "script_generation",
        )
    )
    if job is None or job.result_id is None:
        raise ApiProblem(
            status=404,
            code="JOB_NOT_FOUND",
            title="Generation not found",
            detail="The requested storyboard generation job does not exist.",
        )

    scripts = ScriptRepository(session, tenant_id=account_context.tenant_id)
    generation = await scripts.get_generation(job.result_id)
    if generation is None or not isinstance(generation.configuration, dict):
        raise ApiProblem(
            status=404,
            code="JOB_NOT_FOUND",
            title="Generation not found",
            detail="The requested storyboard generation job does not exist.",
        )
    studio_cfg = generation.configuration.get("studio")
    if not isinstance(studio_cfg, dict) or not studio_cfg.get("project_id"):
        raise ApiProblem(
            status=404,
            code="JOB_NOT_FOUND",
            title="Generation not found",
            detail="The requested storyboard generation job does not exist.",
        )

    project_id = UUID(str(studio_cfg["project_id"]))
    product_id = await session.scalar(
        select(ProductSourceRecord.id)
        .join(
            ProductSnapshotRecord,
            ProductSnapshotRecord.source_id == ProductSourceRecord.id,
        )
        .where(
            ProductSourceRecord.tenant_id == account_context.tenant_id,
            ProductSnapshotRecord.id == generation.snapshot_id,
        )
    )
    if product_id is None:
        raise ApiProblem(
            status=404,
            code="JOB_NOT_FOUND",
            title="Generation not found",
            detail="The requested storyboard generation job does not exist.",
        )

    sb_record = await session.scalar(
        select(StoryboardVersionRecord)
        .join(
            ScriptVersionRecord,
            ScriptVersionRecord.id == StoryboardVersionRecord.script_version_id,
        )
        .where(
            ScriptVersionRecord.generation_id == generation.id,
            StoryboardVersionRecord.operation_key == f"studio-auto:{job_id}",
        )
        .order_by(StoryboardVersionRecord.created_at.desc())
        .limit(1)
    )

    storyboard_preview: StudioStoryboardPreviewOutput | None = None
    if sb_record is not None:
        try:
            approval_state = await StoryboardReviewService(session).approval_state(sb_record.id)
            approval_status: Literal["unreviewed", "approved", "rejected", "stale"] = (
                approval_state.status
            )
        except StoryboardNotFoundError:
            approval_status = "stale"

        draft_model = ScriptDraft.model_validate(sb_record.draft)
        fact_rows = list(
            await session.scalars(
                select(ProductFactRecord).where(
                    ProductFactRecord.snapshot_id == sb_record.snapshot_id
                )
            )
        )
        facts_by_id = {f.id: f for f in fact_rows}
        stale_fact_ids = [
            UUID(raw_id)
            for raw_id in sb_record.selected_fact_ids
            if UUID(raw_id) not in facts_by_id
            or facts_by_id[UUID(raw_id)].status not in {"confirmed", "locked"}
        ]
        if stale_fact_ids:
            approval_status = "stale"

        shot_previews: list[StudioStoryboardShotPreview] = []
        for idx, sh in enumerate(draft_model.shots, start=1):
            dur = max(1, min(15, round(float(sh.end_seconds) - float(sh.start_seconds))))
            bound: list[StudioStoryboardBoundFactItem] = []
            for fid in sh.supported_fact_ids:
                frec = facts_by_id.get(fid)
                if frec is not None:
                    bound.append(
                        StudioStoryboardBoundFactItem(
                            fact_id=frec.id,
                            claim=str(frec.claim),
                            status=str(frec.status),  # type: ignore[arg-type]
                        )
                    )
            shot_previews.append(
                StudioStoryboardShotPreview(
                    position=idx,
                    phase_key=sh.phase_key,
                    duration_seconds=dur,
                    visual_prompt=sh.visual,
                    voiceover_text=sh.voiceover,
                    caption_text=sh.caption,
                    bound_facts=bound,
                )
            )

        target_dur: Literal[15, 30] = 30 if draft_model.target_duration_seconds == 30 else 15
        lang: Literal["zh-CN", "en"] = "en" if draft_model.language == "en" else "zh-CN"
        storyboard_preview = StudioStoryboardPreviewOutput(
            id=sb_record.id,
            product_id=product_id,
            approval_status=approval_status,
            target_duration_seconds=target_dur,
            language=lang,
            titles=list(draft_model.titles),
            shots=shot_previews,
            stale_fact_ids=stale_fact_ids,
            created_at=_utc_iso(sb_record.created_at),
        )

    return StudioStoryboardGenerationDetailOutput(
        job_id=job.id,
        project_id=project_id,
        product_id=product_id,
        state=_normalize_job_state(job.state),
        storyboard_id=sb_record.id if sb_record is not None else None,
        error_code=job.error_code,
        error_message=_seller_error_message(job.error_code),
        credits_charged=0,
        provisional=True,
        storyboard=storyboard_preview,
        created_at=_utc_iso(job.created_at),
        updated_at=_utc_iso(job.finished_at or job.started_at or job.created_at),
    )
