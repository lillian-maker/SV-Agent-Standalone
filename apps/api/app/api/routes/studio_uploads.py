"""Direct upload HTTP routes (local HMAC-signed PUT & COS presigned PUT) (B3 / Q5-A / Req #6)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import bind_session_tenant
from app.adapters.storage.object_store import DualWriteObjectStore, build_object_store
from app.adapters.storage.tenant_paths import resolve_within_subdir
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.application.direct_uploads import (
    UPLOAD_EXPIRES_HEADER,
    UPLOAD_SIGNATURE_HEADER,
    WRITABLE_UPLOAD_STATUSES,
    DirectUploadError,
    commit_staged_local_upload,
    complete_direct_upload,
    get_upload_for_signature_put,
    get_verified_upload_for_tenant,
    initiate_direct_upload,
    stage_local_upload_stream,
    verify_upload_signature,
)
from app.application.studio_limits import (
    BUCKET_UPLOADS,
    RateLimitExceededError,
    enforce_tenant_rate_limit,
    enforce_tenant_rate_limit_committed,
)
from app.settings import settings

# Tenant-authenticated router (mounted with tenant_deps)
router = APIRouter(tags=["direct_uploads"])
# Self-guarded router (PUT /content authenticates strictly via HMAC signature headers)
content_router = APIRouter(tags=["direct_uploads"])

SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]


def _object_store(output_root: Path) -> DualWriteObjectStore:
    return build_object_store(
        output_root,
        bucket=settings.cos_bucket,
        region=settings.cos_region,
        secret_id=(
            settings.cos_secret_id.get_secret_value()
            if settings.cos_secret_id is not None
            else ""
        ),
        secret_key=(
            settings.cos_secret_key.get_secret_value()
            if settings.cos_secret_key is not None
            else ""
        ),
        prefix=settings.cos_prefix,
        legacy_read_prefixes=settings.parsed_cos_legacy_read_prefixes(),
        default_presign_ttl_seconds=settings.studio_upload_ttl_seconds,
        endpoint_url=settings.cos_endpoint_url,
    )


class UploadInitInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=180)
    content_type: str = Field(min_length=1, max_length=128)
    # Runtime ceiling is enforced against settings.studio_upload_{image,video}_max_bytes in initiate_direct_upload.
    size_bytes: int = Field(ge=1)
    purpose: str = Field(pattern="^(product_image|reference_video|shot_media)$")


class UploadInitOutput(BaseModel):
    upload_id: UUID
    upload_url: str
    method: str
    required_headers: dict[str, str]
    max_size_bytes: int
    expires_at: datetime


class UploadContentAckOutput(BaseModel):
    upload_id: UUID
    received_bytes: int


class UploadCompleteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class UploadCompleteOutput(BaseModel):
    upload_id: UUID
    verified: bool
    mime_type: str
    size_bytes: int
    sha256: str


@router.post(
    "/api/v1/uploads",
    response_model=UploadInitOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_direct_upload(
    payload: UploadInitInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> UploadInitOutput:
    output_root = Path(settings.video_project_output_dir).resolve()
    store = _object_store(output_root)
    try:
        # Commit rate-limit increment independently so 413/422 failures never roll it back.
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_UPLOADS,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
        async with session.begin():
            result = await initiate_direct_upload(
                session,
                tenant_id=account_context.tenant_id,
                filename=payload.filename,
                content_type=payload.content_type,
                size_bytes=payload.size_bytes,
                purpose=payload.purpose,
                object_store=store,
            )
    except RateLimitExceededError as exc:
        raise ApiProblem(
            status=429,
            code=exc.code,
            title="Rate limit exceeded",
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    except DirectUploadError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title="Upload initialization failed",
            detail=exc.detail,
        ) from exc
    return UploadInitOutput(
        upload_id=result.upload_id,
        upload_url=result.upload_url,
        method=result.method,
        required_headers=result.required_headers,
        max_size_bytes=result.max_size_bytes,
        expires_at=result.expires_at,
    )


@content_router.put(
    "/api/v1/uploads/{upload_id}/content",
    response_model=UploadContentAckOutput,
)
async def upload_direct_content_local(
    upload_id: UUID,
    request: Request,
    session: SessionDependency,
) -> UploadContentAckOutput:
    output_root = Path(settings.video_project_output_dir).resolve()
    record = await get_upload_for_signature_put(session, upload_id)
    if record is not None:
        # Detach before rollback so attributes remain readable without async lazy loads.
        session.expunge(record)
    if session.in_transaction():
        await session.rollback()
    if record is None:
        raise ApiProblem(
            status=404,
            code="UPLOAD_NOT_FOUND",
            title="Upload not found",
            detail="The requested upload ticket does not exist.",
        )
    try:
        verify_upload_signature(
            record,
            expires_header=request.headers.get(UPLOAD_EXPIRES_HEADER.lower()),
            signature_header=request.headers.get(UPLOAD_SIGNATURE_HEADER.lower()),
        )
    except DirectUploadError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title="Upload authorization failed",
            detail=exc.detail,
        ) from exc

    # Bind tenant from the signature-verified DB record and enforce uploads bucket (Req #6).
    bind_session_tenant(session, record.tenant_id)
    try:
        async with session.begin():
            await enforce_tenant_rate_limit(
                session,
                tenant_id=record.tenant_id,
                bucket_key=BUCKET_UPLOADS,
                limit=settings.studio_high_cost_rate_limit_per_minute,
            )
    except RateLimitExceededError as exc:
        raise ApiProblem(
            status=429,
            code=exc.code,
            title="Rate limit exceeded",
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc

    # Rework #3: reject overwrites of finalized uploads before touching disk.
    if record.status not in WRITABLE_UPLOAD_STATUSES:
        raise ApiProblem(
            status=409,
            code="UPLOAD_ALREADY_FINALIZED",
            title="Upload already finalized",
            detail="This upload has already been finalized and cannot be overwritten.",
        )

    try:
        tmp_path, target_path, received = await stage_local_upload_stream(
            record,
            body_stream=request.stream(),
            declared_content_type=request.headers.get("content-type"),
            output_root=output_root,
        )
    except DirectUploadError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title="Upload content rejected",
            detail=exc.detail,
        ) from exc

    # DEF-W1-002: Hold FOR UPDATE on the DB row BEFORE atomically renaming temp file into place.
    try:
        async with session.begin():
            fresh = await get_upload_for_signature_put(session, upload_id, for_update=True)
            if fresh is None:
                raise ApiProblem(
                    status=404,
                    code="UPLOAD_NOT_FOUND",
                    title="Upload not found",
                    detail="The requested upload ticket does not exist.",
                )
            if fresh.status not in WRITABLE_UPLOAD_STATUSES:
                raise ApiProblem(
                    status=409,
                    code="UPLOAD_ALREADY_FINALIZED",
                    title="Upload already finalized",
                    detail="This upload has already been finalized and cannot be overwritten.",
                )
            fresh.status = "uploaded"
            fresh.actual_size_bytes = received
            fresh.updated_at = datetime.now(UTC)
            await session.flush()
            commit_staged_local_upload(tmp_path, target_path)
    finally:
        tmp_path.unlink(missing_ok=True)

    return UploadContentAckOutput(upload_id=upload_id, received_bytes=received)


@router.get("/api/v1/uploads/{upload_id}/file")
async def download_direct_upload_file(
    upload_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> FileResponse:
    """Serve a verified tenant-owned upload via web session cookie or v3 resource ticket."""
    record = await get_verified_upload_for_tenant(
        session,
        tenant_id=account_context.tenant_id,
        upload_id=upload_id,
    )
    if record is None:
        raise ApiProblem(
            status=404,
            code="UPLOAD_NOT_FOUND",
            title="Upload not found",
            detail="The requested verified upload does not exist.",
        )
    is_reference_video = record.purpose == "reference_video"
    output_root = Path(settings.video_project_output_dir).resolve()
    store = _object_store(output_root)
    materialized = await store.materialize(record.object_key)
    expected_subdir = f"tenants/{account_context.tenant_id}/uploads/{record.id}"
    resolved = (
        resolve_within_subdir(output_root, expected_subdir, materialized)
        if materialized is not None
        else None
    )
    if resolved is None:
        raise ApiProblem(
            status=404,
            code="UPLOAD_NOT_FOUND",
            title="Upload not found",
            detail="The requested verified upload file is unavailable.",
        )
    if isinstance(session, AsyncSession):
        from app.application.points_ledger import (
            ArtifactWaivedNotDeliverableError,
            PointsLedgerService,
        )

        try:
            ledger_svc = PointsLedgerService(session)
            if record.sha256:
                await ledger_svc.assert_sha256_not_tenant_waiver_blocked(record.sha256)
            else:
                await ledger_svc.assert_file_not_tenant_waiver_blocked(resolved)
        except ArtifactWaivedNotDeliverableError as exc:
            raise ApiProblem(
                status=409,
                code=exc.code,
                title="Artifact not deliverable",
                detail=str(exc),
            ) from exc
    if is_reference_video and not settings.reference_video_allow_inline_preview:
        raise ApiProblem(
            status=403,
            code="UPLOAD_DOWNLOAD_RESTRICTED",
            title="Reference video download restricted",
            detail="Reference videos cannot be downloaded; they are used for structural analysis only.",
        )
    return FileResponse(
        resolved,
        media_type=record.verified_mime_type or record.declared_content_type,
        filename=record.filename,
        content_disposition_type="inline",
        headers={
            "Cache-Control": "no-store" if is_reference_video else "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/api/v1/uploads/{upload_id}/complete",
    response_model=UploadCompleteOutput,
)
async def complete_direct_upload_route(
    upload_id: UUID,
    payload: UploadCompleteInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> UploadCompleteOutput:
    output_root = Path(settings.video_project_output_dir).resolve()
    store = _object_store(output_root)
    upload_error: DirectUploadError | None = None
    result = None
    async with session.begin():
        try:
            result = await complete_direct_upload(
                session,
                tenant_id=account_context.tenant_id,
                upload_id=upload_id,
                expected_sha256=payload.expected_sha256,
                object_store=store,
                output_root=output_root,
            )
        except DirectUploadError as exc:
            # Persist status='rejected' / 'expired' transitions before surfacing the 4xx error.
            upload_error = exc
    if upload_error is not None:
        raise ApiProblem(
            status=upload_error.status,
            code=upload_error.code,
            title="Upload verification failed",
            detail=upload_error.detail,
        ) from upload_error
    assert result is not None
    return UploadCompleteOutput(
        upload_id=result.upload_id,
        verified=result.verified,
        mime_type=result.mime_type,
        size_bytes=result.size_bytes,
        sha256=result.sha256,
    )
