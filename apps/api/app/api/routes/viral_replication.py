"""Web Studio HTTP routes for viral replication runtime (B7 / AD-10)."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.db.viral_replication_models import ViralReplicationJobRecord
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.application.outbox import publish_pending_viral_replication_outbox
from app.application.studio_idempotency import (
    StudioIdempotencyConflictError,
    lookup_idempotency_record,
    store_idempotency_record,
)
from app.application.studio_limits import (
    BUCKET_STUDIO_HIGH_COST,
    BUCKET_STUDIO_WRITE,
    RateLimitExceededError,
    enforce_tenant_rate_limit_committed,
)
from app.application.viral_replication import (
    ViralReplicationError,
    ViralReplicationService,
)
from app.domain.billing.price_card import CostCapExceeded
from app.domain.billing.sell_price_card import (
    SellPriceSpecNotFound,
    get_default_sell_price_card_registry,
)
from app.domain.studio.cursors import StudioCursorInvalidError, decode_cursor, encode_cursor
from app.ports.points_ledger import InsufficientCreditsError
from app.ports.tenant_quota import QuotaExceededError
from app.settings import settings
from app.worker.tasks import dispatch_viral_replication_task

LOGGER = logging.getLogger(__name__)

router = APIRouter(tags=["viral_replication"])
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]


def _actor_id(request: Request, account_context: AccountContextDependency) -> str | None:
    principal = getattr(request.state, "principal", None)
    if principal is not None and getattr(principal, "user_id", None):
        return str(principal.user_id)
    if getattr(account_context, "user_id", None):
        return str(account_context.user_id)
    return None


def _require_enabled() -> None:
    if not settings.viral_replication_enabled:
        raise ApiProblem(
            status=422,
            code="VIRAL_REPLICATION_NOT_ENABLED",
            title="Viral replication disabled",
            detail="Viral replication is not enabled in this environment.",
        )


def _cursor_iso(dt: datetime) -> str:
    return dt.isoformat()


class RightsDeclarationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accepted: bool
    policy_version: str = Field(min_length=1, max_length=64)
    scope: Literal["analysis_only"] = "analysis_only"


class ViralReplicationCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_upload_id: UUID
    product_id: UUID | None = None
    target_duration_seconds: Literal[15, 30]
    aspect_ratio: Literal["9:16", "16:9", "1:1"]
    language: Literal["zh-CN", "en"] = "zh-CN"
    rights_declaration: RightsDeclarationInput | None = None


class ViralReplicationDecomposeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rights_declaration: RightsDeclarationInput | None = None


class ViralReplicationContractFreezeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    selected_fact_ids: list[UUID] = Field(min_length=1)
    excluded_fact_ids: list[UUID] = Field(default_factory=list)
    primary_mechanism: Literal[
        "narrative-transformation",
        "proof-demonstration",
        "experience-pov",
        "attention-grammar",
        "conversion-action",
        "trend-native",
    ]
    selected_component: str = Field(min_length=1, max_length=64)
    stop_conditions: list[str] = Field(default_factory=list)
    rights_declaration: RightsDeclarationInput | None = None


class ViralReplicationCreateProjectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=300)


class ViralReplicationRightsOutput(BaseModel):
    accepted: bool
    policy_version: str
    scope: str
    reference_upload_id: UUID
    reference_sha256: str
    declared_at: datetime


class ViralReplicationSummaryOutput(BaseModel):
    job_id: UUID
    status: str
    reference_upload_id: UUID
    product_id: UUID | None = None
    primary_mechanism: str | None = None
    target_duration_seconds: int
    aspect_ratio: str
    language: str
    sell_price_card_version: str
    provisional: bool
    storyboard_version_id: UUID | None = None
    video_project_id: UUID | None = None
    error_code: str | None = None
    created_at: datetime
    updated_at: datetime


class ViralReplicationPageOutput(BaseModel):
    items: list[ViralReplicationSummaryOutput]
    next_cursor: str | None
    has_more: bool


class ViralReplicationDetailOutput(BaseModel):
    job_id: UUID
    status: str
    reference_upload_id: UUID
    reference_sha256: str
    reference_duration_seconds: float | None = None
    reference_purged: bool
    product_id: UUID | None = None
    snapshot_id: UUID | None = None
    primary_mechanism: str | None = None
    selected_component: str | None = None
    target_duration_seconds: int
    aspect_ratio: str
    language: str
    sell_price_card_version: str
    provisional: bool
    has_rights_declaration: bool
    rights_declaration: ViralReplicationRightsOutput | None = None
    decomposition_summary: dict[str, Any] | None = None
    pattern_hypothesis: dict[str, Any] | None = None
    fact_mapping_summary: dict[str, Any] | None = None
    contract_digest: str | None = None
    contract_frozen_at: datetime | None = None
    originality_report: dict[str, Any] | None = None
    script_generation_id: UUID | None = None
    script_version_id: UUID | None = None
    storyboard_version_id: UUID | None = None
    video_project_id: UUID | None = None
    decompose_credits: int | None = None
    adapt_credits: int | None = None
    error_code: str | None = None
    created_at: datetime
    updated_at: datetime


class ViralReplicationStageDispatchOutput(BaseModel):
    job_id: UUID
    status: str
    stage: str
    credits_reserved: int
    sell_price_card_version: str
    provisional: bool


class ViralReplicationCreateProjectOutput(BaseModel):
    job_id: UUID
    video_project_id: UUID
    storyboard_version_id: UUID
    status: str
    script_gate_required: bool


def _is_provisional(version: str) -> bool:
    try:
        return get_default_sell_price_card_registry().get_card(version).provisional
    except (SellPriceSpecNotFound, KeyError, ValueError):
        return True


def _summary_from_job(job: ViralReplicationJobRecord) -> ViralReplicationSummaryOutput:
    return ViralReplicationSummaryOutput(
        job_id=job.id,
        status=job.status,
        reference_upload_id=job.reference_upload_id,
        product_id=job.product_id,
        primary_mechanism=job.primary_mechanism,
        target_duration_seconds=job.target_duration_seconds,
        aspect_ratio=job.aspect_ratio,
        language=job.language,
        sell_price_card_version=job.sell_price_card_version,
        provisional=_is_provisional(job.sell_price_card_version),
        storyboard_version_id=job.storyboard_version_id,
        video_project_id=job.video_project_id,
        error_code=job.error_code,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


async def _detail_from_job(
    svc: ViralReplicationService,
    job: ViralReplicationJobRecord,
) -> ViralReplicationDetailOutput:
    purged = await svc.is_reference_purged(job.reference_upload_id)
    contract = await svc.get_contract(job.id)
    artifacts = await svc.list_artifacts(job.id)
    by_type = {a.artifact_type: a.payload for a in artifacts}

    rights_out: ViralReplicationRightsOutput | None = None
    raw_rights = job.rights_declaration
    if isinstance(raw_rights, dict) and raw_rights.get("accepted") is True:
        rights_out = ViralReplicationRightsOutput(
            accepted=True,
            policy_version=str(raw_rights["policy_version"]),
            scope=str(raw_rights.get("scope") or "analysis_only"),
            reference_upload_id=UUID(str(raw_rights["reference_upload_id"])),
            reference_sha256=str(raw_rights["reference_sha256"]),
            declared_at=datetime.fromisoformat(str(raw_rights["declared_at"])),
        )

    decomp_summary: dict[str, Any] | None = None
    if "decomposition_map" in by_type:
        dm = by_type["decomposition_map"]
        decomp_summary = {
            "primary_mechanism": dm.get("primary_mechanism"),
            "cut_count": (job.source_fingerprints or {}).get("cut_count"),
            "cut_degraded": (job.source_fingerprints or {}).get("cut_degraded"),
            "transcript_availability": (job.source_fingerprints or {}).get(
                "transcript_availability"
            ),
            "timeline_segments": [
                {
                    "start_seconds": t.get("start_seconds"),
                    "end_seconds": t.get("end_seconds"),
                    "dimension": t.get("dimension"),
                    "availability": t.get("availability"),
                }
                for t in (dm.get("timeline") or ())
            ],
            "unknowns": list(dm.get("unknowns") or ()),
        }

    pattern_summary: dict[str, Any] | None = None
    if "pattern_hypothesis" in by_type:
        ph = by_type["pattern_hypothesis"]
        pattern_summary = {
            "primary_mechanism": ph.get("primary_mechanism"),
            "invariant_elements": list(ph.get("invariant_elements") or ()),
            "replaceable_elements": list(ph.get("replaceable_elements") or ()),
            "prohibited_elements": list(ph.get("prohibited_elements") or ()),
            "unknowns": list(ph.get("unknowns") or ()),
        }

    fact_summary: dict[str, Any] | None = None
    if "fact_map" in by_type:
        fm = by_type["fact_map"]
        fact_summary = {
            "bound_count": len(fm.get("selected_fact_ids") or ()),
            "excluded_count": len(fm.get("excluded_fact_ids") or ()),
            "unsupported_count": len(fm.get("unsupported_claims") or ()),
            "unsupported_claims": list(fm.get("unsupported_claims") or ()),
        }

    return ViralReplicationDetailOutput(
        job_id=job.id,
        status=job.status,
        reference_upload_id=job.reference_upload_id,
        reference_sha256=job.reference_sha256,
        reference_duration_seconds=job.reference_duration_seconds,
        reference_purged=purged,
        product_id=job.product_id,
        snapshot_id=job.snapshot_id,
        primary_mechanism=job.primary_mechanism,
        selected_component=job.selected_component,
        target_duration_seconds=job.target_duration_seconds,
        aspect_ratio=job.aspect_ratio,
        language=job.language,
        sell_price_card_version=job.sell_price_card_version,
        provisional=_is_provisional(job.sell_price_card_version),
        has_rights_declaration=rights_out is not None,
        rights_declaration=rights_out,
        decomposition_summary=decomp_summary,
        pattern_hypothesis=pattern_summary,
        fact_mapping_summary=fact_summary,
        contract_digest=contract.content_digest if contract is not None else None,
        contract_frozen_at=contract.frozen_at if contract is not None else None,
        originality_report=job.originality_report,
        script_generation_id=job.script_generation_id,
        script_version_id=job.script_version_id,
        storyboard_version_id=job.storyboard_version_id,
        video_project_id=job.video_project_id,
        decompose_credits=job.decompose_credits,
        adapt_credits=job.adapt_credits,
        error_code=job.error_code,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def _raise_rate_limit(exc: RateLimitExceededError) -> ApiProblem:
    return ApiProblem(
        status=429,
        code=exc.code,
        title="Rate limit exceeded",
        detail=exc.detail,
        headers={"Retry-After": str(exc.retry_after_seconds)},
    )


@router.post(
    "/api/v1/viral-replications",
    response_model=ViralReplicationDetailOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_viral_replication_job(
    payload: ViralReplicationCreateInput,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> ViralReplicationDetailOutput | JSONResponse:
    _require_enabled()
    req_dump = payload.model_dump(mode="json")
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="vr_create",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                return JSONResponse(status_code=cached[0], content=cached[1])
            svc = ViralReplicationService(session, tenant_id=account_context.tenant_id)
            job = await svc.create_job(
                reference_upload_id=payload.reference_upload_id,
                target_duration_seconds=payload.target_duration_seconds,
                aspect_ratio=payload.aspect_ratio,
                language=payload.language,
                product_id=payload.product_id,
                rights_declaration_input=(
                    payload.rights_declaration.model_dump()
                    if payload.rights_declaration is not None
                    else None
                ),
                created_by_user_id=_actor_id(request, account_context),
                idempotency_key=idempotency_key,
            )
            out = await _detail_from_job(svc, job)
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation="vr_create",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=201,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except ViralReplicationError as exc:
        raise ApiProblem(status=exc.status, code=exc.code, title="Viral replication rejected", detail=exc.detail) from exc
    return out


@router.get(
    "/api/v1/viral-replications",
    response_model=ViralReplicationPageOutput,
)
async def list_viral_replication_jobs(
    session: SessionDependency,
    account_context: AccountContextDependency,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ViralReplicationPageOutput:
    _require_enabled()
    cur_dt: datetime | None = None
    cur_id: UUID | None = None
    if cursor:
        try:
            decoded = decode_cursor(cursor)
            cur_dt = datetime.fromisoformat(str(decoded["t"]))
            cur_id = UUID(str(decoded["id"]))
        except (StudioCursorInvalidError, KeyError, ValueError) as exc:
            raise ApiProblem(
                status=422,
                code="CURSOR_INVALID",
                title="Invalid cursor",
                detail="Pagination cursor is invalid.",
            ) from exc
    svc = ViralReplicationService(session, tenant_id=account_context.tenant_id)
    rows = await svc.list_jobs(limit=limit, cursor_updated_at=cur_dt, cursor_id=cur_id)
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = (
        encode_cursor({"t": _cursor_iso(page[-1].updated_at), "id": str(page[-1].id)})
        if has_more and page
        else None
    )
    return ViralReplicationPageOutput(
        items=[_summary_from_job(r) for r in page],
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.get(
    "/api/v1/viral-replications/{job_id}",
    response_model=ViralReplicationDetailOutput,
)
async def get_viral_replication_job(
    job_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> ViralReplicationDetailOutput:
    _require_enabled()
    svc = ViralReplicationService(session, tenant_id=account_context.tenant_id)
    try:
        job = await svc.get_job(job_id)
    except ViralReplicationError as exc:
        raise ApiProblem(status=exc.status, code=exc.code, title="Not found", detail=exc.detail) from exc
    return await _detail_from_job(svc, job)


@router.post(
    "/api/v1/viral-replications/{job_id}/decompose",
    response_model=ViralReplicationStageDispatchOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_viral_replication_decompose(
    job_id: UUID,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    payload: ViralReplicationDecomposeInput | None = None,
) -> ViralReplicationStageDispatchOutput | JSONResponse:
    _require_enabled()
    req_dump = payload.model_dump(mode="json") if payload is not None else {}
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
                operation=f"vr_decompose:{job_id}",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                return JSONResponse(status_code=cached[0], content=cached[1])
            svc = ViralReplicationService(session, tenant_id=account_context.tenant_id)
            dispatch = await svc.request_decompose(
                job_id=job_id,
                rights_declaration_input=(
                    payload.rights_declaration.model_dump()
                    if payload is not None and payload.rights_declaration is not None
                    else None
                ),
                actor_user_id=_actor_id(request, account_context),
            )
            out = ViralReplicationStageDispatchOutput(
                job_id=dispatch.job_id,
                status=dispatch.status,
                stage=dispatch.stage,
                credits_reserved=dispatch.credits_reserved,
                sell_price_card_version=dispatch.sell_price_card_version,
                provisional=dispatch.provisional,
            )
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=f"vr_decompose:{job_id}",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=202,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except QuotaExceededError as exc:
        raise ApiProblem(
            status=429,
            code=exc.code,
            title="Quota exceeded",
            detail=str(exc),
            headers=(
                {"Retry-After": str(exc.retry_after_seconds)}
                if exc.retry_after_seconds is not None
                else None
            ),
        ) from exc
    except InsufficientCreditsError as exc:
        raise ApiProblem(status=409, code="INSUFFICIENT_CREDITS", title="Insufficient credits", detail=str(exc)) from exc
    except (CostCapExceeded, SellPriceSpecNotFound) as exc:
        raise ApiProblem(status=422, code=exc.code, title="Pricing rejected", detail=str(exc)) from exc
    except ViralReplicationError as exc:
        raise ApiProblem(status=exc.status, code=exc.code, title="Decomposition rejected", detail=exc.detail) from exc

    try:
        await publish_pending_viral_replication_outbox(
            session, dispatch_viral_replication_task, limit=1, job_id=job_id
        )
    except (OSError, SQLAlchemyError):
        LOGGER.warning("immediate viral decomposition outbox dispatch deferred", exc_info=True)
    return out


@router.post(
    "/api/v1/viral-replications/{job_id}/contract/freeze",
    response_model=ViralReplicationDetailOutput,
)
async def freeze_viral_replication_contract(
    job_id: UUID,
    payload: ViralReplicationContractFreezeInput,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> ViralReplicationDetailOutput | JSONResponse:
    _require_enabled()
    req_dump = payload.model_dump(mode="json")
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=f"vr_freeze:{job_id}",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                return JSONResponse(status_code=cached[0], content=cached[1])
            svc = ViralReplicationService(session, tenant_id=account_context.tenant_id)
            await svc.freeze_contract(
                job_id=job_id,
                product_id=payload.product_id,
                selected_fact_ids=payload.selected_fact_ids,
                excluded_fact_ids=payload.excluded_fact_ids,
                primary_mechanism=payload.primary_mechanism,
                selected_component=payload.selected_component,
                extra_stop_conditions=payload.stop_conditions,
                rights_declaration_input=(
                    payload.rights_declaration.model_dump()
                    if payload.rights_declaration is not None
                    else None
                ),
                actor_user_id=_actor_id(request, account_context),
            )
            job = await svc.get_job(job_id)
            out = await _detail_from_job(svc, job)
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=f"vr_freeze:{job_id}",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=200,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except ViralReplicationError as exc:
        raise ApiProblem(status=exc.status, code=exc.code, title="Contract freeze rejected", detail=exc.detail) from exc
    return out


@router.post(
    "/api/v1/viral-replications/{job_id}/adapt",
    response_model=ViralReplicationStageDispatchOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_viral_replication_adapt(
    job_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> ViralReplicationStageDispatchOutput | JSONResponse:
    _require_enabled()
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
                operation=f"vr_adapt:{job_id}",
                idempotency_key=idempotency_key,
                request_payload={},
            )
            if cached is not None:
                return JSONResponse(status_code=cached[0], content=cached[1])
            svc = ViralReplicationService(session, tenant_id=account_context.tenant_id)
            dispatch = await svc.request_adapt(job_id=job_id)
            out = ViralReplicationStageDispatchOutput(
                job_id=dispatch.job_id,
                status=dispatch.status,
                stage=dispatch.stage,
                credits_reserved=dispatch.credits_reserved,
                sell_price_card_version=dispatch.sell_price_card_version,
                provisional=dispatch.provisional,
            )
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=f"vr_adapt:{job_id}",
                idempotency_key=idempotency_key,
                request_payload={},
                response_status=202,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except QuotaExceededError as exc:
        raise ApiProblem(
            status=429,
            code=exc.code,
            title="Quota exceeded",
            detail=str(exc),
            headers=(
                {"Retry-After": str(exc.retry_after_seconds)}
                if exc.retry_after_seconds is not None
                else None
            ),
        ) from exc
    except InsufficientCreditsError as exc:
        raise ApiProblem(status=409, code="INSUFFICIENT_CREDITS", title="Insufficient credits", detail=str(exc)) from exc
    except (CostCapExceeded, SellPriceSpecNotFound) as exc:
        raise ApiProblem(status=422, code=exc.code, title="Pricing rejected", detail=str(exc)) from exc
    except ViralReplicationError as exc:
        raise ApiProblem(status=exc.status, code=exc.code, title="Adaptation rejected", detail=exc.detail) from exc

    try:
        await publish_pending_viral_replication_outbox(
            session, dispatch_viral_replication_task, limit=1, job_id=job_id
        )
    except (OSError, SQLAlchemyError):
        LOGGER.warning("immediate viral adapt outbox dispatch deferred", exc_info=True)
    return out


@router.post(
    "/api/v1/viral-replications/{job_id}/create-project",
    response_model=ViralReplicationCreateProjectOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_from_viral_replication(
    job_id: UUID,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    payload: ViralReplicationCreateProjectInput | None = None,
) -> ViralReplicationCreateProjectOutput | JSONResponse:
    _require_enabled()
    req_dump = payload.model_dump(mode="json") if payload is not None else {}
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=f"vr_create_project:{job_id}",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
            )
            if cached is not None:
                return JSONResponse(status_code=cached[0], content=cached[1])
            svc = ViralReplicationService(session, tenant_id=account_context.tenant_id)
            res = await svc.create_project_from_replicated_storyboard(
                job_id=job_id,
                title=payload.title if payload is not None else None,
                created_by_user_id=_actor_id(request, account_context),
            )
            out = ViralReplicationCreateProjectOutput(
                job_id=res.job_id,
                video_project_id=res.video_project_id,
                storyboard_version_id=res.storyboard_version_id,
                status=res.status,
                script_gate_required=res.script_gate_required,
            )
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=f"vr_create_project:{job_id}",
                idempotency_key=idempotency_key,
                request_payload=req_dump,
                response_status=201,
                response_body=out.model_dump(mode="json"),
            )
    except RateLimitExceededError as exc:
        raise _raise_rate_limit(exc) from exc
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(status=409, code=exc.code, title="Idempotency conflict", detail=str(exc)) from exc
    except ViralReplicationError as exc:
        raise ApiProblem(status=exc.status, code=exc.code, title="Project creation rejected", detail=exc.detail) from exc
    return out
