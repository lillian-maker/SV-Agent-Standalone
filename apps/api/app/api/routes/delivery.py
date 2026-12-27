"""Delivery envelope & signed `.sagepack` v1 delivery bundle routes (B5 / AD-7)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.adapters.sagepack.models import SagepackConfigurationError, SagepackError
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.api.routes.video_projects import _not_found, _object_store
from app.application.delivery_envelopes import (
    DeliveryContentHashMismatch,
    DeliveryEnvelopeNotReady,
    DeliveryEnvelopeService,
)
from app.application.points_ledger import ArtifactWaivedNotDeliverableError
from app.application.video_project_reviews import (
    VideoProjectReviewNotFound,
    VideoProjectReviewService,
)
from app.domain.video.review import ReviewThresholds
from app.settings import settings

router = APIRouter(tags=["gates_assembly_delivery"])


class DeliveryContextPointersOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID | None
    scope_id: str | None
    matter_id: str | None
    case_id: str | None
    metric_version: str | None


class DeliveryEnvelopeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str
    source_project_id: UUID
    case_id: str | None
    stage_id: str
    producer_role_label: str
    schema_ver: str
    version: int = Field(ge=1)
    supersedes_artifact_id: str | None
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_refs: list[str]
    known_unknowns: list[str]
    acceptance_status: Literal["pending_review", "accepted", "rework_required", "rejected"]
    context_pointers: DeliveryContextPointersOutput
    created_at: str


def _delivery_service(
    session: AsyncSession,
    *,
    tenant_id: UUID,
) -> DeliveryEnvelopeService:
    output_root = Path(settings.video_project_output_dir).resolve()
    store = _object_store(output_root)
    review_service = VideoProjectReviewService(
        session,
        output_root=output_root,
        thresholds=ReviewThresholds(
            max_duration_deviation_seconds=settings.review_max_duration_deviation_seconds,
            warn_silence_ratio=settings.review_warn_silence_ratio,
            max_silence_ratio=settings.review_max_silence_ratio,
            max_peak_db=settings.review_max_peak_db,
            max_black_seconds=settings.review_max_black_seconds,
            min_subtitle_cues=settings.review_min_subtitle_cues,
        ),
        contact_sheet=FfmpegContactSheet(
            timeout_seconds=settings.media_contact_sheet_timeout_seconds
        ),
        object_store=store,
    )
    return DeliveryEnvelopeService(
        session,
        output_root=output_root,
        review_service=review_service,
        object_store=store,
        tenant_id=tenant_id,
    )


@router.get(
    "/api/v1/video-projects/{project_id}/delivery-envelope",
    operation_id="get_delivery_envelope",
    response_model=DeliveryEnvelopeOutput,
)
async def get_delivery_envelope(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> DeliveryEnvelopeOutput:
    svc = _delivery_service(session, tenant_id=account_context.tenant_id)
    try:
        envelope, _artifact_path = await svc.get_verified_latest(project_id)
        if session.in_transaction():
            await session.commit()
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    except VideoProjectReviewNotFound as exc:
        raise _not_found(exc) from exc
    except DeliveryEnvelopeNotReady as exc:
        raise ApiProblem(
            status=404,
            code=exc.code,
            title="Delivery envelope not ready",
            detail=str(exc),
        ) from exc
    except DeliveryContentHashMismatch as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Delivery integrity mismatch",
            detail="The final video content fingerprint could not be verified.",
        ) from exc
    return DeliveryEnvelopeOutput.model_validate(envelope.to_public_dict())


@router.get(
    "/api/v1/video-projects/{project_id}/delivery-bundle",
    operation_id="download_delivery_bundle",
)
async def download_delivery_bundle(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> Response:
    svc = _delivery_service(session, tenant_id=account_context.tenant_id)
    try:
        filename, bundle_bytes = await svc.build_delivery_bundle(
            project_id,
            cfg=settings,
        )
        if session.in_transaction():
            await session.commit()
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    except SagepackConfigurationError as exc:
        raise ApiProblem(
            status=503,
            code=exc.code,
            title="Bundle signing unavailable",
            detail="Delivery bundle signing is not configured on this environment.",
        ) from exc
    except VideoProjectReviewNotFound as exc:
        raise _not_found(exc) from exc
    except DeliveryEnvelopeNotReady as exc:
        raise ApiProblem(
            status=404,
            code=exc.code,
            title="Delivery envelope not ready",
            detail=str(exc),
        ) from exc
    except DeliveryContentHashMismatch as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Delivery integrity mismatch",
            detail="The final video content fingerprint could not be verified.",
        ) from exc
    except SagepackError as exc:
        raise ApiProblem(
            status=500,
            code="INTERNAL_ERROR",
            title="Delivery bundle packaging failed",
            detail="Unable to package the delivery bundle.",
        ) from exc

    return Response(
        content=bundle_bytes,
        media_type="application/vnd.sage.sagepack+zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
