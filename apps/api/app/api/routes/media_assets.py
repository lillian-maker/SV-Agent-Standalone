"""Media Asset Library API routes (M3-2 / TODO-P1-20 / PROD-019).

Permission split (Q3 approved amendment):
- Reading/downloading/previewing: `desktop.commerce.read` (ticket-eligible on `/file`).
- Updating title/tags, archiving/unarchiving, and downgrading rights_status to
  unverified/restricted/expired/revoked: `desktop.store`.
- Promoting rights_status to `authorized` (or updating rights_expires_at while
  target/current rights_status is `authorized`): requires `desktop.governance.write`
  (fail-closed 403 `desktop-token-scope-denied`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.media_asset_models import (
    AssetRenditionRecord,
    MediaAssetEventRecord,
    MediaAssetRecord,
)
from app.adapters.db.media_asset_repository import MediaAssetRepository
from app.adapters.db.session import get_db_session
from app.adapters.storage.object_store import DualWriteObjectStore, build_object_store
from app.api.account_context import AccountContextDependency
from app.api.auth import RouteAuthPolicy, check_scope_and_role
from app.api.problems import ApiProblem
from app.api.schemas.media_assets import (
    AssetRenditionOutput,
    MediaAssetDetailOutput,
    MediaAssetEventOutput,
    MediaAssetItemOutput,
    MediaAssetListOutput,
    MediaAssetProductOptionOutput,
    MediaAssetUpdateInput,
)
from app.application.media_assets import MediaAssetService
from app.domain.identity.errors import IdentityAuthError
from app.domain.video.media_assets import (
    AssetRenditionRole,
    MediaAssetArchivedError,
    MediaAssetError,
    MediaAssetInvalidCursorError,
    MediaAssetKind,
    MediaAssetNotFoundError,
    MediaAssetReuseIncompatibleError,
    MediaAssetReviewNotPassedError,
    MediaAssetReviewVerdict,
    MediaAssetRightsBlockedError,
    MediaAssetRightsStatus,
    MediaAssetStorageStatus,
    MediaAssetUnavailableError,
    MediaAssetValidationError,
    check_asset_downloadable,
    check_asset_reusable,
    default_reuse_role_for_kind,
    effective_rights_status,
)
from app.domain.video.scenes import SceneKey
from app.settings import settings

router = APIRouter(tags=["media-assets"])

_GOVERNANCE_WRITE_POLICY = RouteAuthPolicy(
    "desktop.governance.write",
    "required_fail_closed",
    allowed_channels=frozenset({"desktop_bearer"}),
    require_governance_role=True,
)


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


def _asset_problem(exc: MediaAssetError) -> ApiProblem:
    if isinstance(exc, MediaAssetNotFoundError):
        return ApiProblem(
            status=404,
            code=exc.code,
            title="Media asset not found",
            detail="The requested media asset does not exist.",
        )
    if isinstance(exc, (MediaAssetReviewNotPassedError, MediaAssetRightsBlockedError)):
        return ApiProblem(
            status=403,
            code=exc.code,
            title="Media asset access denied",
            detail=str(exc),
        )
    if isinstance(exc, (MediaAssetArchivedError, MediaAssetUnavailableError)):
        return ApiProblem(
            status=409,
            code=exc.code,
            title="Media asset unavailable",
            detail=str(exc),
        )
    if isinstance(
        exc,
        (
            MediaAssetInvalidCursorError,
            MediaAssetReuseIncompatibleError,
            MediaAssetValidationError,
        ),
    ):
        return ApiProblem(
            status=422,
            code=exc.code,
            title="Invalid media asset request",
            detail=str(exc),
        )
    return ApiProblem(
        status=422,
        code=exc.code,
        title="Invalid media asset request",
        detail=str(exc),
    )


def _item_output(
    record: MediaAssetRecord,
    *,
    now: datetime | None = None,
    waiver_blocked: bool = False,
) -> MediaAssetItemOutput:
    current = now or datetime.now(UTC)
    eff_rights = effective_rights_status(
        record.rights_status,
        record.rights_expires_at,
        now=current,
    )
    downloadable, download_block = check_asset_downloadable(
        storage_status=record.storage_status,
        review_verdict=record.review_verdict,
        rights_status=record.rights_status,
        rights_expires_at=record.rights_expires_at,
        now=current,
    )
    default_role = default_reuse_role_for_kind(record.asset_kind)
    reusable, reuse_block = check_asset_reusable(
        asset_kind=record.asset_kind,
        storage_status=record.storage_status,
        review_verdict=record.review_verdict,
        rights_status=record.rights_status,
        rights_expires_at=record.rights_expires_at,
        archived_at=record.archived_at,
        role=default_role,
        now=current,
    )
    if waiver_blocked:
        downloadable = False
        download_block = download_block or "ARTIFACT_WAIVED_NOT_DELIVERABLE"
        reusable = False
        reuse_block = reuse_block or "ARTIFACT_WAIVED_NOT_DELIVERABLE"
    return MediaAssetItemOutput(
        id=record.id,
        asset_kind=MediaAssetKind(record.asset_kind),
        source_project_id=record.source_project_id,
        product_id=record.product_id,
        fact_snapshot_id=record.fact_snapshot_id,
        scene_key=SceneKey(record.scene_key),
        step_key=record.step_key,
        step_revision=record.step_revision,
        artifact_index=record.artifact_index,
        provider=record.provider,
        model=record.model,
        sha256=record.sha256,
        size_bytes=record.size_bytes,
        mime_type=record.mime_type,
        duration_seconds=record.duration_seconds,
        width=record.width,
        height=record.height,
        has_audio=record.has_audio,
        storage_status=MediaAssetStorageStatus(record.storage_status),
        content_duplicate_of_id=record.content_duplicate_of_id,
        source_asset_id=record.source_asset_id,
        title=record.title,
        tags=list(record.tags or []),
        review_verdict=MediaAssetReviewVerdict(record.review_verdict),
        technical_verdict=record.technical_verdict,
        human_review_decision=record.human_review_decision,
        reviewed_by=record.reviewed_by,
        reviewed_at=record.reviewed_at,
        rights_status=MediaAssetRightsStatus(record.rights_status),
        effective_rights_status=eff_rights,
        rights_expires_at=record.rights_expires_at,
        rights_note=record.rights_note,
        archived_at=record.archived_at,
        archived_by=record.archived_by,
        downloadable=downloadable,
        download_block_reason=download_block,
        reusable=reusable,
        reuse_block_reason=reuse_block,
        default_reuse_role=default_role,
        created_by_user_id=record.created_by_user_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _detail_output(
    record: MediaAssetRecord,
    renditions: list[AssetRenditionRecord],
    events: list[MediaAssetEventRecord],
    *,
    waiver_blocked: bool = False,
) -> MediaAssetDetailOutput:
    base = _item_output(record, waiver_blocked=waiver_blocked)
    return MediaAssetDetailOutput(
        **base.model_dump(),
        renditions=[
            AssetRenditionOutput(
                id=r.id,
                rendition_role=AssetRenditionRole(r.rendition_role),
                sha256=r.sha256,
                size_bytes=r.size_bytes,
                mime_type=r.mime_type,
                storage_status=MediaAssetStorageStatus(r.storage_status),
                duration_seconds=r.duration_seconds,
                width=r.width,
                height=r.height,
                video_codec=r.video_codec,
                has_audio=r.has_audio,
                is_primary=r.is_primary,
                created_at=r.created_at,
            )
            for r in renditions
        ],
        events=[
            MediaAssetEventOutput(
                sequence=e.sequence,
                event_type=e.event_type,  # type: ignore[arg-type]
                actor_id=e.actor_id,
                payload=dict(e.payload or {}),
                created_at=e.created_at,
            )
            for e in events
        ],
    )


def _parse_tags_query(raw_tags: list[str] | None) -> tuple[str, ...]:
    if not raw_tags:
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for entry in raw_tags:
        for part in entry.split(","):
            cleaned = part.strip().lower()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
    return tuple(out)


def _actor_id(request: Request, account_context: AccountContextDependency) -> str | None:
    principal = getattr(request.state, "auth_principal", None)
    return account_context.user_id or (
        getattr(principal, "actor_id", None) if principal is not None else None
    )


@router.get(
    "/api/v1/media-assets/products",
    response_model=list[MediaAssetProductOptionOutput],
)
async def list_media_asset_products(
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> list[MediaAssetProductOptionOutput]:
    rows = await MediaAssetRepository(session).list_filter_products()
    return [MediaAssetProductOptionOutput(product_id=pid, title=title) for pid, title in rows]


@router.get(
    "/api/v1/media-assets",
    response_model=MediaAssetListOutput,
)
async def list_media_assets(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    product_id: Annotated[UUID | None, Query()] = None,
    scene_key: Annotated[SceneKey | None, Query()] = None,
    review_verdict: Annotated[MediaAssetReviewVerdict | None, Query()] = None,
    rights_status: Annotated[MediaAssetRightsStatus | None, Query()] = None,
    asset_kind: Annotated[MediaAssetKind | None, Query()] = None,
    tags: Annotated[list[str] | None, Query()] = None,
    created_from: Annotated[datetime | None, Query()] = None,
    created_to: Annotated[datetime | None, Query()] = None,
    include_archived: Annotated[bool, Query()] = False,
    deduplicate: Annotated[bool, Query()] = False,
    q: Annotated[str | None, Query(max_length=120)] = None,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
) -> MediaAssetListOutput:
    try:
        items, next_cursor, has_more = await MediaAssetRepository(session).search(
            product_id=product_id,
            scene_key=scene_key.value if scene_key is not None else None,
            review_verdict=review_verdict,
            rights_status=rights_status,
            asset_kind=asset_kind,
            tags=_parse_tags_query(tags),
            created_from=created_from,
            created_to=created_to,
            include_archived=include_archived,
            deduplicate=deduplicate,
            query_text=q,
            cursor=cursor,
            limit=limit,
        )
    except MediaAssetError as exc:
        raise _asset_problem(exc) from exc
    from app.application.points_ledger import PointsLedgerService

    now = datetime.now(UTC)
    waiver_blocked_ids = await PointsLedgerService(session).batch_media_asset_waiver_blocked(
        items
    )
    return MediaAssetListOutput(
        items=[
            _item_output(item, now=now, waiver_blocked=item.id in waiver_blocked_ids)
            for item in items
        ],
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.get(
    "/api/v1/media-assets/{asset_id}",
    response_model=MediaAssetDetailOutput,
)
async def get_media_asset(
    asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> MediaAssetDetailOutput:
    from app.application.points_ledger import PointsLedgerService

    try:
        asset, renditions, events = await MediaAssetService(session).get_detail(asset_id)
    except MediaAssetError as exc:
        raise _asset_problem(exc) from exc
    waiver_blocked = bool(
        await PointsLedgerService(session).batch_media_asset_waiver_blocked((asset,))
    )
    return _detail_output(asset, renditions, events, waiver_blocked=waiver_blocked)


@router.get("/api/v1/media-assets/{asset_id}/file")
async def download_media_asset_file(
    asset_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    disposition: Annotated[Literal["inline", "attachment"], Query()] = "inline",
    rendition: Annotated[AssetRenditionRole, Query()] = AssetRenditionRole.ORIGINAL,
) -> FileResponse:
    output_root = Path(settings.video_project_output_dir).resolve()
    store = _object_store(output_root)
    try:
        resolved = await MediaAssetService(
            session,
            output_root=output_root,
            object_store=store,
        ).resolve_download(asset_id, rendition_role=rendition)
    except MediaAssetError as exc:
        raise _asset_problem(exc) from exc
    from app.application.points_ledger import (
        ArtifactWaivedNotDeliverableError,
        PointsLedgerService,
    )

    try:
        ledger_svc = PointsLedgerService(session)
        if resolved.asset.source_project_id is not None and resolved.asset.asset_kind in {
            "final_video",
            "video_clip",
            "voiceover_audio",
        }:
            await ledger_svc.assert_media_asset_deliverable(
                resolved.asset.source_project_id,
                asset_sha256=resolved.asset.sha256,
                asset_id=resolved.asset.id,
                extra_sha256s=(resolved.rendition.sha256,),
                file_path=resolved.file_path,
            )
        elif resolved.asset.sha256 or resolved.rendition.sha256:
            await ledger_svc.assert_sha256_not_tenant_waiver_blocked(
                resolved.asset.sha256,
                resolved.rendition.sha256,
            )
        else:
            await ledger_svc.assert_file_not_tenant_waiver_blocked(resolved.file_path)
    except ArtifactWaivedNotDeliverableError as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Artifact not deliverable",
            detail=str(exc),
        ) from exc
    return FileResponse(
        resolved.file_path,
        media_type=resolved.mime_type,
        filename=resolved.filename,
        content_disposition_type=disposition,
    )


def _enforce_governance_write(request: Request) -> None:
    principal = getattr(request.state, "auth_principal", None)
    if principal is None:
        raise ApiProblem(
            status=401,
            code="desktop-bearer-required",
            title="Authentication required",
            detail="Authentication is required to authorize media asset rights.",
        )
    try:
        check_scope_and_role(principal, _GOVERNANCE_WRITE_POLICY, cfg=settings)
    except IdentityAuthError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            reason=exc.reason,
            headers=exc.headers,
        ) from exc


@router.patch(
    "/api/v1/media-assets/{asset_id}",
    response_model=MediaAssetDetailOutput,
)
async def update_media_asset(
    asset_id: UUID,
    payload: MediaAssetUpdateInput,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> MediaAssetDetailOutput:
    fields_set = payload.model_fields_set
    # Q3 approved amendment: promoting rights_status to 'authorized' (or modifying
    # expiry while authorizing/already authorized) requires desktop.governance.write.
    # Unconditional check runs before touching DB or leaking cross-tenant existence.
    if payload.rights_status is MediaAssetRightsStatus.AUTHORIZED:
        _enforce_governance_write(request)

    actor = _actor_id(request, account_context)
    try:
        async with session.begin():
            if (
                "rights_expires_at" in fields_set
                and payload.rights_status is not MediaAssetRightsStatus.AUTHORIZED
            ):
                existing = await MediaAssetRepository(session).get(asset_id)
                if existing is not None:
                    target_status = (
                        payload.rights_status.value
                        if payload.rights_status is not None
                        else existing.rights_status
                    )
                    if target_status == MediaAssetRightsStatus.AUTHORIZED.value:
                        _enforce_governance_write(request)
            service = MediaAssetService(session)
            await service.update_metadata(
                asset_id,
                actor_id=actor,
                title=payload.title if "title" in fields_set else None,
                tags=payload.tags if "tags" in fields_set else None,
                rights_status=payload.rights_status if "rights_status" in fields_set else None,
                rights_expires_at=payload.rights_expires_at,
                rights_expires_at_provided="rights_expires_at" in fields_set,
                rights_note=payload.rights_note,
                rights_note_provided="rights_note" in fields_set,
            )
            asset, renditions, events = await service.get_detail(asset_id)
    except MediaAssetError as exc:
        raise _asset_problem(exc) from exc
    return _detail_output(asset, renditions, events)


@router.post(
    "/api/v1/media-assets/{asset_id}/archive",
    response_model=MediaAssetDetailOutput,
)
async def archive_media_asset(
    asset_id: UUID,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> MediaAssetDetailOutput:
    actor = _actor_id(request, account_context)
    try:
        async with session.begin():
            service = MediaAssetService(session)
            await service.archive(asset_id, actor_id=actor)
            asset, renditions, events = await service.get_detail(asset_id)
    except MediaAssetError as exc:
        raise _asset_problem(exc) from exc
    return _detail_output(asset, renditions, events)


@router.post(
    "/api/v1/media-assets/{asset_id}/unarchive",
    response_model=MediaAssetDetailOutput,
)
async def unarchive_media_asset(
    asset_id: UUID,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> MediaAssetDetailOutput:
    actor = _actor_id(request, account_context)
    try:
        async with session.begin():
            service = MediaAssetService(session)
            await service.unarchive(asset_id, actor_id=actor)
            asset, renditions, events = await service.get_detail(asset_id)
    except MediaAssetError as exc:
        raise _asset_problem(exc) from exc
    return _detail_output(asset, renditions, events)
