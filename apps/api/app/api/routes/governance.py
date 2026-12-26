from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.api.schemas.governance import (
    GovernanceSignoffInput,
    GovernanceSignoffOutput,
    governance_signoff_output,
)
from app.application.governance_signoffs import (
    CreateGovernanceSignoffCommand,
    GovernanceSignoffService,
)
from app.domain.sv_agent.errors import (
    IdempotencyConflict,
    SeparationOfDutiesViolation,
    SignoffActorInvalid,
    SignoffNotFound,
)

router = APIRouter(prefix="/api/v1/governance", tags=["governance"])
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]


def _resolve_decided_by(request: Request, account_context: AccountContextDependency) -> str:
    if account_context.user_id:
        return account_context.user_id
    principal = getattr(request.state, "auth_principal", None)
    actor_id = getattr(principal, "actor_id", None) if principal is not None else None
    if isinstance(actor_id, str) and len(actor_id.strip()) >= 2:
        return actor_id.strip()
    raise ApiProblem(
        status=401,
        code="ACTOR_UNAUTHORIZED",
        title="Authenticated actor required",
        detail="A verified user identity is required to record a governance signoff.",
    )


@router.post(
    "/signoffs",
    response_model=GovernanceSignoffOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_governance_signoff(
    payload: GovernanceSignoffInput,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> GovernanceSignoffOutput:
    decided_by = _resolve_decided_by(request, account_context)
    try:
        async with session.begin():
            record = await GovernanceSignoffService(
                session, tenant_id=account_context.tenant_id
            ).create(
                CreateGovernanceSignoffCommand(
                    review_number=payload.review_number,
                    candidate_slug=payload.candidate_slug,
                    asset_kind=payload.asset_kind,
                    engine_interface_version=payload.engine_interface_version,
                    submitted_by=payload.submitted_by,
                    verified_by=payload.verified_by,
                    decided_by=decided_by,
                    gates=payload.gates,
                    verdict=payload.verdict,
                    target_kind=payload.target_kind,
                    target_id=payload.target_id,
                    notes=payload.notes,
                )
            )
    except SeparationOfDutiesViolation as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Separation of duties violation",
            detail=str(exc),
        ) from exc
    except SignoffActorInvalid as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Invalid review participant",
            detail=str(exc),
        ) from exc
    except IdempotencyConflict as exc:
        raise ApiProblem(
            status=409,
            code=exc.code,
            title="Duplicate review number",
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise ApiProblem(
            status=422,
            code="INVALID_REQUEST",
            title="Invalid signoff payload",
            detail=str(exc),
        ) from exc
    except IntegrityError as exc:
        raise ApiProblem(
            status=409,
            code="IDEMPOTENCY_CONFLICT",
            title="Duplicate review number",
            detail="A signoff record with this review_number already exists.",
        ) from exc
    return governance_signoff_output(record)


@router.get("/signoffs", response_model=list[GovernanceSignoffOutput])
async def list_governance_signoffs(
    session: SessionDependency,
    account_context: AccountContextDependency,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[GovernanceSignoffOutput]:
    items = await GovernanceSignoffService(
        session, tenant_id=account_context.tenant_id
    ).list_recent(limit=limit)
    return [governance_signoff_output(item) for item in items]


@router.get("/signoffs/{signoff_id}", response_model=GovernanceSignoffOutput)
async def get_governance_signoff(
    signoff_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> GovernanceSignoffOutput:
    try:
        item = await GovernanceSignoffService(
            session, tenant_id=account_context.tenant_id
        ).get(signoff_id)
    except SignoffNotFound as exc:
        raise ApiProblem(
            status=404,
            code=exc.code,
            title="Signoff record not found",
            detail="The requested signoff record does not exist.",
        ) from exc
    return governance_signoff_output(item)
