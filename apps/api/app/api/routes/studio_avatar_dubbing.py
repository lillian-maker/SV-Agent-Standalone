"""Studio B9 avatar/voice catalog (read-only), fact translations, and multilingual derivation routes.

Compliance rules (Q-L1, Q-T1, Correction #5):
- NO tenant talent upload/write routes and NO tenant audit-read routes exist.
- All 5 routes are _WEB_ONLY with required_fail_closed tenant context.
- Paid mutation routes enforce BUCKET_STUDIO_HIGH_COST and Idempotency-Key.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.repositories import ProductRepository
from app.adapters.db.session import get_db_session
from app.adapters.providers.b9_factory import build_translation_provider
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.application.multilingual_dubbing import (
    FactTranslationIdempotentReplay,
    MultilingualDubbingError,
    MultilingualDubbingService,
)
from app.application.points_ledger import LedgerIdempotencyConflictError
from app.application.studio_idempotency import (
    StudioIdempotencyConflictError,
    lookup_idempotency_record,
    store_idempotency_record,
)
from app.application.studio_limits import (
    BUCKET_STUDIO_HIGH_COST,
    RateLimitExceededError,
    enforce_tenant_rate_limit_committed,
)
from app.application.talent_rights import TalentRightsService
from app.domain.billing.price_card import CostCapExceeded
from app.domain.billing.sell_price_card import get_default_sell_price_card_registry
from app.domain.video.avatar_rights import AiDisclosureError, TalentLicenseError
from app.domain.video.locales import (
    LocaleNotSupportedError,
    TargetRegionInvalidError,
    TargetRegionRequiredError,
    validate_target_region,
)
from app.ports.points_ledger import InsufficientCreditsError
from app.ports.tenant_quota import QuotaExceededError
from app.ports.translation_provider import TranslationProviderError
from app.settings import settings

router = APIRouter(tags=["studio_avatar_dubbing"])
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]


class TalentAssetItemOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    owner_scope: Literal["platform"]
    asset_code: str
    subject_type: Literal["avatar_likeness", "voice"]
    display_label: str
    supported_locales: list[str]
    allowed_shot_kinds: list[str]
    allowed_regions: list[str]
    rights_status: str
    review_status: Literal["pending", "approved", "rejected"]
    rights_expires_at: str | None = None
    ai_disclosure_required: bool
    consent_policy_version: str


class TalentAssetListOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[TalentAssetItemOutput]
    supported_locales: list[str]
    tenant_upload_enabled: bool


class GenerateFactTranslationsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_locale: str = Field(min_length=2, max_length=16)
    target_region: str | None = Field(default=None, max_length=16)
    project_id: UUID | None = None
    fact_ids: list[UUID] | None = None


class ConfirmFactTranslationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["confirm", "reject", "lock"]
    translated_claim: str | None = Field(default=None, max_length=2000)
    target_region: str | None = Field(default=None, max_length=16)


class FactTranslationItemOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    fact_id: str
    snapshot_id: str
    locale: str
    version: int = Field(ge=1)
    source_claim_sha256: str
    translated_claim: str
    status: Literal["proposed", "confirmed", "rejected", "locked"]
    origin: Literal["machine_draft", "human_entered", "human_edited"]
    confirmed_by: str | None = None
    confirmed_at: str | None = None
    created_at: str


class FactTranslationListOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FactTranslationItemOutput]
    price_card_version: str
    provisional: bool
    credits_charged: int | None = None


class DeriveLocalesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_locale: str = Field(min_length=2, max_length=16)
    target_region: str = Field(min_length=2, max_length=16)
    derivation_mode: Literal["dub_only", "dub_and_lipsync"] = "dub_only"
    voice_asset_id: UUID
    voice_owner_scope: Literal["platform", "tenant"] = "platform"
    avatar_asset_id: UUID | None = None
    avatar_owner_scope: Literal["platform", "tenant"] | None = None
    visible_badge: bool | None = None
    acknowledge_disclosure_responsibility: bool = False


class DeriveLocalesOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    parent_project_id: UUID
    source_locale: str
    target_locale: str
    target_region: str
    derivation_kind: str
    derivation_mode: Literal["dub_only", "dub_and_lipsync"]
    status: str
    estimated_credits: int = Field(ge=0)
    price_card_version: str
    provisional: bool
    ai_disclosure: dict[str, Any]
    voice_asset_id: UUID | None = None
    avatar_asset_id: UUID | None = None


def _require_feature_enabled() -> None:
    if not settings.studio_feature_avatar_dubbing:
        raise ApiProblem(
            status=404,
            code="AVATAR_DUBBING_NOT_ENABLED",
            title="Avatar and dubbing disabled",
            detail="Avatar and multilingual dubbing feature is not enabled.",
        )


def _map_b9_error(exc: Exception) -> ApiProblem:
    if isinstance(exc, RateLimitExceededError):
        return ApiProblem(
            status=429,
            code="RATE_LIMITED",
            title="Rate limit exceeded",
            detail="Too many requests; retry after backoff.",
            headers={"Retry-After": str(exc.retry_after_seconds)},
        )
    if isinstance(exc, StudioIdempotencyConflictError):
        return ApiProblem(
            status=409,
            code="IDEMPOTENCY_CONFLICT",
            title="Idempotency conflict",
            detail=str(exc),
        )
    if isinstance(exc, LedgerIdempotencyConflictError):
        return ApiProblem(
            status=409,
            code="IDEMPOTENCY_CONFLICT",
            title="Idempotency conflict",
            detail="A request with this Idempotency-Key is already in progress or cannot be replayed.",
        )
    if isinstance(exc, (TalentLicenseError, AiDisclosureError, MultilingualDubbingError)):
        return ApiProblem(
            status=exc.http_status,
            code=exc.code,
            title=exc.code,
            detail=str(exc),
        )
    if isinstance(
        exc,
        (LocaleNotSupportedError, TargetRegionRequiredError, TargetRegionInvalidError),
    ):
        return ApiProblem(status=422, code=exc.code, title=exc.code, detail=str(exc))
    if isinstance(exc, InsufficientCreditsError):
        return ApiProblem(
            status=409,
            code="INSUFFICIENT_CREDITS",
            title="Insufficient credits",
            detail=str(exc),
        )
    if isinstance(exc, QuotaExceededError):
        return ApiProblem(status=429, code=exc.code, title=exc.code, detail=str(exc))
    if isinstance(exc, CostCapExceeded):
        return ApiProblem(status=422, code=exc.code, title=exc.code, detail=str(exc))
    if isinstance(exc, TranslationProviderError):
        return ApiProblem(status=502, code=exc.code, title=exc.code, detail=str(exc))
    raise exc


def _item_to_out(item: Any) -> FactTranslationItemOutput:
    d = item.to_dict()
    return FactTranslationItemOutput(
        id=d["id"],
        fact_id=d["fact_id"],
        snapshot_id=d["snapshot_id"],
        locale=d["locale"],
        version=d["version"],
        source_claim_sha256=d["source_claim_sha256"],
        translated_claim=d["translated_claim"],
        status=d["status"],
        origin=d["origin"],
        confirmed_by=d["confirmed_by"],
        confirmed_at=d["confirmed_at"],
        created_at=d["created_at"],
    )


@router.get("/api/v1/studio/talent-assets", response_model=TalentAssetListOutput)
async def list_studio_talent_assets(
    session: SessionDependency,
    account_context: AccountContextDependency,
    subject_type: Annotated[Literal["avatar_likeness", "voice"] | None, Query()] = None,
    locale: Annotated[str | None, Query(max_length=16)] = None,
    region: Annotated[str | None, Query(max_length=16)] = None,
    shot_kind: Annotated[
        Literal["standard_gen", "avatar_talking_head", "product_holding_live"] | None,
        Query(),
    ] = None,
) -> TalentAssetListOutput:
    _require_feature_enabled()
    try:
        if region:
            validate_target_region(region, required=False)
        assets = await TalentRightsService(
            session, tenant_id=account_context.tenant_id
        ).list_authorized_platform_assets(
            subject_type=subject_type,
            locale=locale,
            region=region,
            shot_kind=shot_kind,
        )
    except Exception as exc:
        raise _map_b9_error(exc) from exc
    return TalentAssetListOutput(
        items=[TalentAssetItemOutput(**a.to_seller_public_dict()) for a in assets],
        supported_locales=list(settings.parsed_dubbing_supported_locales()),
        tenant_upload_enabled=False,
    )


@router.get(
    "/api/v1/products/{product_id}/fact-translations",
    response_model=FactTranslationListOutput,
)
async def list_product_fact_translations(
    product_id: UUID,
    session: SessionDependency,
    account_context: AccountContextDependency,
    locale: Annotated[str | None, Query(max_length=16)] = None,
) -> FactTranslationListOutput:
    _require_feature_enabled()
    try:
        items = await MultilingualDubbingService(
            session, tenant_id=account_context.tenant_id
        ).list_latest_fact_translations(product_id=product_id, locale=locale)
    except Exception as exc:
        raise _map_b9_error(exc) from exc
    card = get_default_sell_price_card_registry().get_card(
        settings.avatar_dubbing_sell_price_card_version
    )
    return FactTranslationListOutput(
        items=[_item_to_out(item) for item in items],
        price_card_version=card.version,
        provisional=card.provisional,
    )


@router.post(
    "/api/v1/products/{product_id}/fact-translations/generate",
    response_model=FactTranslationListOutput,
    status_code=status.HTTP_201_CREATED,
)
async def generate_product_fact_translations(
    request: Request,
    product_id: UUID,
    payload: GenerateFactTranslationsInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> FactTranslationListOutput:
    _require_feature_enabled()
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_HIGH_COST,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
        route_key = "b9_fact_translations_generate"
        req_body = {"product_id": str(product_id), **payload.model_dump(mode="json")}
        # Tx 0: idempotency lookup & snapshot lookup commit BEFORE multi-tx service call.
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=route_key,
                idempotency_key=idempotency_key,
                request_payload=req_body,
            )
            latest_snap = (
                None
                if cached is not None
                else await ProductRepository(session).get_latest_snapshot(product_id)
            )
        if cached is not None:
            st, body = cached
            if st >= 400:
                code = str(body.get("code") or "REQUEST_FAILED")
                raise ApiProblem(
                    status=st,
                    code=code,
                    title=str(body.get("title") or code),
                    detail=str(body.get("detail") or ""),
                )
            return FactTranslationListOutput(**body)

        if latest_snap is None:
            raise MultilingualDubbingError(
                "PRODUCT_NOT_FOUND", 404, f"Product {product_id} has no fact snapshot."
            )

        translation_provider = build_translation_provider(settings)
        # Service manages separate committed transactions:
        # Tx 1 (reserve_sell) -> provider call -> Tx 2 (settle OR failed_after_accept release).
        try:
            items, credits_charged = await MultilingualDubbingService(
                session, tenant_id=account_context.tenant_id
            ).generate_fact_translations(
                product_id=product_id,
                snapshot_id=latest_snap.id,
                target_locale=payload.target_locale,
                translation_provider=translation_provider,
                idempotency_key=idempotency_key,
                actor_id=account_context.user_id or "studio",
                fact_ids=payload.fact_ids,
                market_code=payload.target_region,
                project_id=payload.project_id,
                idempotency_store=(route_key, req_body),
            )
        except FactTranslationIdempotentReplay as replay:
            if replay.status_code >= 400:
                code = str(replay.body.get("code") or "REQUEST_FAILED")
                raise ApiProblem(
                    status=replay.status_code,
                    code=code,
                    title=str(replay.body.get("title") or code),
                    detail=str(replay.body.get("detail") or ""),
                ) from None
            return FactTranslationListOutput(**replay.body)
        card = get_default_sell_price_card_registry().get_card(
            settings.avatar_dubbing_sell_price_card_version
        )
        return FactTranslationListOutput(
            items=[_item_to_out(item) for item in items],
            price_card_version=card.version,
            provisional=card.provisional,
            credits_charged=credits_charged,
        )
    except Exception as exc:
        raise _map_b9_error(exc) from exc


@router.post(
    "/api/v1/products/{product_id}/fact-translations/{translation_id}/confirm",
    response_model=FactTranslationItemOutput,
)
async def confirm_product_fact_translation(
    product_id: UUID,
    translation_id: UUID,
    payload: ConfirmFactTranslationInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> FactTranslationItemOutput:
    _require_feature_enabled()
    try:
        route_key = "b9_fact_translation_confirm"
        req_body = {
            "product_id": str(product_id),
            "translation_id": str(translation_id),
            **payload.model_dump(mode="json"),
        }
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=route_key,
                idempotency_key=idempotency_key,
                request_payload=req_body,
            )
            if cached is not None:
                _st, body = cached
                return FactTranslationItemOutput(**body)

            item = await MultilingualDubbingService(
                session, tenant_id=account_context.tenant_id
            ).confirm_fact_translation(
                product_id=product_id,
                translation_id=translation_id,
                actor_id=account_context.user_id or "studio",
                action=payload.decision,
                edited_claim=payload.translated_claim,
                market_code=payload.target_region,
            )
            out = _item_to_out(item)
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=route_key,
                idempotency_key=idempotency_key,
                request_payload=req_body,
                response_status=200,
                response_body=out.model_dump(mode="json"),
            )
        return out
    except Exception as exc:
        raise _map_b9_error(exc) from exc


@router.post(
    "/api/v1/studio/video-projects/{project_id}/derive-locales",
    response_model=DeriveLocalesOutput,
    status_code=status.HTTP_201_CREATED,
)
async def derive_project_locales(
    project_id: UUID,
    payload: DeriveLocalesInput,
    session: SessionDependency,
    account_context: AccountContextDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> DeriveLocalesOutput:
    _require_feature_enabled()
    try:
        await enforce_tenant_rate_limit_committed(
            session,
            tenant_id=account_context.tenant_id,
            bucket_key=BUCKET_STUDIO_HIGH_COST,
            limit=settings.studio_high_cost_rate_limit_per_minute,
        )
        route_key = "b9_derive_locales"
        req_body = {"project_id": str(project_id), **payload.model_dump(mode="json")}
        async with session.begin():
            cached = await lookup_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=route_key,
                idempotency_key=idempotency_key,
                request_payload=req_body,
            )
            if cached is not None:
                _st, body = cached
                return DeriveLocalesOutput(**body)

            derived = await MultilingualDubbingService(
                session, tenant_id=account_context.tenant_id
            ).derive_multilingual_project(
                source_project_id=project_id,
                target_locales=[payload.target_locale],
                target_region=payload.target_region,
                derivation_mode=payload.derivation_mode,
                voice_asset_id=payload.voice_asset_id,
                voice_owner_scope=payload.voice_owner_scope,
                avatar_asset_id=payload.avatar_asset_id,
                avatar_owner_scope=payload.avatar_owner_scope or "platform",
                visible_ai_badge=payload.visible_badge,
                acknowledge_disclosure_responsibility=payload.acknowledge_disclosure_responsibility,
                actor_id=account_context.user_id or "studio",
            )
            child = derived[0]
            card = get_default_sell_price_card_registry().get_card(
                settings.avatar_dubbing_sell_price_card_version
            )
            brief = child.brief if isinstance(child.brief, dict) else {}
            est_credits = (
                card.mcp_workflow_credits.get("multilingual-dubbing", 120)
                if card.mcp_workflow_credits
                else 120
            )
            out = DeriveLocalesOutput(
                project_id=child.id,
                parent_project_id=project_id,
                source_locale=str(brief.get("source_locale") or "zh-CN"),
                target_locale=str(brief.get("language") or payload.target_locale),
                target_region=str(brief.get("target_region") or payload.target_region),
                derivation_kind=str(brief.get("derivation_kind") or "multilingual_dub"),
                derivation_mode=payload.derivation_mode,
                status=child.status.value,
                estimated_credits=int(est_credits),
                price_card_version=card.version,
                provisional=card.provisional,
                ai_disclosure=dict(brief.get("ai_disclosure") or {}),
                voice_asset_id=payload.voice_asset_id,
                avatar_asset_id=payload.avatar_asset_id,
            )
            await store_idempotency_record(
                session,
                tenant_id=account_context.tenant_id,
                operation=route_key,
                idempotency_key=idempotency_key,
                request_payload=req_body,
                response_status=201,
                response_body=out.model_dump(mode="json"),
            )
        return out
    except Exception as exc:
        raise _map_b9_error(exc) from exc
