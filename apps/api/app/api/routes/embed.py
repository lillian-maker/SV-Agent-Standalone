from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.repositories import ScriptRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.video_project_repository import VideoProjectRepository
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
from app.domain.video.context_pointers import ContextPointerValidationError
from app.settings import settings

router = APIRouter(prefix="/api/v1/embed", tags=["embed"])


def get_embed_claim_store() -> EmbedClaimStore:
    return RedisEmbedClaimStore(settings.redis_url)


EmbedClaimStoreDependency = Annotated[EmbedClaimStore, Depends(get_embed_claim_store)]


async def _verify_claim_resource_ownership(
    session: AsyncSession,
    payload: EmbedClaimCreateInput,
) -> None:
    """Ensure referenced project/script/version IDs exist in the active tenant (CF-05)."""
    if payload.project_id is not None:
        project = await VideoProjectRepository(session).get(payload.project_id)
        if project is None:
            raise ApiProblem(
                status=404,
                code="VIDEO_PROJECT_NOT_FOUND",
                title="Video project not found",
                detail="The requested video project does not exist.",
            )
    if (
        payload.script_id is not None
        or payload.control_version_id is not None
        or payload.variant_version_id is not None
    ):
        scripts = ScriptRepository(session)
        if payload.script_id is not None:
            generation = await scripts.get_generation(payload.script_id)
            if generation is None:
                raise ApiProblem(
                    status=404,
                    code="SCRIPT_NOT_FOUND",
                    title="Script not found",
                    detail="The requested script generation does not exist.",
                )
        for version_id in (payload.control_version_id, payload.variant_version_id):
            if version_id is None:
                continue
            version = await scripts.get_version(version_id)
            if version is None or (
                payload.script_id is not None and version.generation_id != payload.script_id
            ):
                raise ApiProblem(
                    status=404,
                    code="SCRIPT_VERSION_NOT_FOUND",
                    title="Script version not found",
                    detail="The requested script version does not exist.",
                )


@router.post(
    "/claims",
    response_model=EmbedClaimCreatedOutput,
    status_code=status.HTTP_201_CREATED,
)
async def create_embed_claim(
    payload: EmbedClaimCreateInput,
    account: AccountContextDependency,
    store: EmbedClaimStoreDependency,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> EmbedClaimCreatedOutput:
    try:
        EmbedClaimService.validate_mint_request(
            subworkbench=payload.subworkbench,
            project_id=payload.project_id,
            script_id=payload.script_id,
            control_version_id=payload.control_version_id,
            variant_version_id=payload.variant_version_id,
            ttl_seconds=payload.ttl_seconds,
        )
        await _verify_claim_resource_ownership(session, payload)
        claim = await EmbedClaimService(store).mint(
            subworkbench=payload.subworkbench,
            tenant_id=account.tenant_id,
            user_id=account.user_id or f"tenant:{account.tenant_id}",
            project_id=payload.project_id,
            script_id=payload.script_id,
            control_version_id=payload.control_version_id,
            variant_version_id=payload.variant_version_id,
            ttl_seconds=payload.ttl_seconds,
            context_pointers=payload.context_pointers,
        )
    except ContextPointerValidationError as exc:
        raise ApiProblem(
            status=422,
            code=exc.code,
            title="Context pointer invalid",
            detail=exc.detail,
        ) from exc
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
        context_pointers=claim.context_pointers,
    )
