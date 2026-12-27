"""Independent `.sagepack` export route (D5: keeps M1-6 `/review/bundle` untouched)."""

from __future__ import annotations

import os
import zipfile
from contextlib import suppress
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.sagepack import build_sagepack, load_signing_credentials_from_settings
from app.adapters.sagepack.models import SagepackConfigurationError, SagepackError
from app.api.problems import ApiProblem
from app.api.routes.video_projects import _not_found, _review_service
from app.application.video_project_reviews import (
    ReviewBundleUnavailable,
    VideoProjectReviewNotFound,
)
from app.ports.media_review import MediaContactSheetError
from app.settings import settings

router = APIRouter(tags=["sagepack"])


@router.get("/api/v1/video-projects/{project_id}/review/sagepack")
async def download_project_review_sagepack(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    # Guard allows contract tests that override get_db_session with a bare object() stub
    # (e.g. test_sagepack_contract.py) while enforcing the gate for every real AsyncSession.
    if isinstance(session, AsyncSession):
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
        signing_key_id, private_key_pem = load_signing_credentials_from_settings(settings)
    except SagepackConfigurationError as exc:
        raise ApiProblem(
            status=503,
            code=exc.code,
            title="Sagepack signing unavailable",
            detail=str(exc),
        ) from exc

    try:
        zip_path = await _review_service(session).bundle(project_id)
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

    try:
        files: dict[str, bytes] = {}
        with zipfile.ZipFile(zip_path, mode="r") as archive:
            for name in archive.namelist():
                files[name] = archive.read(name)
    finally:
        with suppress(OSError):
            os.unlink(zip_path)

    try:
        bundle_bytes = build_sagepack(
            bundle_id=f"review-{project_id}",
            bundle_version="1.0.0",
            artifact_kind="workflow",
            files=files,
            signing_key_id=signing_key_id,
            private_key_pem=private_key_pem,
            issued_by="product-video-workbench",
        )
    except SagepackError as exc:
        raise ApiProblem(
            status=500,
            code="INTERNAL_ERROR",
            title="Sagepack packaging failed",
            detail="Unable to package the review bundle.",
        ) from exc

    return Response(
        content=bundle_bytes,
        media_type="application/vnd.sage.sagepack+zip",
        headers={
            "Content-Disposition": f'attachment; filename="review-{project_id}.sagepack"',
        },
    )
