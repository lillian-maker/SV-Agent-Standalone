from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.api.problems import ApiProblem
from app.api.schemas.video_project_reconciliation import (
    ReconciliationInput,
    ReconciliationRecordOutput,
    ReconciliationStateOutput,
    pending_reconciliation_output,
    reconciliation_record_output,
)
from app.application.video_project_reconciliation import (
    ReconciliationAlreadyResolved,
    ReconciliationCommand,
    ReconciliationIdempotencyConflict,
    ReconciliationInvalid,
    ReconciliationNotFound,
    VideoProjectReconciliationService,
)
from app.application.video_projects import VideoProjectNotFound

router = APIRouter(tags=["video-projects"])


@router.get(
    "/api/v1/video-projects/{project_id}/reconciliations",
    response_model=ReconciliationStateOutput,
)
async def list_project_reconciliations(
    project_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ReconciliationStateOutput:
    try:
        state = await VideoProjectReconciliationService(session).list_state(project_id)
    except VideoProjectNotFound as exc:
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_NOT_FOUND",
            title="Video project not found",
            detail="The requested video project does not exist.",
        ) from exc
    return ReconciliationStateOutput(
        project_id=state.project_id,
        pending=[pending_reconciliation_output(item) for item in state.pending],
        records=[reconciliation_record_output(record) for record in state.records],
    )


@router.post(
    "/api/v1/video-projects/{project_id}/reconciliations",
    response_model=ReconciliationRecordOutput,
)
async def reconcile_project_step(
    project_id: UUID,
    payload: ReconciliationInput,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    idempotency_key_header: Annotated[
        str | None, Header(alias="Idempotency-Key")
    ] = None,
) -> ReconciliationRecordOutput:
    effective_key = idempotency_key_header or payload.idempotency_key
    account_ctx = getattr(request.state, "account_context", None)
    authoritative_operator = (
        account_ctx.user_id
        if account_ctx is not None
        and account_ctx.auth_source == "oidc_bearer"
        and account_ctx.user_id
        else payload.operator
    )
    try:
        async with session.begin():
            record, _replayed = await VideoProjectReconciliationService(session).reconcile(
                project_id,
                ReconciliationCommand(
                    attempt_id=payload.attempt_id,
                    legacy_attempt_sequence=payload.legacy_attempt_sequence,
                    resolution=payload.resolution,
                    external_task_id=payload.external_task_id,
                    operator=authoritative_operator,
                    evidence=payload.evidence,
                    provider=payload.provider,
                    model=payload.model,
                    idempotency_key=effective_key,
                ),
            )
    except VideoProjectNotFound as exc:
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_NOT_FOUND",
            title="Video project not found",
            detail="The requested video project does not exist.",
        ) from exc
    except ReconciliationNotFound as exc:
        raise ApiProblem(
            status=404,
            code=exc.code,
            title="Reconciliation target not found",
            detail=str(exc),
        ) from exc
    except ReconciliationInvalid as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Reconciliation request invalid",
            detail=str(exc),
        ) from exc
    except (ReconciliationAlreadyResolved, ReconciliationIdempotencyConflict) as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Reconciliation conflict",
            detail=str(exc),
        ) from exc
    return reconciliation_record_output(record)
