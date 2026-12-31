import hashlib
import logging
import os
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.adapters.connectors.ssrf import (
    SourceFetchBlocked,
    SsrfGuard,
    validate_motion_video_url,
)
from app.adapters.db.motion_reference_repository import (
    MotionPresetConflictError,
    MotionReferencePresetRepository,
)
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.video_project_models import VideoProjectEventRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.adapters.media.magic import validate_video_dimensions, validate_video_magic
from app.adapters.storage.object_store import DualWriteObjectStore, build_object_store
from app.adapters.storage.tenant_paths import (
    parse_tenant_motion_reference_key,
    resolve_within_subdir,
    tenant_motion_reference_relative_path,
    validate_project_storage_path,
)
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.api.routes.product_imports import get_ssrf_guard
from app.api.routes.video_project_reconciliation import (
    router as reconciliation_router,
)
from app.api.schemas.video_project_reviews import (
    VideoProjectReviewInput,
    VideoProjectReviewOutput,
    video_project_review_output,
)
from app.api.schemas.video_projects import (
    MotionReferencePresetInput,
    MotionReferencePresetOutput,
    MotionReferenceUploadOutput,
    PointsLedgerEntryOutput,
    VideoProjectAssetOutput,
    VideoProjectBriefUpdateInput,
    VideoProjectBudgetOutput,
    VideoProjectDecisionInput,
    VideoProjectDuplicateInput,
    VideoProjectInput,
    VideoProjectLedgerOutput,
    VideoProjectOutput,
    VideoProjectReceiptOutput,
    VideoProjectSkipInput,
    VideoSceneOutput,
    video_project_asset_output,
    video_project_output,
    video_scene_output,
)
from app.application.outbox import publish_video_project_outbox
from app.application.points_ledger import ArtifactWaivedNotDeliverableError
from app.application.products import ProductNotFoundError
from app.application.video_project_assets import (
    VideoProjectAssetInvalid,
    VideoProjectAssetNotFound,
    VideoProjectAssetService,
    VideoProjectAssetTooLarge,
    VideoProjectAssetTypeUnsupported,
)
from app.application.video_project_reviews import (
    ReviewBundleUnavailable,
    ReviewGateBlocked,
    VideoProjectReviewNotFound,
    VideoProjectReviewService,
)
from app.application.video_projects import (
    StepSubmitUnreconciled,
    VideoProjectCommand,
    VideoProjectNotFound,
    VideoProjectRunner,
    VideoProjectService,
)
from app.domain.sv_agent.errors import SeparationOfDutiesViolation
from app.domain.video.assets import AssetKind
from app.domain.video.budget import (
    detailed_budget_snapshot,
    usage_from_events,
)
from app.domain.video.context_pointers import ContextPointerValidationError
from app.domain.video.contracts import scene_requires_motion_video
from app.domain.video.media_assets import (
    MediaAssetArchivedError,
    MediaAssetError,
    MediaAssetNotFoundError,
    MediaAssetReviewNotPassedError,
    MediaAssetRightsBlockedError,
    MediaAssetUnavailableError,
    ReusedAssetSelection,
)
from app.domain.video.projects import (
    FactBindingRequired,
    FactSelectionInvalid,
    FactSnapshotMismatch,
    FactSnapshotNotReady,
    FactStateDegraded,
    InvalidVideoProjectTransition,
    SceneBriefInvalid,
    VideoProject,
    VideoProjectRevisionConflict,
)
from app.domain.video.review import ReviewThresholds
from app.domain.video.scenes import SCENE_CATALOG
from app.ports.media_intake import DownloadedMedia, MediaProbeError
from app.ports.media_review import MediaContactSheetError
from app.ports.object_store import ObjectStoreError
from app.settings import settings
from app.worker.tasks import dispatch_video_project_step

router = APIRouter(tags=["video-projects"])
router.include_router(reconciliation_router)
LOGGER = logging.getLogger(__name__)

_MOTION_SUFFIX_MIME = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".m4v": "video/x-m4v",
}


def _object_store(output_root: Path) -> DualWriteObjectStore:
    return build_object_store(
        output_root,
        bucket=settings.cos_bucket,
        region=settings.cos_region,
        secret_id=(
            settings.cos_secret_id.get_secret_value() if settings.cos_secret_id is not None else ""
        ),
        secret_key=(
            settings.cos_secret_key.get_secret_value()
            if settings.cos_secret_key is not None
            else ""
        ),
        prefix=settings.cos_prefix,
        legacy_read_prefixes=settings.parsed_cos_legacy_read_prefixes(),
        default_presign_ttl_seconds=settings.cos_presign_ttl_seconds,
    )


def _not_found(exc: Exception) -> ApiProblem:
    return ApiProblem(
        status=404,
        code="VIDEO_PROJECT_NOT_FOUND",
        title="Video project not found",
        detail="The requested video project does not exist.",
    )


def _conflict(exc: Exception) -> ApiProblem:
    return ApiProblem(
        status=409,
        code=getattr(exc, "code", "VIDEO_PROJECT_CONFLICT"),
        title="Video project conflict",
        detail=str(exc),
    )


@router.get(
    "/api/v1/video-scenes",
    response_model=list[VideoSceneOutput],
)
async def list_video_scenes() -> list[VideoSceneOutput]:
    return [video_scene_output(scene) for scene in SCENE_CATALOG]


def _motion_reference_not_found() -> ApiProblem:
    return ApiProblem(
        status=404,
        code="MOTION_REFERENCE_NOT_FOUND",
        title="Motion reference not found",
        detail="The requested motion reference does not exist.",
    )


def _motion_preset_not_found() -> ApiProblem:
    return ApiProblem(
        status=404,
        code="MOTION_PRESET_NOT_FOUND",
        title="Motion reference preset not found",
        detail="The requested motion reference preset does not exist.",
    )


def _motion_preset_output(
    preset: object,
) -> MotionReferencePresetOutput:
    from app.adapters.db.motion_reference_models import MotionReferencePresetRecord

    assert isinstance(preset, MotionReferencePresetRecord)
    scope: Literal["tenant", "raw"] = "raw" if preset.storage_scope == "raw" else "tenant"
    return MotionReferencePresetOutput(
        key=preset.preset_key,
        label=preset.label,
        description=preset.description,
        duration_seconds=preset.duration_seconds,
        object_key=preset.object_key,
        storage_scope=scope,
    )


@router.get(
    "/api/v1/video-projects/motion-references/presets",
    response_model=list[MotionReferencePresetOutput],
)
async def list_motion_reference_presets(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[MotionReferencePresetOutput]:
    presets = await MotionReferencePresetRepository(session).list_active()
    return [_motion_preset_output(preset) for preset in presets]


@router.post(
    "/api/v1/video-projects/motion-references/presets",
    response_model=MotionReferencePresetOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_motion_reference_preset(
    payload: MotionReferencePresetInput,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> MotionReferencePresetOutput:
    if payload.storage_scope != "tenant":
        raise ApiProblem(
            status=422,
            code="MOTION_REFERENCE_INVALID",
            title="Motion reference invalid",
            detail="Only tenant-scoped motion reference presets may be created via the API.",
        )
    raw_key = payload.object_key.strip()
    if raw_key.lower().startswith(("http://", "https://")) or "?" in raw_key or "\\" in raw_key:
        raise ApiProblem(
            status=422,
            code="MOTION_REFERENCE_INVALID",
            title="Motion reference invalid",
            detail="Preset object_key must be a tenant object key, not a URL.",
        )
    parsed = parse_tenant_motion_reference_key(raw_key)
    if parsed is None:
        raise ApiProblem(
            status=422,
            code="MOTION_REFERENCE_INVALID",
            title="Motion reference invalid",
            detail="Preset object_key must match tenants/{tenant_id}/motion-references/{filename}.",
        )
    owner_tenant_id, filename = parsed
    if owner_tenant_id != account_context.tenant_id:
        raise _motion_reference_not_found()
    if Path(filename).suffix.lower() not in _MOTION_SUFFIX_MIME:
        raise ApiProblem(
            status=422,
            code="MOTION_REFERENCE_INVALID",
            title="Motion reference invalid",
            detail="Preset object_key must reference a supported video file.",
        )
    output_root = Path(settings.video_project_output_dir).resolve()
    materialized = await _object_store(output_root).materialize(raw_key)
    if materialized is None or not materialized.is_file():
        raise _motion_reference_not_found()
    try:
        async with session.begin():
            preset = await MotionReferencePresetRepository(session).create(
                preset_key=payload.preset_key.strip(),
                label=payload.label.strip(),
                description=payload.description.strip(),
                object_key=raw_key,
                storage_scope="tenant",
                duration_seconds=payload.duration_seconds,
            )
    except MotionPresetConflictError as exc:
        raise ApiProblem(
            status=409,
            code="MOTION_PRESET_CONFLICT",
            title="Motion reference preset conflict",
            detail=str(exc),
        ) from exc
    return _motion_preset_output(preset)


@router.delete(
    "/api/v1/video-projects/motion-references/presets/{preset_key}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_motion_reference_preset(
    preset_key: str,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> None:
    async with session.begin():
        deleted = await MotionReferencePresetRepository(session).soft_delete(preset_key)
    if not deleted:
        raise _motion_preset_not_found()


@router.post(
    "/api/v1/video-projects/motion-references",
    response_model=MotionReferenceUploadOutput,
    status_code=status.HTTP_201_CREATED,
)
async def upload_motion_reference(
    request: Request,
    file: Annotated[UploadFile, File()],
    account_context: AccountContextDependency,
) -> MotionReferenceUploadOutput:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in _MOTION_SUFFIX_MIME:
        raise ApiProblem(
            status=422,
            code="MEDIA_ASSET_TYPE_UNSUPPORTED",
            title="Media asset type unsupported",
            detail="Upload an MP4, MOV, WEBM or M4V motion reference video.",
        )
    mime_type = _MOTION_SUFFIX_MIME[suffix]
    output_root = Path(settings.video_project_output_dir).resolve()
    motion_dir = output_root / "tenants" / str(account_context.tenant_id) / "motion-references"
    motion_dir.mkdir(parents=True, exist_ok=True)
    temp_path = motion_dir / f".motion-{uuid4().hex}{suffix}"
    hasher = hashlib.sha256()
    header = b""
    size_bytes = 0
    try:
        with temp_path.open("wb") as handle:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                if len(header) < 64:
                    header += chunk[: 64 - len(header)]
                size_bytes += len(chunk)
                if size_bytes > settings.video_project_asset_max_bytes:
                    raise ApiProblem(
                        status=413,
                        code="MEDIA_ASSET_TOO_LARGE",
                        title="Media asset too large",
                        detail="The motion reference exceeds the configured size limit.",
                    )
                hasher.update(chunk)
                handle.write(chunk)
        if size_bytes == 0:
            raise ApiProblem(
                status=422,
                code="MEDIA_ASSET_INVALID",
                title="Media asset invalid",
                detail="The uploaded motion reference is empty.",
            )
        try:
            validate_video_magic(suffix, header)
        except ValueError as exc:
            raise ApiProblem(
                status=422,
                code="MEDIA_ASSET_INVALID",
                title="Media asset invalid",
                detail="The uploaded file content does not match its declared video format.",
            ) from exc
        sha256 = hasher.hexdigest()
        try:
            probed = await FfprobeMediaProbe().probe(
                DownloadedMedia(
                    path=temp_path,
                    sha256=sha256,
                    size_bytes=size_bytes,
                    mime_type=mime_type,
                )
            )
        except MediaProbeError as exc:
            raise ApiProblem(
                status=422,
                code="MEDIA_ASSET_INVALID",
                title="Media asset invalid",
                detail="The uploaded file is not a readable video.",
            ) from exc
        try:
            validate_video_dimensions(width=probed.width, height=probed.height)
        except ValueError as exc:
            raise ApiProblem(
                status=422,
                code="MEDIA_ASSET_INVALID",
                title="Media asset invalid",
                detail=str(exc),
            ) from exc
        filename = f"{sha256}{suffix}"
        final_path = motion_dir / filename
        temp_path.replace(final_path)
        relative_path = tenant_motion_reference_relative_path(
            account_context.tenant_id, filename
        )
        store = _object_store(output_root)
        storage_degraded = False
        try:
            await store.put_file(relative_path, final_path, content_type=mime_type)
        except ObjectStoreError as exc:
            storage_degraded = True
            LOGGER.warning(
                "motion reference object store sync failed; storage_sync=local_only_degraded",
                extra={
                    "event": "object_store_sync_degraded",
                    "storage_sync": "local_only_degraded",
                    "relative_path": relative_path,
                    "error_code": exc.code,
                    "error_detail": str(exc)[:500],
                },
            )
        download_path = f"/api/v1/video-projects/motion-references/{filename}"
        return MotionReferenceUploadOutput(
            filename=filename,
            sha256=sha256,
            size_bytes=size_bytes,
            duration_seconds=probed.duration_seconds,
            width=probed.width,
            height=probed.height,
            object_key=relative_path,
            download_path=download_path,
            storage_backend=(
                "local_only_degraded"
                if storage_degraded
                else ("cos" if store.remote_enabled else "local")
            ),
        )
    finally:
        if temp_path.exists():
            temp_path.unlink()


@router.get(
    "/api/v1/video-projects/motion-references/{filename}",
    name="download_motion_reference",
)
async def download_motion_reference(
    filename: str,
    account_context: AccountContextDependency,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileResponse:
    if "/" in filename or "\\" in filename or filename.startswith("."):
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Media asset not found",
            detail="The requested motion reference does not exist.",
        )
    output_root = Path(settings.video_project_output_dir).resolve()
    store = _object_store(output_root)
    relative_path = tenant_motion_reference_relative_path(account_context.tenant_id, filename)
    expected_subdir = f"tenants/{account_context.tenant_id}/motion-references"
    path = await store.materialize(relative_path)
    # Read-only compatibility for pre-M2-2 legacy motion references is restricted
    # strictly to the explicitly configured REM_LEGACY_TENANT_ID.
    if (
        (path is None or not path.is_file())
        and settings.legacy_tenant_id
        and settings.legacy_tenant_id.strip() == str(account_context.tenant_id)
    ):
        expected_subdir = "motion-references"
        legacy_relative = f"motion-references/{filename}"
        path = await store.materialize(legacy_relative)
    resolved = (
        resolve_within_subdir(output_root, expected_subdir, path)
        if path is not None
        else None
    )
    if resolved is None:
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Media asset not found",
            detail="The requested motion reference does not exist.",
        )
    if isinstance(session, AsyncSession):
        from app.application.points_ledger import (
            ArtifactWaivedNotDeliverableError,
            PointsLedgerService,
        )

        try:
            await PointsLedgerService(session).assert_file_not_tenant_waiver_blocked(resolved)
        except ArtifactWaivedNotDeliverableError as exc:
            raise ApiProblem(
                status=409,
                code=exc.code,
                title="Artifact not deliverable",
                detail=str(exc),
            ) from exc
    suffix = resolved.suffix.lower()
    media_type = _MOTION_SUFFIX_MIME.get(suffix, "video/mp4")
    return FileResponse(resolved, media_type=media_type, filename=filename)


async def _validate_brief_motion_url(
    scene_key: str,
    brief: dict[str, object],
    guard: SsrfGuard,
    *,
    allow_blank_when_required: bool,
) -> None:
    motion_video_url = brief.get("motion_video_url")
    if motion_video_url is None:
        return
    if not isinstance(motion_video_url, str):
        raise ApiProblem(
            status=422,
            code="MOTION_URL_INVALID",
            title="Motion video URL invalid",
            detail="brief.motion_video_url must be a public https URL.",
        )
    stripped = motion_video_url.strip()
    if not stripped:
        if allow_blank_when_required:
            return
        raise ApiProblem(
            status=422,
            code="MOTION_URL_INVALID",
            title="Motion video URL invalid",
            detail="brief.motion_video_url must be a public https URL.",
        )
    try:
        await validate_motion_video_url(stripped, guard)
    except SourceFetchBlocked as exc:
        raise ApiProblem(
            status=422,
            code="MOTION_URL_INVALID",
            title="Motion video URL invalid",
            detail="brief.motion_video_url must be a public https URL.",
        ) from exc


def _product_not_found() -> ApiProblem:
    return ApiProblem(
        status=404,
        code="PRODUCT_NOT_FOUND",
        title="Product not found",
        detail="The requested product does not exist.",
    )


def _fact_binding_problem(exc: Exception) -> ApiProblem:
    if isinstance(exc, FactStateDegraded):
        return ApiProblem(
            status=409,
            code=exc.code,
            title="Bound facts degraded",
            detail=str(exc),
        )
    return ApiProblem(
        status=422,
        code=getattr(exc, "code", "FACT_BINDING_INVALID"),
        title="Fact binding invalid",
        detail=str(exc),
    )


async def _validate_brief_motion_object_key(
    brief: dict[str, object],
    session: AsyncSession,
    tenant_id: UUID,
) -> None:
    raw_value = brief.get("motion_reference_object_key")
    if raw_value is None:
        return
    if not isinstance(raw_value, str):
        raise ApiProblem(
            status=422,
            code="MOTION_REFERENCE_INVALID",
            title="Motion reference invalid",
            detail="brief.motion_reference_object_key must be a tenant object key.",
        )
    key = raw_value.strip()
    if not key:
        return
    if (
        key.lower().startswith(("http://", "https://"))
        or "?" in key
        or "\\" in key
        or ".." in key.split("/")
        or any(ord(ch) < 32 for ch in key)
    ):
        raise ApiProblem(
            status=422,
            code="MOTION_REFERENCE_INVALID",
            title="Motion reference invalid",
            detail="brief.motion_reference_object_key must be an object key, not a URL.",
        )
    parsed = parse_tenant_motion_reference_key(key)
    if parsed is not None:
        owner_tenant_id, filename = parsed
        if owner_tenant_id != tenant_id:
            raise _motion_reference_not_found()
        if Path(filename).suffix.lower() not in _MOTION_SUFFIX_MIME:
            raise ApiProblem(
                status=422,
                code="MOTION_REFERENCE_INVALID",
                title="Motion reference invalid",
                detail="brief.motion_reference_object_key must reference a supported video file.",
            )
        return
    # Allow ops-seeded raw presets explicitly owned by the active tenant.
    preset = await MotionReferencePresetRepository(session).get_active_by_object_key(key)
    await session.rollback()
    if preset is None:
        raise _motion_reference_not_found()


@router.post(
    "/api/v1/video-projects",
    response_model=VideoProjectOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_video_project(
    payload: VideoProjectInput,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    guard: Annotated[SsrfGuard, Depends(get_ssrf_guard)],
    account_context: AccountContextDependency,
) -> VideoProjectOutput:
    from app.application.studio_idempotency import (
        StudioIdempotencyConflictError,
        lookup_idempotency_record,
        store_idempotency_record,
    )
    from app.application.studio_limits import (
        BUCKET_STUDIO_WRITE,
        RateLimitExceededError,
        enforce_tenant_rate_limit_committed,
    )

    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_WRITE,
            limit=settings.studio_write_rate_limit_per_minute,
        )
    except RateLimitExceededError as exc:
        raise ApiProblem(
            status=429,
            code=exc.code,
            title="Rate limited",
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc

    raw_idem_key = request.headers.get("Idempotency-Key")
    idem_key = raw_idem_key.strip() if raw_idem_key and raw_idem_key.strip() else None
    idem_payload = payload.model_dump(mode="json") if idem_key is not None else None

    await _validate_brief_motion_object_key(
        payload.brief,
        session,
        account_context.tenant_id,
    )
    await _validate_brief_motion_url(
        payload.scene_key.value,
        payload.brief,
        guard,
        allow_blank_when_required=scene_requires_motion_video(payload.scene_key),
    )
    principal = getattr(request.state, "auth_principal", None)
    creator_id = (
        account_context.user_id
        or (getattr(principal, "actor_id", None) if principal is not None else None)
    )
    output_root = Path(settings.video_project_output_dir).resolve()
    store = _object_store(output_root)
    try:
        async with session.begin():
            if idem_key is not None:
                replay = await lookup_idempotency_record(
                    session,
                    tenant_id=account_context.tenant_id,
                    operation="legacy_video_projects_create",
                    idempotency_key=idem_key,
                    request_payload=idem_payload,
                )
                if replay is not None:
                    return VideoProjectOutput.model_validate(replay[1])
            project = await VideoProjectService(
                session,
                output_root=output_root,
                object_store=store,
            ).create(
                VideoProjectCommand(
                    scene=payload.scene_key,
                    title=payload.title,
                    brief=payload.brief,
                    product_id=payload.product_id,
                    fact_snapshot_id=payload.fact_snapshot_id,
                    selected_fact_ids=(
                        tuple(payload.selected_fact_ids)
                        if payload.selected_fact_ids is not None
                        else None
                    ),
                    excluded_fact_ids=tuple(payload.excluded_fact_ids),
                    created_by_user_id=creator_id,
                    reused_assets=tuple(
                        ReusedAssetSelection(asset_id=item.asset_id, role=item.role)
                        for item in payload.reused_assets
                    ),
                    context_pointers=payload.context_pointers,
                )
            )
            out = video_project_output(project)
            if idem_key is not None:
                await store_idempotency_record(
                    session,
                    tenant_id=account_context.tenant_id,
                    operation="legacy_video_projects_create",
                    idempotency_key=idem_key,
                    request_payload=idem_payload,
                    response_status=201,
                    response_body=out.model_dump(mode="json"),
                )
    except StudioIdempotencyConflictError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Idempotency conflict",
            detail=str(exc),
        ) from exc
    except ContextPointerValidationError as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Context pointer invalid",
            detail=exc.detail,
        ) from exc
    except ProductNotFoundError as exc:
        raise _product_not_found() from exc
    except MediaAssetNotFoundError as exc:
        raise ApiProblem(
            status=404,
            code=exc.code,
            title="Media asset not found",
            detail="The requested media asset does not exist.",
        ) from exc
    except (MediaAssetReviewNotPassedError, MediaAssetRightsBlockedError) as exc:
        raise ApiProblem(
            status=403,
            code=exc.code,
            title="Media asset reuse blocked",
            detail=str(exc),
        ) from exc
    except (MediaAssetArchivedError, MediaAssetUnavailableError) as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Media asset unavailable",
            detail=str(exc),
        ) from exc
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    except MediaAssetError as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Invalid reused media asset",
            detail=str(exc),
        ) from exc
    except (
        FactBindingRequired,
        FactSnapshotNotReady,
        FactSnapshotMismatch,
        FactSelectionInvalid,
    ) as exc:
        raise _fact_binding_problem(exc) from exc
    except SceneBriefInvalid as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Scene input missing",
            detail=str(exc),
        ) from exc
    return video_project_output(project)


@router.get(
    "/api/v1/video-projects",
    response_model=list[VideoProjectOutput],
)
async def list_video_projects(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[VideoProjectOutput]:
    projects = await VideoProjectService(session).list_recent(limit=limit)
    return [video_project_output(project) for project in projects]


@router.get(
    "/api/v1/video-projects/{project_id}",
    response_model=VideoProjectOutput,
)
async def get_video_project(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectOutput:
    try:
        project = await VideoProjectService(session).get(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    return video_project_output(project)


@router.post(
    "/api/v1/video-projects/{project_id}/assets",
    response_model=VideoProjectAssetOutput,
    status_code=status.HTTP_201_CREATED,
)
async def upload_project_asset(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    kind: Annotated[AssetKind, Form()],
    file: Annotated[UploadFile, File()],
) -> VideoProjectAssetOutput:
    output_root = Path(settings.video_project_output_dir).resolve()
    store = _object_store(output_root)
    try:
        async with session.begin():
            asset = await VideoProjectAssetService(
                session,
                probe=FfprobeMediaProbe(),
                output_root=output_root,
                max_bytes=settings.video_project_asset_max_bytes,
                object_store=store,
            ).add(
                project_id,
                kind=kind,
                upload=file,
                filename=file.filename,
                content_type=file.content_type,
            )
    except VideoProjectAssetNotFound as exc:
        raise _not_found(exc) from exc
    except VideoProjectAssetTooLarge as exc:
        raise ApiProblem(
            status=413,
            code=exc.code,
            title="Media asset too large",
            detail=str(exc),
        ) from exc
    except VideoProjectAssetTypeUnsupported as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Media asset type unsupported",
            detail=str(exc),
        ) from exc
    except VideoProjectAssetInvalid as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Media asset invalid",
            detail=str(exc),
        ) from exc
    return video_project_asset_output(asset)


@router.get("/api/v1/video-projects/{project_id}/assets/{asset_id}/file")
async def download_project_asset(
    project_id: UUID,
    asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> FileResponse:
    asset = await VideoProjectRepository(session).get_asset(project_id, asset_id)
    if asset is None:
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Media asset not found",
            detail="The requested media asset does not exist.",
        )
    from app.application.points_ledger import (
        ArtifactWaivedNotDeliverableError,
        PointsLedgerService,
    )

    try:
        await PointsLedgerService(session).assert_project_asset_deliverable(
            project_id,
            asset_sha256=asset.sha256,
        )
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    safe_rel = validate_project_storage_path(
        asset.storage_path,
        tenant_id=account_context.tenant_id,
        project_id=project_id,
    )
    if safe_rel is None:
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Media asset not found",
            detail="The stored media asset is unavailable.",
        )
    output_root = Path(settings.video_project_output_dir).resolve()
    expected_subdir = (
        f"tenants/{account_context.tenant_id}/{project_id}"
        if safe_rel.startswith("tenants/")
        else f"{project_id}"
    )
    path = await _object_store(output_root).materialize(safe_rel)
    resolved = (
        resolve_within_subdir(output_root, expected_subdir, path)
        if path is not None
        else None
    )
    if resolved is None:
        raise ApiProblem(
            status=404,
            code="MEDIA_ASSET_NOT_FOUND",
            title="Media asset not found",
            detail="The stored media asset is unavailable.",
        )
    try:
        await PointsLedgerService(session).assert_project_asset_deliverable(
            project_id,
            asset_sha256=asset.sha256,
            file_path=resolved,
        )
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    return FileResponse(
        resolved,
        media_type=asset.mime_type,
        filename=f"{asset.id}{resolved.suffix}",
    )


@router.get(
    "/api/v1/video-projects/{project_id}/budget",
    response_model=VideoProjectBudgetOutput,
)
async def get_project_budget(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectBudgetOutput:
    try:
        await VideoProjectService(session).get(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    # Same unbounded query used by DbVideoProjectStepJournal._usage_in_session.
    records = await VideoProjectRepository(session).list_budget_events(project_id)
    usage = usage_from_events((record.event_type, record.payload) for record in records)
    ledger_summary = await PointsLedgerRepository(session).get_project_summary(project_id)
    snapshot = detailed_budget_snapshot(
        settings.video_project_budget_limits(),
        usage,
        credits_reserved=ledger_summary.credits_reserved_active,
        credits_settled=ledger_summary.credits_settled,
    )
    return VideoProjectBudgetOutput(
        usage=snapshot["usage"],
        limits=snapshot["limits"],
        remaining=snapshot["remaining"],
        exhausted=snapshot["exhausted"],
        exceeded_dimensions=snapshot["exceeded_dimensions"],
        credits_reserved=ledger_summary.credits_reserved_active,
        credits_settled=ledger_summary.credits_settled,
        credits_released=ledger_summary.credits_released,
        estimated_cost_cny=(
            None
            if ledger_summary.is_legacy_unpriced
            else str(ledger_summary.estimated_cost_cny)
        ),
        price_card_version=ledger_summary.latest_price_card_version,
        price_card_versions=list(ledger_summary.price_card_versions),
        pricing_mode=ledger_summary.pricing_mode,
        is_legacy_unpriced=ledger_summary.is_legacy_unpriced,
        live_charge_enabled=settings.store_workflow_live_charge_enabled,
    )


@router.get(
    "/api/v1/video-projects/{project_id}/ledger",
    response_model=VideoProjectLedgerOutput,
)
async def get_project_ledger(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectLedgerOutput:
    try:
        await VideoProjectService(session).get(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    ledger_repo = PointsLedgerRepository(session)
    summary = await ledger_repo.get_project_summary(project_id)
    records = await ledger_repo.list_project_entries(project_id)
    return VideoProjectLedgerOutput(
        project_id=project_id,
        entry_count=summary.entry_count,
        credits_reserved_active=summary.credits_reserved_active,
        credits_settled=summary.credits_settled,
        credits_released=summary.credits_released,
        estimated_cost_cny=(
            None if summary.is_legacy_unpriced else str(summary.estimated_cost_cny)
        ),
        price_card_versions=list(summary.price_card_versions),
        pricing_mode=summary.pricing_mode,
        is_legacy_unpriced=summary.is_legacy_unpriced,
        live_charge_enabled=settings.store_workflow_live_charge_enabled,
        entries=[
            PointsLedgerEntryOutput(
                id=rec.id,
                sequence=rec.sequence,
                reservation_id=rec.reservation_id,
                entry_type=rec.entry_type,  # type: ignore[arg-type]
                scope_type=rec.scope_type,  # type: ignore[arg-type]
                step_key=rec.step_key,
                operation=rec.operation,  # type: ignore[arg-type]
                provider=rec.provider,
                model=rec.model,
                price_card_version=rec.price_card_version,
                pricing_mode="live" if rec.pricing_mode == "live" else "synthetic",
                live_charge_applied=rec.live_charge_applied,
                credits=rec.credits,
                estimated_cost_cny=str(rec.estimated_cost_cny),
                cost_per_credit_cny=str(rec.cost_per_credit_cny),
                units=dict(rec.units or {}),
                outcome=rec.outcome,
                reason_code=rec.reason_code,
                reporting_mode=rec.reporting_mode,
                cost_cap_breach_post_hoc=bool(
                    isinstance(rec.entry_metadata, dict)
                    and rec.entry_metadata.get("cost_cap_breach_post_hoc")
                ),
                usage_estimated=bool(
                    isinstance(rec.entry_metadata, dict)
                    and rec.entry_metadata.get("usage_estimated")
                ),
                created_at=rec.created_at,
            )
            for rec in records
        ],
    )


@router.get(
    "/api/v1/video-projects/{project_id}/review",
    response_model=VideoProjectReviewOutput,
)
async def get_project_review(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectReviewOutput:
    try:
        review = await _review_service(session).get(project_id)
    except VideoProjectReviewNotFound as exc:
        raise _not_found(exc) from exc
    return video_project_review_output(review)


@router.post(
    "/api/v1/video-projects/{project_id}/review",
    response_model=VideoProjectReviewOutput,
)
async def record_project_review(
    project_id: UUID,
    payload: VideoProjectReviewInput,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectReviewOutput:
    account_ctx = getattr(request.state, "account_context", None)
    principal = getattr(request.state, "auth_principal", None)
    authoritative_reviewer = (
        (account_ctx.user_id if account_ctx is not None and account_ctx.user_id else None)
        or (getattr(principal, "actor_id", None) if principal is not None else None)
    )
    if not isinstance(authoritative_reviewer, str) or not authoritative_reviewer.strip():
        raise ApiProblem(
            status=401,
            code="ACTOR_UNAUTHORIZED",
            title="Authenticated reviewer required",
            detail="A verified user identity is required to record a human review.",
        )
    try:
        async with session.begin():
            review = await _review_service(session).record_human_review(
                project_id,
                reviewer=authoritative_reviewer.strip(),
                decision=payload.decision,
                notes=payload.notes,
            )
    except VideoProjectReviewNotFound as exc:
        raise _not_found(exc) from exc
    except SeparationOfDutiesViolation as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Separation of duties violation",
            detail=str(exc),
        ) from exc
    except ReviewGateBlocked as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Review gate blocked",
            detail=str(exc),
        ) from exc
    return video_project_review_output(review)


@router.get("/api/v1/video-projects/{project_id}/review/bundle")
async def download_project_review_bundle(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileResponse:
    from app.application.points_ledger import (
        ArtifactWaivedNotDeliverableError,
        PointsLedgerService,
    )

    try:
        await PointsLedgerService(session).assert_project_artifact_deliverable(project_id)
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    try:
        path = await _review_service(session).bundle(project_id)
    except VideoProjectReviewNotFound as exc:
        raise _not_found(exc) from exc
    except ReviewBundleUnavailable as exc:
        raise ApiProblem(
            status=404,
            code=exc.code,
            title="Review bundle unavailable",
            detail=str(exc),
        ) from exc
    except MediaContactSheetError as exc:
        raise ApiProblem(
            status=503,
            code="REVIEW_BUNDLE_UNAVAILABLE",
            title="Review bundle unavailable",
            detail="The contact sheet could not be generated.",
        ) from exc
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"review-{project_id}.zip",
        background=BackgroundTask(os.unlink, path),
    )


@router.get(
    "/api/v1/video-projects/{project_id}/receipts",
    response_model=list[VideoProjectReceiptOutput],
)
async def list_project_receipts(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[VideoProjectReceiptOutput]:
    try:
        await VideoProjectService(session).get(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    records = await VideoProjectRepository(session).list_provider_events(project_id)
    return [_receipt_output(record) for record in records]


@router.post(
    "/api/v1/video-projects/{project_id}/run-next",
    response_model=VideoProjectOutput,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_next_step(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> VideoProjectOutput:
    from app.application.studio_limits import (
        BUCKET_STUDIO_HIGH_COST,
        RateLimitExceededError,
        enforce_tenant_rate_limit_committed,
    )
    from app.application.tenant_quotas import TenantQuotaService
    from app.ports.tenant_quota import QuotaExceededError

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

    try:
        async with session.begin():
            quota_svc = TenantQuotaService(session, tenant_id=account_context.tenant_id)
            await quota_svc.enforce_concurrent_projects(
                exclude_project_id=project_id, channel="legacy"
            )
            project, outbox_id = await VideoProjectRunner(session).start_next_with_outbox(
                project_id
            )
    except QuotaExceededError as exc:
        headers = (
            {"Retry-After": str(exc.retry_after_seconds)}
            if exc.retry_after_seconds is not None
            else None
        )
        raise ApiProblem(
            status=exc.http_status,
            code=exc.code,
            title="Tenant quota exceeded",
            detail=str(exc),
            headers=headers,
        ) from exc
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    except FactStateDegraded as exc:
        raise _fact_binding_problem(exc) from exc
    except (InvalidVideoProjectTransition, VideoProjectRevisionConflict) as exc:
        raise _conflict(exc) from exc
    try:
        await publish_video_project_outbox(
            session,
            dispatch_video_project_step,
            outbox_id=outbox_id,
        )
    except (OSError, SQLAlchemyError):
        # The durable outbox event has already committed. The reconciler owns recovery.
        LOGGER.warning("immediate video project outbox dispatch deferred", exc_info=True)
    return video_project_output(project)


@router.post(
    "/api/v1/video-projects/{project_id}/retry-failed",
    response_model=VideoProjectOutput,
)
async def retry_failed_step(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectOutput:
    try:
        async with session.begin():
            recovered = await VideoProjectRunner(session).retry_failed(
                project_id,
                default_voice_id=settings.tencent_mps_voice_id,
            )
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    except StepSubmitUnreconciled as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Submit unreconciled",
            detail=str(exc),
        ) from exc
    except (InvalidVideoProjectTransition, VideoProjectRevisionConflict) as exc:
        raise _conflict(exc) from exc
    return video_project_output(recovered)


@router.post(
    "/api/v1/video-projects/{project_id}/skip",
    response_model=VideoProjectOutput,
)
async def skip_current_step(
    project_id: UUID,
    payload: VideoProjectSkipInput,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> VideoProjectOutput:
    try:
        async with session.begin():
            project = await VideoProjectRunner(session).skip_current(project_id, payload.reason)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    except (InvalidVideoProjectTransition, VideoProjectRevisionConflict) as exc:
        raise _conflict(exc) from exc
    return video_project_output(project)


@router.post(
    "/api/v1/video-projects/{project_id}/duplicate",
    response_model=VideoProjectOutput,
    status_code=status.HTTP_201_CREATED,
)
async def duplicate_video_project(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    payload: VideoProjectDuplicateInput | None = None,
) -> VideoProjectOutput:
    try:
        async with session.begin():
            project = await VideoProjectService(session).duplicate(
                project_id,
                title=payload.title if payload is not None else None,
                product_id=payload.product_id if payload is not None else None,
                fact_snapshot_id=payload.fact_snapshot_id if payload is not None else None,
                selected_fact_ids=(
                    tuple(payload.selected_fact_ids)
                    if payload is not None and payload.selected_fact_ids is not None
                    else None
                ),
                excluded_fact_ids=(
                    tuple(payload.excluded_fact_ids)
                    if payload is not None and payload.excluded_fact_ids is not None
                    else None
                ),
            )
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    except ProductNotFoundError as exc:
        raise _product_not_found() from exc
    except (
        FactBindingRequired,
        FactSnapshotNotReady,
        FactSnapshotMismatch,
        FactSelectionInvalid,
        FactStateDegraded,
    ) as exc:
        raise _fact_binding_problem(exc) from exc
    except SceneBriefInvalid as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Scene input missing",
            detail=str(exc),
        ) from exc
    return video_project_output(project)


@router.patch(
    "/api/v1/video-projects/{project_id}/brief",
    response_model=VideoProjectOutput,
)
async def update_video_project_brief(
    project_id: UUID,
    payload: VideoProjectBriefUpdateInput,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    guard: Annotated[SsrfGuard, Depends(get_ssrf_guard)],
    account_context: AccountContextDependency,
) -> VideoProjectOutput:
    await _validate_brief_motion_object_key(
        payload.brief,
        session,
        account_context.tenant_id,
    )
    await _validate_brief_motion_url(
        "",
        payload.brief,
        guard,
        allow_blank_when_required=False,
    )
    try:
        async with session.begin():
            project = await VideoProjectRunner(session).update_brief(
                project_id,
                brief=payload.brief,
                title=payload.title,
            )
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    except SceneBriefInvalid as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Scene input missing",
            detail=str(exc),
        ) from exc
    except (InvalidVideoProjectTransition, VideoProjectRevisionConflict) as exc:
        raise _conflict(exc) from exc
    return video_project_output(project)


@router.post(
    "/api/v1/video-projects/{project_id}/approve",
    response_model=VideoProjectOutput,
)
async def decide_gate(
    project_id: UUID,
    payload: VideoProjectDecisionInput,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> VideoProjectOutput:
    principal = getattr(request.state, "auth_principal", None)
    actor = account_context.user_id or (
        getattr(principal, "actor_id", None) if principal is not None else None
    )
    try:
        async with session.begin():
            project = await VideoProjectRunner(session).decide_gate(
                project_id,
                decision=payload.decision,
                rationale=payload.rationale,
                actor_id=actor,
            )
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    except (InvalidVideoProjectTransition, VideoProjectRevisionConflict) as exc:
        raise _conflict(exc) from exc
    return video_project_output(project)


@router.get("/api/v1/video-projects/{project_id}/artifact")
async def download_project_artifact(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
    disposition: Annotated[Literal["inline", "attachment"], Query()] = "attachment",
) -> FileResponse:
    try:
        project = await VideoProjectService(session).get(project_id)
    except VideoProjectNotFound as exc:
        raise _not_found(exc) from exc
    from app.application.points_ledger import (
        ArtifactWaivedNotDeliverableError,
        PointsLedgerService,
    )

    try:
        await PointsLedgerService(session).assert_project_artifact_deliverable(project_id)
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    storage_path = _artifact_storage_path(project)
    if storage_path is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_ARTIFACT_NOT_FOUND",
            title="Video project artifact not found",
            detail="This project has no completed media artifact.",
        )
    safe_rel = validate_project_storage_path(
        storage_path,
        tenant_id=account_context.tenant_id,
        project_id=project.id,
    )
    if safe_rel is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_ARTIFACT_NOT_FOUND",
            title="Video project artifact not found",
            detail="The stored project artifact is unavailable.",
        )
    output_root = Path(settings.video_project_output_dir).resolve()
    expected_subdir = (
        f"tenants/{account_context.tenant_id}/{project.id}"
        if safe_rel.startswith("tenants/")
        else f"{project.id}"
    )
    path = await _object_store(output_root).materialize(safe_rel)
    resolved = (
        resolve_within_subdir(output_root, expected_subdir, path)
        if path is not None
        else None
    )
    if resolved is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_ARTIFACT_NOT_FOUND",
            title="Video project artifact not found",
            detail="The stored project artifact is unavailable.",
        )
    try:
        await PointsLedgerService(session).assert_project_artifact_deliverable(
            project_id, file_path=resolved
        )
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    return FileResponse(
        resolved,
        media_type="video/mp4",
        filename=f"{project.id}{resolved.suffix or '.mp4'}",
        content_disposition_type=disposition,
    )


def _review_service(session: AsyncSession) -> VideoProjectReviewService:
    output_root = Path(settings.video_project_output_dir).resolve()
    return VideoProjectReviewService(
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
        object_store=_object_store(output_root),
    )


def _receipt_output(
    record: VideoProjectEventRecord,
) -> VideoProjectReceiptOutput:
    payload = dict(record.payload)
    payload.pop("task_id", None)
    payload.pop("external_task_id", None)
    payload.pop("input_digest", None)
    return VideoProjectReceiptOutput(
        sequence=record.sequence,
        event_type=record.event_type,
        payload=payload,
        created_at=record.created_at,
    )


def _artifact_storage_path(project: VideoProject) -> str | None:
    for step in project.steps:
        if step.key.value != "assemble_final":
            continue
        output = step.output
        if isinstance(output, dict):
            data = output.get("data")
            if isinstance(data, dict) and isinstance(data.get("storage_path"), str):
                return data["storage_path"]
    for step in reversed(project.steps):
        output = step.output
        if isinstance(output, dict):
            data = output.get("data")
            if isinstance(data, dict) and isinstance(data.get("storage_path"), str):
                return data["storage_path"]
    return None
