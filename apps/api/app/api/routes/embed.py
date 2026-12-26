from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, status

from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.api.schemas.embed import (
    EmbedClaimCreatedOutput,
    EmbedClaimCreateInput,
    EmbedClaimResolvedOutput,
    EmbedClaimResolveInput,
)
from app.application.embed_claims import (
    EmbedClaimError,
    EmbedClaimService,
    EmbedClaimStore,
    RedisEmbedClaimStore,
)
from app.settings import settings

router = APIRouter(prefix="/api/v1/embed", tags=["embed"])


def get_embed_claim_store() -> EmbedClaimStore:
    return RedisEmbedClaimStore(settings.redis_url)


EmbedClaimStoreDependency = Annotated[EmbedClaimStore, Depends(get_embed_claim_store)]


@router.post(
    "/claims",
    response_model=EmbedClaimCreatedOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_embed_claim(
    payload: EmbedClaimCreateInput,
    account: AccountContextDependency,
    store: EmbedClaimStoreDependency,
) -> EmbedClaimCreatedOutput:
    try:
        claim = await EmbedClaimService(store).mint(
            subworkbench=payload.subworkbench,
            tenant_id=account.tenant_id,
            user_id=account.user_id or f"tenant:{account.tenant_id}",
            project_id=payload.project_id,
            script_id=payload.script_id,
            control_version_id=payload.control_version_id,
            variant_version_id=payload.variant_version_id,
            ttl_seconds=payload.ttl_seconds,
        )
    except EmbedClaimError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
        ) from exc

    return EmbedClaimCreatedOutput(
        matter_ref=claim.matter_ref,
        subworkbench=claim.subworkbench,
        embed_path=f"/embed/{claim.subworkbench}?matter_ref={claim.matter_ref}",
        expires_at=claim.expires_at,
    )


@router.post(
    "/claims/{matter_ref}/resolve",
    response_model=EmbedClaimResolvedOutput,
    status_code=status.HTTP_200_OK,
)
async def resolve_embed_claim(
    matter_ref: Annotated[str, Path(min_length=8, max_length=128)],
    account: AccountContextDependency,
    store: EmbedClaimStoreDependency,
    payload: EmbedClaimResolveInput | None = None,
) -> EmbedClaimResolvedOutput:
    try:
        claim = await EmbedClaimService(store).resolve_once(
            matter_ref=matter_ref,
            tenant_id=account.tenant_id,
            user_id=account.user_id or f"tenant:{account.tenant_id}",
            expected_subworkbench=payload.subworkbench if payload else None,
        )
    except EmbedClaimError as exc:
        raise ApiProblem(
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
        ) from exc

    return EmbedClaimResolvedOutput(
        matter_ref=claim.matter_ref,
        subworkbench=claim.subworkbench,
        project_id=claim.project_id,
        script_id=claim.script_id,
        control_version_id=claim.control_version_id,
        variant_version_id=claim.variant_version_id,
    )
