"""User-initiated local diagnostic bundle export route (D-83 / TECH-023)."""

from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

from app.adapters.db.session import get_db_session
from app.api.account_context import AccountContextDependency
from app.api.health import _ReadinessCacheState
from app.application.diagnostics import DiagnosticBundleService
from app.settings import settings

router = APIRouter(tags=["diagnostics"])


def _safe_unlink(path: Path) -> None:
    with suppress(FileNotFoundError, OSError):
        os.unlink(path)


@router.post("/api/v1/diagnostics/bundle")
async def export_diagnostic_bundle(
    request: Request,
    account_context: AccountContextDependency,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> FileResponse:
    cache: _ReadinessCacheState | None = getattr(request.app.state, "readiness_cache", None)
    zip_path = await DiagnosticBundleService(
        session,
        settings,
        readiness_cache=cache,
    ).export_zip(tenant_id=account_context.tenant_id)
    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename="diagnostic-bundle.zip",
        background=BackgroundTask(_safe_unlink, zip_path),
    )
