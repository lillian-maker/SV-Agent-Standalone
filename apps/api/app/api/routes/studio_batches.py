"""Studio batch variants, aspect-ratio derivation, and batch SSE routes (B8 / AD-11)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from app.adapters.db.batch_quota_models import VideoBatchRecord
from app.adapters.db.session import get_db_session
from app.api.account_context import AccountContextDependency
from app.api.auth import extract_client_ip
from app.api.problems import ApiProblem, get_request_id
from app.application.aspect_derivation import AspectDerivationError, derive_aspect_ratios
from app.application.outbox import publish_video_project_outbox
from app.application.studio_idempotency import (
    StudioIdempotencyConflictError,
    lookup_idempotency_record,
    store_idempotency_record,
)
from app.application.studio_limits import (
    BUCKET_STUDIO_HIGH_COST,
    RateLimitExceededError,
    acquire_sse_connection_lease,
    enforce_tenant_rate_limit_committed,
)
from app.application.studio_sse import iter_batch_sse_events, parse_last_event_id
from app.application.video_batches import (
    VideoBatchError,
    cancel_batch,
    create_batch,
    estimate_batch,
    get_batch_detail,
    list_batches,
    resume_batch,
)
from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION
from app.domain.identity.hashing import hash_ip, resolve_identity_hash_key
from app.ports.points_ledger import InsufficientCreditsError
from app.ports.tenant_quota import QuotaExceededError
from app.settings import settings
from app.worker.tasks import dispatch_video_project_step

router = APIRouter(tags=["video_projects"])
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]

AspectRatioLiteral = Literal["9:16", "16:9", "1:1"]


class BatchVariantSpecInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=80)
    hook: str = Field(min_length=1, max_length=200)
    selected_fact_ids: list[UUID] = Field(min_length=1)
    style: str = Field(min_length=1, max_length=80)
    aspect_ratio: AspectRatioLiteral


class BatchCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    title: str = Field(min_length=1, max_length=200)
    target_duration_seconds: Literal[15, 30]
    quality_tier: Literal["standard", "high"] = "standard"
    voice_id: str | None = None
    variants: list[BatchVariantSpecInput] | None = Field(default=None, max_length=100)
    hooks: list[str] | None = None
    fact_subsets: list[list[UUID]] | None = None
    styles: list[str] | None = None
    aspect_ratios: list[AspectRatioLiteral] | None = None
    auto_start: bool = True


class BatchEstimateOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variant_count: int = Field(ge=1)
    estimated_credits: int = Field(ge=0)
    gross_credits_without_sharing: int = Field(ge=0)
    shared_savings_credits: int = Field(ge=0)
    price_card_version: str
    provisional: bool
    available_credits: int | None
    sufficient_balance: bool | None


class BatchVariantOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    label: str
    status: str
    aspect_ratio: AspectRatioLiteral
    credits_settled: int = Field(ge=0)
    credits_reserved: int = Field(ge=0)
    delivery_envelope_ready: bool


class BatchDetailOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    product_id: UUID
    title: str
    status: str
    pause_reason: str | None
    variant_count: int = Field(ge=1)
    estimated_credits: int = Field(ge=0)
    credits_settled_total: int = Field(ge=0)
    shared_artifact_count: int = Field(ge=0)
    price_card_version: str
    provisional: bool
    latest_event_sequence: int = Field(ge=0)
    variants: list[BatchVariantOutput]
    created_at: str
    updated_at: str


class BatchListOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[BatchDetailOutput]
    next_cursor: str | None
    has_more: bool


class DeriveAspectRatiosInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_aspect_ratios: list[AspectRatioLiteral] = Field(min_length=1, max_length=2)
    mode: Literal["crop_reframe", "regenerate"] = "crop_reframe"
    crop_anchor: Literal["center", "top", "bottom"] = "center"
    dry_run: bool = False


class DerivedProjectSummaryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    parent_project_id: UUID
    aspect_ratio: AspectRatioLiteral
    mode: Literal["crop_reframe", "regenerate"]
    status: str
    estimated_credits: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)


class DerivedProjectDryRunSummaryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID | None = None
    parent_project_id: UUID
    aspect_ratio: AspectRatioLiteral
    mode: Literal["crop_reframe", "regenerate"]
    status: str
    estimated_credits: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)


class DeriveAspectRatiosOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_project_id: UUID
    derived: list[DerivedProjectSummaryOutput]
    total_estimated_credits: int = Field(ge=0)
    price_card_version: str
    provisional: bool
    dry_run: bool = False


class DeriveAspectRatiosDryRunOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_project_id: UUID
    derived: list[DerivedProjectDryRunSummaryOutput]
    total_estimated_credits: int = Field(ge=0)
    price_card_version: str
    provisional: bool
    dry_run: bool = True


def _require_idempotency_key(raw: str | None) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        raise ApiProblem(
            status=400,
            code="INVALID_REQUEST",
            title="Idempotency-Key required",
            detail="Idempotency-Key header is required for this operation.",
        )
    if len(cleaned) > 255:
        raise ApiProblem(
            status=422,
            code="INVALID_REQUEST",
            title="Invalid Idempotency-Key",
            detail="Idempotency-Key must be at most 255 characters.",
        )
    return cleaned


def _quota_problem(exc: QuotaExceededError) -> ApiProblem:
    headers = (
        {"Retry-After": str(exc.retry_after_seconds)}
        if exc.retry_after_seconds is not None
        else None
    )
    return ApiProblem(
        status=exc.http_status,
        code=exc.code,
        title="Tenant quota exceeded",
        detail=str(exc),
        headers=headers,
    )


def _batch_kwargs(payload: BatchCreateInput) -> dict[str, Any]:
    return {
        "variants": [v.model_dump() for v in payload.variants] if payload.variants else None,
        "hooks": payload.hooks,
        "fact_subsets": payload.fact_subsets,
        "styles": payload.styles,
        "aspect_ratios": list(payload.aspect_ratios) if payload.aspect_ratios else None,
    }


@router.post(
    "/api/v1/studio/batches/estimate",
    response_model=BatchEstimateOutput,
)
async def estimate_studio_batch(
    payload: BatchCreateInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> BatchEstimateOutput:
    try:
        result = await estimate_batch(
            session,
            tenant_id=account_context.tenant_id,
            product_id=payload.product_id,
            target_duration_seconds=payload.target_duration_seconds,
            quality_tier=payload.quality_tier,
            voice_id=payload.voice_id,
            **_batch_kwargs(payload),
        )
    except QuotaExceededError as exc:
        raise _quota_problem(exc) from exc
    except VideoBatchError as exc:
        raise ApiProblem(
            status=exc.http_status, code=exc.code, title="Batch error", detail=str(exc)
        ) from exc
    return BatchEstimateOutput(**result)


@router.get(
    "/api/v1/studio/batches",
    response_model=BatchListOutput,
)
async def list_studio_batches(
    session: SessionDependency,
    account_context: AccountContextDependency,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> BatchListOutput:
    try:
        result = await list_batches(
            session, tenant_id=account_context.tenant_id, limit=limit, cursor=cursor
        )
    except VideoBatchError as exc:
        raise ApiProblem(
            status=exc.http_status, code=exc.code, title="Batch error", detail=str(exc)
        ) from exc
    return BatchListOutput(**result)


@router.post(
    "/api/v1/studio/batches",
    response_model=BatchDetailOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_studio_batch(
    payload: BatchCreateInput,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> BatchDetailOutput:
    idem_key = _require_idempotency_key(idempotency_key)
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_HIGH_COST,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
    except RateLimitExceededError as exc:
        raise ApiProblem(
            status=429,
            code=exc.code,
            title="Rate limited",
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc

    req_body = payload.model_dump(mode="json")
    outbox_ids: list[UUID] = []
    try:
        async with session.begin():
            replay = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="studio_batch_create",
                idempotency_key=idem_key,
                request_payload=req_body,
            )
            if replay is not None:
                return BatchDetailOutput.model_validate(replay[1])
            result = await create_batch(
                session,
                tenant_id=account_context.tenant_id,
                product_id=payload.product_id,
                title=payload.title,
                target_duration_seconds=payload.target_duration_seconds,
                quality_tier=payload.quality_tier,
                voice_id=payload.voice_id,
                auto_start=payload.auto_start,
                actor_user_id=account_context.user_id,
                idempotency_key=idem_key,
                outbox_ids_sink=outbox_ids,
                **_batch_kwargs(payload),
            )
            out = BatchDetailOutput(**result)
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="studio_batch_create",
                idempotency_key=idem_key,
                request_payload=req_body,
                response_status=201,
                response_body=out.model_dump(mode="json"),
            )
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(
            status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)
        ) from exc
    except QuotaExceededError as exc:
        raise _quota_problem(exc) from exc
    except InsufficientCreditsError as exc:
        raise ApiProblem(
            status=409,
            code="INSUFFICIENT_CREDITS",
            title="Insufficient credits",
            detail=str(exc),
        ) from exc
    except VideoBatchError as exc:
        raise ApiProblem(
            status=exc.http_status, code=exc.code, title="Batch error", detail=str(exc)
        ) from exc
    for oid in outbox_ids:
        try:
            await publish_video_project_outbox(
                session, dispatch_video_project_step, outbox_id=oid
            )
        except (OSError, SQLAlchemyError):
            pass
    return out


@router.get(
    "/api/v1/studio/batches/{batch_id}",
    response_model=BatchDetailOutput,
)
async def get_studio_batch(
    batch_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> BatchDetailOutput:
    try:
        result = await get_batch_detail(
            session, tenant_id=account_context.tenant_id, batch_id=batch_id
        )
    except VideoBatchError as exc:
        raise ApiProblem(
            status=exc.http_status, code=exc.code, title="Batch error", detail=str(exc)
        ) from exc
    return BatchDetailOutput(**result)


@router.post(
    "/api/v1/studio/batches/{batch_id}/cancel",
    response_model=BatchDetailOutput,
)
async def cancel_studio_batch(
    batch_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> BatchDetailOutput:
    try:
        async with session.begin():
            result = await cancel_batch(
                session, tenant_id=account_context.tenant_id, batch_id=batch_id
            )
    except VideoBatchError as exc:
        raise ApiProblem(
            status=exc.http_status, code=exc.code, title="Batch error", detail=str(exc)
        ) from exc
    return BatchDetailOutput(**result)


@router.post(
    "/api/v1/studio/batches/{batch_id}/resume",
    response_model=BatchDetailOutput,
)
async def resume_studio_batch(
    batch_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> BatchDetailOutput:
    outbox_ids: list[UUID] = []
    try:
        async with session.begin():
            result = await resume_batch(
                session,
                tenant_id=account_context.tenant_id,
                batch_id=batch_id,
                outbox_ids_sink=outbox_ids,
            )
    except InsufficientCreditsError as exc:
        raise ApiProblem(
            status=409,
            code="INSUFFICIENT_CREDITS",
            title="Insufficient credits",
            detail=str(exc),
        ) from exc
    except QuotaExceededError as exc:
        raise _quota_problem(exc) from exc
    except VideoBatchError as exc:
        raise ApiProblem(
            status=exc.http_status, code=exc.code, title="Batch error", detail=str(exc)
        ) from exc
    for oid in outbox_ids:
        try:
            await publish_video_project_outbox(
                session, dispatch_video_project_step, outbox_id=oid
            )
        except (OSError, SQLAlchemyError):
            pass
    return BatchDetailOutput(**result)


@router.get("/api/v1/studio/batches/{batch_id}/events/stream")
async def stream_studio_batch_events(
    batch_id: UUID,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    after_sequence: Annotated[int | None, Query(ge=0)] = None,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    principal = getattr(request.state, "auth_principal", None)
    session_id: UUID | None = getattr(principal, "session_id", None)
    if session_id is None:
        raise ApiProblem(
            status=401,
            code="WEB_SESSION_REQUIRED",
            title="Authentication required",
            detail="A valid web session is required to subscribe to batch progress events.",
        )
    batch = await session.scalar(
        select(VideoBatchRecord).where(
            VideoBatchRecord.id == batch_id,
            VideoBatchRecord.tenant_id == account_context.tenant_id,
        )
    )
    if batch is None:
        raise ApiProblem(
            status=404,
            code="BATCH_NOT_FOUND",
            title="Batch not found",
            detail="The requested batch does not exist.",
        )
    hash_key = resolve_identity_hash_key(settings)
    client_ip_hash = hash_ip(hash_key, extract_client_ip(request))
    heartbeat_s = settings.studio_sse_heartbeat_seconds
    lease_ttl = max(5.0, heartbeat_s * 3.0)
    try:
        lease_id = await acquire_sse_connection_lease(
            session,
            tenant_id=account_context.tenant_id,
            batch_id=batch_id,
            session_id=session_id,
            client_ip_hash=client_ip_hash,
            max_concurrent=settings.studio_max_concurrent_sse_per_tenant,
            ttl_seconds=lease_ttl,
        )
        await session.commit()
    except RateLimitExceededError as exc:
        await session.rollback()
        raise ApiProblem(
            status=429,
            code=exc.code,
            title="Too many active streams",
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc

    resume_seq = max(parse_last_event_id(last_event_id), int(after_sequence or 0))
    req_id = get_request_id(request)
    override_opener = getattr(getattr(request.app, "state", None), "sse_session_opener", None)
    if override_opener is not None:
        session_opener = override_opener
    else:
        bind = session.bind
        if isinstance(bind, AsyncConnection):
            factory = async_sessionmaker(
                bind=bind, expire_on_commit=False, join_transaction_mode="create_savepoint"
            )
            session_opener = lambda: factory()
        else:
            factory = async_sessionmaker(bind=bind, expire_on_commit=False)
            session_opener = lambda: factory()

    async def _body() -> AsyncIterator[str]:
        async for chunk in iter_batch_sse_events(
            session_opener=session_opener,
            batch_id=batch_id,
            tenant_id=account_context.tenant_id,
            session_id=session_id,
            lease_id=lease_id,
            after_sequence=resume_seq,
            heartbeat_seconds=heartbeat_s,
            max_lifetime_seconds=settings.studio_sse_max_lifetime_seconds,
            poll_interval_seconds=0.1,
            is_disconnected=request.is_disconnected,
        ):
            if await request.is_disconnected():
                return
            yield chunk

    return StreamingResponse(
        _body(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Request-Id": req_id or "",
        },
    )


@router.post(
    "/api/v1/studio/video-projects/{project_id}/derive-aspect-ratios",
    response_model=DeriveAspectRatiosOutput,
    responses={200: {"model": DeriveAspectRatiosDryRunOutput}},
    status_code=status.HTTP_201_CREATED,
)
async def derive_project_aspect_ratios(
    project_id: UUID,
    payload: DeriveAspectRatiosInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> DeriveAspectRatiosOutput | JSONResponse:
    if payload.dry_run:
        try:
            derived_dry = await derive_aspect_ratios(
                session,
                tenant_id=account_context.tenant_id,
                source_project_id=project_id,
                target_aspect_ratios=list(payload.target_aspect_ratios),
                mode=payload.mode,
                crop_anchor=payload.crop_anchor,
                actor_user_id=account_context.user_id,
                channel="studio",
                dry_run=True,
            )
        except AspectDerivationError as exc:
            raise ApiProblem(
                status=exc.http_status,
                code=exc.code,
                title="Aspect derivation error",
                detail=str(exc),
            ) from exc
        summaries_dry = [
            DerivedProjectDryRunSummaryOutput(
                project_id=None,
                parent_project_id=d.parent_project_id,
                aspect_ratio=d.aspect_ratio,  # type: ignore[arg-type]
                mode=d.mode,
                status="dry_run",
                estimated_credits=d.estimated_credits,
                width=d.width,
                height=d.height,
            )
            for d in derived_dry
        ]
        dry_out = DeriveAspectRatiosDryRunOutput(
            source_project_id=project_id,
            derived=summaries_dry,
            total_estimated_credits=sum(s.estimated_credits for s in summaries_dry),
            price_card_version=(
                derived_dry[0].sell_price_card_version
                if derived_dry
                else DEFAULT_B8_SELL_PRICE_CARD_VERSION
            ),
            provisional=True,
            dry_run=True,
        )
        return JSONResponse(status_code=200, content=dry_out.model_dump(mode="json"))

    idem_key = _require_idempotency_key(idempotency_key)
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_HIGH_COST,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
    except RateLimitExceededError as exc:
        raise ApiProblem(
            status=429,
            code=exc.code,
            title="Rate limited",
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc

    req_body = {"project_id": str(project_id), **payload.model_dump(mode="json")}
    enqueued_outbox_ids: list[UUID] = []
    try:
        async with session.begin():
            replay = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="studio_aspect_derive",
                idempotency_key=idem_key,
                request_payload=req_body,
            )
            if replay is not None:
                return DeriveAspectRatiosOutput.model_validate(replay[1])
            derived_list = await derive_aspect_ratios(
                session,
                tenant_id=account_context.tenant_id,
                source_project_id=project_id,
                target_aspect_ratios=list(payload.target_aspect_ratios),
                mode=payload.mode,
                crop_anchor=payload.crop_anchor,
                actor_user_id=account_context.user_id,
                channel="studio",
            )
            for d in derived_list:
                enqueued_outbox_ids.extend(d.outbox_ids)
            summaries: list[DerivedProjectSummaryOutput] = []
            for d in derived_list:
                if d.project_id is None:
                    raise RuntimeError("Non-dry-run aspect derivation returned null project_id.")
                summaries.append(
                    DerivedProjectSummaryOutput(
                        project_id=d.project_id,
                        parent_project_id=d.parent_project_id,
                        aspect_ratio=d.aspect_ratio,  # type: ignore[arg-type]
                        mode=d.mode,
                        status=d.status,
                        estimated_credits=d.estimated_credits,
                        width=d.width,
                        height=d.height,
                    )
                )
            out = DeriveAspectRatiosOutput(
                source_project_id=project_id,
                derived=summaries,
                total_estimated_credits=sum(s.estimated_credits for s in summaries),
                price_card_version=(
                    derived_list[0].sell_price_card_version
                    if derived_list
                    else DEFAULT_B8_SELL_PRICE_CARD_VERSION
                ),
                provisional=True,
            )
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="studio_aspect_derive",
                idempotency_key=idem_key,
                request_payload=req_body,
                response_status=201,
                response_body=out.model_dump(mode="json"),
            )
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(
            status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)
        ) from exc
    except QuotaExceededError as exc:
        raise _quota_problem(exc) from exc
    except InsufficientCreditsError as exc:
        raise ApiProblem(
            status=409,
            code="INSUFFICIENT_CREDITS",
            title="Insufficient credits",
            detail=str(exc),
        ) from exc
    except AspectDerivationError as exc:
        raise ApiProblem(
            status=exc.http_status,
            code=exc.code,
            title="Aspect derivation error",
            detail=str(exc),
        ) from exc
    for oid in enqueued_outbox_ids:
        try:
            await publish_video_project_outbox(
                session, dispatch_video_project_step, outbox_id=oid
            )
        except (OSError, SQLAlchemyError):
            pass
    return out
