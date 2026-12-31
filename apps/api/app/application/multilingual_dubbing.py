"""Application service for fact translation drafts, human confirmation, and multilingual project derivation (B9 / AD-12)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.avatar_dubbing_models import ProductFactTranslationRecord
from app.adapters.db.models import (
    ProductFactRecord,
    ProductSnapshotRecord,
    ProductSourceRecord,
)
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.paid_calls_guard import ensure_paid_calls_enabled
from app.application.points_ledger import (
    LedgerIdempotencyConflictError,
    PointsLedgerService,
)
from app.application.studio_idempotency import (
    lookup_idempotency_record,
    store_idempotency_record,
)
from app.application.talent_rights import TalentRightsService
from app.domain.billing.sell_price_card import get_default_sell_price_card_registry
from app.domain.products.entities import FactStatus, ProductFact
from app.domain.scripts.validation import validate_prohibited_text
from app.domain.video.avatar_rights import (
    TalentLicenseError,
    evaluate_talent_rights,
    resolve_ai_disclosure_policy,
)
from app.domain.video.contracts import video_route
from app.domain.video.locales import (
    normalize_locale_bcp47,
    validate_enabled_target_region,
    validate_supported_dubbing_locale,
)
from app.domain.video.projects import FactBindingMode, VideoProject, VideoProjectStatus
from app.domain.video.shots import ShotKind, ShotStatus, VideoShot
from app.ports.translation_provider import (
    TranslationProvider,
    TranslationRequest,
    TranslationSegment,
)
from app.settings import settings

DerivationMode = Literal["dub_only", "dub_and_lipsync"]


class MultilingualDubbingError(Exception):
    def __init__(self, code: str, http_status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


class FactTranslationIdempotentReplay(Exception):
    """Signals that an idempotency record already completed for this translation request."""

    def __init__(self, status_code: int, body: dict[str, Any]) -> None:
        super().__init__(f"idempotent replay status={status_code}")
        self.status_code = status_code
        self.body = body


def compute_source_claim_sha256(claim: str) -> str:
    return hashlib.sha256(claim.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class FactTranslationView:
    id: UUID
    fact_id: UUID
    snapshot_id: UUID
    locale: str
    version: int
    source_claim_sha256: str
    translated_claim: str
    status: str
    origin: str
    translated_by: str
    confirmed_by: str | None
    confirmed_at: datetime | None
    created_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "fact_id": str(self.fact_id),
            "snapshot_id": str(self.snapshot_id),
            "locale": self.locale,
            "version": self.version,
            "source_claim_sha256": self.source_claim_sha256,
            "translated_claim": self.translated_claim,
            "status": self.status,
            "origin": self.origin,
            "translated_by": self.translated_by,
            "confirmed_by": self.confirmed_by,
            "confirmed_at": (
                self.confirmed_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
                if self.confirmed_at is not None
                else None
            ),
            "created_at": self.created_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        }


def _to_view(rec: ProductFactTranslationRecord) -> FactTranslationView:
    return FactTranslationView(
        id=rec.id,
        fact_id=rec.fact_id,
        snapshot_id=rec.snapshot_id,
        locale=rec.locale,
        version=rec.version,
        source_claim_sha256=rec.source_claim_sha256,
        translated_claim=rec.translated_claim,
        status=rec.status,
        origin=rec.origin,
        translated_by=rec.translated_by,
        confirmed_by=rec.confirmed_by,
        confirmed_at=rec.confirmed_at,
        created_at=rec.created_at,
    )


class MultilingualDubbingService:
    """Commit-free orchestration service for fact translations and multilingual derivation."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
    ) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._products = ProductRepository(session, tenant_id=tenant_id)
        self._projects = VideoProjectRepository(session, tenant_id=tenant_id)
        self._shots = VideoShotRepository(session, tenant_id=tenant_id)
        self._rights = TalentRightsService(session, tenant_id=tenant_id)

    @staticmethod
    def assert_feature_enabled() -> None:
        if not settings.studio_feature_avatar_dubbing:
            raise MultilingualDubbingError(
                "AVATAR_DUBBING_NOT_ENABLED",
                404,
                "Avatar and multilingual dubbing feature is not enabled.",
            )

    async def list_latest_fact_translations(
        self,
        *,
        product_id: UUID,
        locale: str | None = None,
        snapshot_id: UUID | None = None,
    ) -> list[FactTranslationView]:
        eff_snapshot_id = snapshot_id
        if eff_snapshot_id is None:
            latest_snap = await self._products.get_latest_snapshot(product_id)
            if latest_snap is None:
                return []
            eff_snapshot_id = latest_snap.id
        stmt = (
            select(ProductFactTranslationRecord)
            .join(
                ProductSnapshotRecord,
                ProductSnapshotRecord.id == ProductFactTranslationRecord.snapshot_id,
            )
            .join(
                ProductSourceRecord,
                ProductSourceRecord.id == ProductSnapshotRecord.source_id,
            )
            .where(
                ProductFactTranslationRecord.snapshot_id == eff_snapshot_id,
                ProductSnapshotRecord.source_id == product_id,
                ProductSourceRecord.tenant_id == self._tenant_id,
            )
        )
        if locale:
            stmt = stmt.where(
                ProductFactTranslationRecord.locale == normalize_locale_bcp47(locale)
            )
        stmt = stmt.order_by(
            ProductFactTranslationRecord.fact_id.asc(),
            ProductFactTranslationRecord.locale.asc(),
            ProductFactTranslationRecord.version.desc(),
        )
        rows = (await self._session.scalars(stmt)).all()
        seen: set[tuple[UUID, str]] = set()
        latest: list[FactTranslationView] = []
        for row in rows:
            key = (row.fact_id, row.locale)
            if key in seen:
                continue
            seen.add(key)
            latest.append(_to_view(row))
        return latest

    async def generate_fact_translations(
        self,
        *,
        product_id: UUID,
        snapshot_id: UUID,
        target_locale: str,
        translation_provider: TranslationProvider,
        idempotency_key: str,
        actor_id: str,
        fact_ids: Sequence[UUID] | None = None,
        source_locale: str = "zh-CN",
        market_code: str | None = None,
        project_id: UUID | None = None,
        idempotency_store: tuple[str, dict[str, Any]] | None = None,
    ) -> tuple[list[FactTranslationView], int]:
        """Generate machine draft fact translations (status=proposed, origin=machine_draft).

        Uses separate DB transactions (R1-1):
        - Tx 1: validate, guard paid calls, reserve_sell (never `:included`), COMMIT.
        - Outside tx: invoke translation_provider.translate(...).
        - Tx 2a (provider error): release as failed_after_accept (TRANSLATION_PROVIDER_ERROR), COMMIT.
        - Tx 2b (market prohibited hit): release as failed_after_accept
          (TRANSLATION_MARKET_PROHIBITED, 0 seller credits, actual cost recorded),
          persist 0 translation rows, optionally record 422 idempotency response, COMMIT.
        - Tx 2c (success): settle, insert proposed translation rows, optionally record 201
          idempotency response, COMMIT.
        """
        if self._session.in_transaction():
            raise RuntimeError(
                "generate_fact_translations must not run inside an active DB transaction."
            )
        self.assert_feature_enabled()
        norm_source = normalize_locale_bcp47(source_locale)
        norm_target = validate_supported_dubbing_locale(target_locale)
        if norm_source == norm_target:
            raise MultilingualDubbingError(
                "DERIVE_LOCALE_SAME_AS_SOURCE",
                422,
                f"Target locale {norm_target} must differ from source locale {norm_source}.",
            )
        eff_market = validate_enabled_target_region(market_code, required=False) if market_code else None
        reservation_id = uuid4()
        ledger = PointsLedgerService(
            self._session,
            tenant_id=self._tenant_id,
            sell_price_card_version=settings.avatar_dubbing_sell_price_card_version,
        )
        provider_label = str(getattr(translation_provider, "provider_label", "fake-translation"))

        # --- Tx 1: check completed replay, load confirmed facts, guard paid calls, reserve_sell, COMMIT ---
        try:
            async with self._session.begin():
                if idempotency_store is not None:
                    idem_op, idem_payload = idempotency_store
                    cached = await lookup_idempotency_record(
                        self._session,
                        tenant_id=self._tenant_id,
                        operation=idem_op,
                        idempotency_key=idempotency_key,
                        request_payload=idem_payload,
                    )
                    if cached is not None:
                        raise FactTranslationIdempotentReplay(cached[0], cached[1])

                owned_snap = await self._session.scalar(
                    select(ProductSnapshotRecord.id)
                    .join(
                        ProductSourceRecord,
                        ProductSourceRecord.id == ProductSnapshotRecord.source_id,
                    )
                    .where(
                        ProductSnapshotRecord.id == snapshot_id,
                        ProductSnapshotRecord.source_id == product_id,
                        ProductSourceRecord.tenant_id == self._tenant_id,
                    )
                )
                if owned_snap is None:
                    raise MultilingualDubbingError(
                        "PRODUCT_NOT_FOUND",
                        404,
                        f"Product {product_id} snapshot not found.",
                    )
                if project_id is not None and await self._projects.get(project_id) is None:
                    raise MultilingualDubbingError(
                        "VIDEO_PROJECT_NOT_FOUND",
                        404,
                        f"Video project {project_id} not found.",
                    )
                all_facts = await self._products.list_facts(snapshot_id)
                if fact_ids:
                    wanted = set(fact_ids)
                    selected_facts = [f for f in all_facts if f.id in wanted]
                else:
                    selected_facts = [
                        f for f in all_facts if f.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
                    ]
                if not selected_facts:
                    raise MultilingualDubbingError(
                        "FACT_NOT_CONFIRMED",
                        422,
                        "No confirmed or locked product facts found for translation.",
                    )

                texts = [f.claim for f in selected_facts]
                est_prompt = max(1, sum(len(t) for t in texts))
                est_completion = max(1, est_prompt)
                await ensure_paid_calls_enabled("translation")
                _entry, _q, sell_quote = await ledger.reserve_sell(
                    reservation_id=reservation_id,
                    idempotency_key=f"translation:{idempotency_key}"[:128],
                    scope_type="video_project" if project_id is not None else "standalone",
                    operation="translation",
                    provider=provider_label,
                    model="fake-translation-v1",
                    units={
                        "prompt_tokens": est_prompt,
                        "completion_tokens": est_completion,
                        "target_locale": norm_target,
                    },
                    project_id=project_id,
                    step_key="b9_fact_translation",
                    metadata={"target_locale": norm_target, "snapshot_id": str(snapshot_id)},
                )
                if sell_quote.spec_key.endswith(":included") or sell_quote.credits <= 0:
                    raise RuntimeError("Translation must never fall into :included pricing.")
                reserved_credits = int(sell_quote.credits)
        except LedgerIdempotencyConflictError:
            # Winner may have committed Tx 2 right before our Tx 1 checked studio_idempotency_records.
            if idempotency_store is not None:
                idem_op, idem_payload = idempotency_store
                async with self._session.begin():
                    cached_after = await lookup_idempotency_record(
                        self._session,
                        tenant_id=self._tenant_id,
                        operation=idem_op,
                        idempotency_key=idempotency_key,
                        request_payload=idem_payload,
                    )
                if cached_after is not None:
                    raise FactTranslationIdempotentReplay(cached_after[0], cached_after[1]) from None
            raise

        # --- Outside any DB transaction: call external translation provider ---
        try:
            segments = [
                TranslationSegment(
                    segment_id=f"fact-{idx}",
                    text=fact.claim,
                    fact_id=str(fact.id),
                )
                for idx, fact in enumerate(selected_facts)
            ]
            result = await translation_provider.translate(
                TranslationRequest(
                    model="fake-translation-v1",
                    source_locale=norm_source,
                    target_locale=norm_target,
                    segments=segments,
                    idempotency_key=idempotency_key,
                )
            )
        except Exception:
            # --- Tx 2a: commit failed_after_accept release on provider error ---
            async with self._session.begin():
                await ledger.release(
                    reservation_id=reservation_id,
                    outcome="failed_after_accept",
                    reason_code="TRANSLATION_PROVIDER_ERROR",
                )
            raise

        actual_units = {
            "prompt_tokens": max(1, result.usage.prompt_tokens or est_prompt),
            "completion_tokens": max(1, result.usage.completion_tokens or est_completion),
            "target_locale": norm_target,
        }

        # --- Pure CPU market prohibited check BEFORE settle (outside tx) ---
        if eff_market:
            for _fact, seg in zip(selected_facts, result.segments, strict=True):
                hits = validate_prohibited_text(
                    [("translated_claim", seg.text)], market_code=eff_market
                )
                if hits:
                    detail = (
                        f"Translated claim violates market {eff_market} prohibited rules: "
                        f"{hits[0].message}"
                    )
                    # --- Tx 2b: release seller credits (0 net), retain cost, persist 0 rows ---
                    async with self._session.begin():
                        await ledger.release(
                            reservation_id=reservation_id,
                            outcome="failed_after_accept",
                            reason_code="TRANSLATION_MARKET_PROHIBITED",
                            actual_units=actual_units,
                            metadata={
                                "market_code": eff_market,
                                "prohibited_rule": hits[0].rule_id,
                            },
                        )
                        if idempotency_store is not None:
                            idem_op, idem_payload = idempotency_store
                            await store_idempotency_record(
                                self._session,
                                tenant_id=self._tenant_id,
                                operation=idem_op,
                                idempotency_key=idempotency_key,
                                request_payload=idem_payload,
                                response_status=422,
                                response_body={
                                    "code": "TRANSLATION_MARKET_PROHIBITED",
                                    "title": "TRANSLATION_MARKET_PROHIBITED",
                                    "detail": detail,
                                },
                            )
                    raise MultilingualDubbingError("TRANSLATION_MARKET_PROHIBITED", 422, detail)

        # --- Tx 2c: settle, append proposed draft rows, record 201 idempotency response ---
        now = datetime.now(UTC)
        created: list[FactTranslationView] = []
        async with self._session.begin():
            await ledger.settle(
                reservation_id=reservation_id,
                actual_units=actual_units,
                outcome="succeeded",
            )
            for fact, seg in zip(selected_facts, result.segments, strict=True):
                latest_ver = await self._session.scalar(
                    select(func.max(ProductFactTranslationRecord.version)).where(
                        ProductFactTranslationRecord.fact_id == fact.id,
                        ProductFactTranslationRecord.locale == norm_target,
                    )
                )
                rec = ProductFactTranslationRecord(
                    id=uuid4(),
                    fact_id=fact.id,
                    snapshot_id=snapshot_id,
                    locale=norm_target,
                    version=int(latest_ver or 0) + 1,
                    source_claim_sha256=compute_source_claim_sha256(fact.claim),
                    translated_claim=seg.text.strip(),
                    status="proposed",
                    origin="machine_draft",
                    translated_by=f"provider:{result.provider}",
                    confirmed_by=None,
                    confirmed_at=None,
                    created_at=now,
                )
                self._session.add(rec)
                await self._session.flush()
                created.append(_to_view(rec))
            if idempotency_store is not None:
                idem_op, idem_payload = idempotency_store
                card = get_default_sell_price_card_registry().get_card(
                    settings.avatar_dubbing_sell_price_card_version
                )
                body_items = [
                    {k: v for k, v in item.to_dict().items() if k != "translated_by"}
                    for item in created
                ]
                await store_idempotency_record(
                    self._session,
                    tenant_id=self._tenant_id,
                    operation=idem_op,
                    idempotency_key=idempotency_key,
                    request_payload=idem_payload,
                    response_status=201,
                    response_body={
                        "items": body_items,
                        "price_card_version": card.version,
                        "provisional": card.provisional,
                        "credits_charged": reserved_credits,
                    },
                )
        return created, reserved_credits

    async def confirm_fact_translation(
        self,
        *,
        product_id: UUID,
        translation_id: UUID,
        actor_id: str,
        action: Literal["confirm", "reject", "lock"] = "confirm",
        edited_claim: str | None = None,
        market_code: str | None = None,
    ) -> FactTranslationView:
        """Append a new human-reviewed translation version (never mutates prior rows)."""
        self.assert_feature_enabled()
        prior = await self._session.scalar(
            select(ProductFactTranslationRecord)
            .join(
                ProductFactRecord,
                ProductFactRecord.id == ProductFactTranslationRecord.fact_id,
            )
            .join(
                ProductSnapshotRecord,
                ProductSnapshotRecord.id == ProductFactTranslationRecord.snapshot_id,
            )
            .join(
                ProductSourceRecord,
                ProductSourceRecord.id == ProductSnapshotRecord.source_id,
            )
            .where(
                ProductFactTranslationRecord.id == translation_id,
                ProductFactRecord.snapshot_id == ProductSnapshotRecord.id,
                ProductSnapshotRecord.source_id == product_id,
                ProductSourceRecord.tenant_id == self._tenant_id,
            )
        )
        if prior is None:
            raise MultilingualDubbingError(
                "FACT_TRANSLATION_NOT_FOUND",
                404,
                f"Fact translation {translation_id} not found.",
            )
        final_text = (edited_claim.strip() if edited_claim is not None else prior.translated_claim)
        if not final_text:
            raise MultilingualDubbingError(
                "FACT_TRANSLATION_EMPTY",
                422,
                "Translated claim must not be empty.",
            )
        eff_market = validate_enabled_target_region(market_code, required=False) if market_code else None
        if action in {"confirm", "lock"} and eff_market:
            hits = validate_prohibited_text(
                [("translated_claim", final_text)], market_code=eff_market
            )
            if hits:
                raise MultilingualDubbingError(
                    "TRANSLATION_MARKET_PROHIBITED",
                    422,
                    f"Confirmed translation violates market {eff_market} prohibited rules: {hits[0].message}",
                )
        next_status = {"confirm": "confirmed", "reject": "rejected", "lock": "locked"}[action]
        next_origin = (
            "human_edited"
            if (edited_claim is not None and final_text != prior.translated_claim)
            else prior.origin
        )
        latest_ver = await self._session.scalar(
            select(func.max(ProductFactTranslationRecord.version)).where(
                ProductFactTranslationRecord.fact_id == prior.fact_id,
                ProductFactTranslationRecord.locale == prior.locale,
            )
        )
        now = datetime.now(UTC)
        new_rec = ProductFactTranslationRecord(
            id=uuid4(),
            fact_id=prior.fact_id,
            snapshot_id=prior.snapshot_id,
            locale=prior.locale,
            version=int(latest_ver or prior.version) + 1,
            source_claim_sha256=prior.source_claim_sha256,
            translated_claim=final_text,
            status=next_status,
            origin=next_origin,
            translated_by=actor_id if next_origin == "human_edited" else prior.translated_by,
            confirmed_by=actor_id if action in {"confirm", "lock"} else prior.confirmed_by,
            confirmed_at=now if action in {"confirm", "lock"} else prior.confirmed_at,
            created_at=now,
        )
        self._session.add(new_rec)
        await self._session.flush()
        return _to_view(new_rec)

    async def get_confirmed_translations_map(
        self,
        *,
        snapshot_id: UUID,
        facts: Sequence[ProductFact],
        locale: str,
    ) -> dict[UUID, str]:
        """Return {fact_id: translated_claim} only for latest confirmed/locked matching current claim sha256."""
        norm_locale = normalize_locale_bcp47(locale)
        rows = (
            await self._session.scalars(
                select(ProductFactTranslationRecord)
                .join(
                    ProductSnapshotRecord,
                    ProductSnapshotRecord.id == ProductFactTranslationRecord.snapshot_id,
                )
                .join(
                    ProductSourceRecord,
                    ProductSourceRecord.id == ProductSnapshotRecord.source_id,
                )
                .where(
                    ProductFactTranslationRecord.snapshot_id == snapshot_id,
                    ProductFactTranslationRecord.locale == norm_locale,
                    ProductSourceRecord.tenant_id == self._tenant_id,
                )
                .order_by(
                    ProductFactTranslationRecord.fact_id.asc(),
                    ProductFactTranslationRecord.version.desc(),
                )
            )
        ).all()
        latest_by_fact: dict[UUID, ProductFactTranslationRecord] = {}
        for row in rows:
            latest_by_fact.setdefault(row.fact_id, row)
        confirmed: dict[UUID, str] = {}
        for fact in facts:
            rec = latest_by_fact.get(fact.id)
            if rec is None:
                continue
            if rec.status not in {"confirmed", "locked"}:
                continue
            if rec.source_claim_sha256 != compute_source_claim_sha256(fact.claim):
                continue
            confirmed[fact.id] = rec.translated_claim
        return confirmed

    def estimate_derived_shots_credits(
        self,
        *,
        source_project: VideoProject,
        source_shots: Sequence[VideoShot],
        confirmed_map: dict[UUID, str],
        derivation_mode: DerivationMode,
        price_card_version: str | None = None,
    ) -> tuple[int, str, bool]:
        """Compute exact estimated credits using the shared quote_shot_specs function."""
        import app.domain.billing.sell_price_card as sell_price_card_mod
        from app.application.studio_credits import ShotEstimateSpec, quote_shot_specs

        eff_version = price_card_version or settings.avatar_dubbing_sell_price_card_version
        registry = sell_price_card_mod.get_default_sell_price_card_registry(
            version_override=eff_version
        )
        card = registry.get_card(eff_version)
        if not source_shots:
            return 0, card.version, card.provisional
        aspect_ratio = str(source_project.brief.get("aspect_ratio") or "9:16")
        raw_tier = str(source_project.brief.get("quality_tier") or "standard").strip().lower()
        quality_tier = raw_tier if raw_tier in card.video_credits_per_request_second else "standard"
        model_id = video_route(source_project.scene).primary
        specs: list[ShotEstimateSpec] = []
        for s in source_shots:
            translated_line = (
                confirmed_map[s.bound_fact_ids[0]]
                if s.bound_fact_ids and s.bound_fact_ids[0] in confirmed_map
                else s.voiceover_text
            )
            has_vo = bool((translated_line or "").strip())
            reused_clip = (
                derivation_mode == "dub_only"
                and s.shot_kind is ShotKind.STANDARD_GEN
                and bool(s.clip_storage_path)
            )
            kind_val: Literal["standard_gen", "avatar_talking_head", "product_holding_live"] = (
                "avatar_talking_head"
                if s.shot_kind is ShotKind.AVATAR_TALKING_HEAD
                else (
                    "product_holding_live"
                    if s.shot_kind is ShotKind.PRODUCT_HOLDING_LIVE
                    else "standard_gen"
                )
            )
            specs.append(
                ShotEstimateSpec(
                    duration_seconds=max(1, int(s.duration_seconds)),
                    shot_kind=kind_val,
                    lip_sync_enabled=(derivation_mode == "dub_and_lipsync" and has_vo),
                    include_voiceover=has_vo,
                    use_dubbing_tts=has_vo,
                    reuse_source_clip=reused_clip,
                )
            )
        quoted = quote_shot_specs(
            specs,
            aspect_ratio=aspect_ratio,
            quality_tier=quality_tier,
            model_id=model_id,
            registry=registry,
            version=card.version,
        )
        return int(quoted.total_credits), quoted.price_card_version, quoted.provisional

    async def estimate_derive_multilingual_project(
        self,
        *,
        source_project_id: UUID,
        target_locale: str,
        target_region: str,
        derivation_mode: DerivationMode = "dub_only",
        voice_asset_id: UUID | None = None,
        voice_owner_scope: str = "platform",
        avatar_asset_id: UUID | None = None,
        avatar_owner_scope: str = "platform",
        visible_ai_badge: bool | None = None,
        acknowledge_disclosure_responsibility: bool = False,
    ) -> dict[str, Any]:
        """Validate and quote multilingual derivation with ZERO DB writes (dry_run=True)."""
        self.assert_feature_enabled()
        source_project = await self._projects.get(source_project_id)
        if source_project is None:
            raise MultilingualDubbingError(
                "VIDEO_PROJECT_NOT_FOUND",
                404,
                f"Source project {source_project_id} not found.",
            )
        source_locale = normalize_locale_bcp47(
            str(source_project.brief.get("language") or "zh-CN")
        )
        validated_region = validate_enabled_target_region(target_region, required=True)
        assert validated_region is not None
        norm_target = validate_supported_dubbing_locale(target_locale)
        if norm_target == source_locale:
            raise MultilingualDubbingError(
                "DERIVE_LOCALE_SAME_AS_SOURCE",
                422,
                f"Target locale {norm_target} equals source locale {source_locale}.",
            )
        disclosure = resolve_ai_disclosure_policy(
            target_region=validated_region,
            locale=norm_target,
            visible_badge=visible_ai_badge,
            acknowledge_disclosure_responsibility=acknowledge_disclosure_responsibility,
        )
        if voice_asset_id is None:
            raise TalentLicenseError(
                "TALENT_LICENSE_NOT_FOUND",
                422,
                "Licensed voice_asset_id is required.",
            )
        v_scope = "tenant" if voice_owner_scope == "tenant" else "platform"
        v_asset = await self._rights.get_asset(voice_asset_id, owner_scope=v_scope)  # type: ignore[arg-type]
        evaluate_talent_rights(
            v_asset,
            expected_subject_type="voice",
            target_region=validated_region,
            locale=norm_target,
            shot_kind=(
                ShotKind.AVATAR_TALKING_HEAD.value
                if derivation_mode == "dub_and_lipsync"
                else ShotKind.STANDARD_GEN.value
            ),
        )
        if derivation_mode == "dub_and_lipsync" or avatar_asset_id is not None:
            if avatar_asset_id is None:
                raise TalentLicenseError(
                    "TALENT_LICENSE_NOT_FOUND",
                    422,
                    "Licensed avatar_asset_id is required for dub_and_lipsync.",
                )
            a_scope = "tenant" if avatar_owner_scope == "tenant" else "platform"
            a_asset = await self._rights.get_asset(avatar_asset_id, owner_scope=a_scope)  # type: ignore[arg-type]
            evaluate_talent_rights(
                a_asset,
                expected_subject_type="avatar_likeness",
                target_region=validated_region,
                locale=norm_target,
                shot_kind=ShotKind.AVATAR_TALKING_HEAD.value,
            )

        selected_facts: list[ProductFact] = []
        if (
            source_project.fact_binding_mode is FactBindingMode.BOUND
            and source_project.fact_snapshot_id is not None
            and source_project.selected_fact_ids
        ):
            all_facts = await self._products.list_facts(source_project.fact_snapshot_id)
            selected_set = set(source_project.selected_fact_ids)
            selected_facts = [f for f in all_facts if f.id in selected_set]

        confirmed_map: dict[UUID, str] = {}
        if selected_facts and source_project.fact_snapshot_id is not None:
            confirmed_map = await self.get_confirmed_translations_map(
                snapshot_id=source_project.fact_snapshot_id,
                facts=selected_facts,
                locale=norm_target,
            )
            missing = [str(f.id) for f in selected_facts if f.id not in confirmed_map]
            if missing:
                raise MultilingualDubbingError(
                    "FACT_TRANSLATION_UNCONFIRMED",
                    422,
                    f"Human-confirmed translation required for locale {norm_target} "
                    f"before deriving project (missing fact IDs: {', '.join(missing[:3])}).",
                )

        source_shots = await self._shots.list_shots(source_project_id)
        est_credits, card_ver, provisional = self.estimate_derived_shots_credits(
            source_project=source_project,
            source_shots=source_shots,
            confirmed_map=confirmed_map,
            derivation_mode=derivation_mode,
        )
        return {
            "source_locale": source_locale,
            "target_locale": norm_target,
            "target_region": validated_region,
            "derivation_kind": "multilingual_dub",
            "derivation_mode": derivation_mode,
            "estimated_credits": est_credits,
            "price_card_version": card_ver,
            "provisional": provisional,
            "ai_disclosure": disclosure.to_dict(),
        }

    async def derive_multilingual_project(
        self,
        *,
        source_project_id: UUID,
        target_locales: Sequence[str],
        target_region: str,
        derivation_mode: DerivationMode = "dub_only",
        voice_asset_id: UUID | None = None,
        voice_owner_scope: str = "platform",
        avatar_asset_id: UUID | None = None,
        avatar_owner_scope: str = "platform",
        visible_ai_badge: bool | None = None,
        acknowledge_disclosure_responsibility: bool = False,
        actor_id: str = "studio",
    ) -> list[VideoProject]:
        """Derive child multilingual dubbing projects after strict Q-L2/Q-L3/rights gates.

        Rules:
        - Source locale comes from normalized source_project.brief['language'].
        - Every target locale must be in REM_DUBBING_SUPPORTED_LOCALES and != source_locale.
        - target_region is required (ISO-3166-1 alpha-2 or GLOBAL).
        - AI disclosure policy enforced (CN mandatory badge; non-CN opt-out requires ack + audit).
        - Bound projects require human-confirmed/locked translations matching source_claim_sha256.
        - Talent rights verified BEFORE creating child project or touching ledger (zero MPS fallback).
        - Only standard_gen silent clips may be reused in dub_only mode; dubbing TTS/subtitles/
          avatar/lip-sync are NEVER 0-credit reused.
        """
        self.assert_feature_enabled()
        source_project = await self._projects.get(source_project_id)
        if source_project is None:
            raise MultilingualDubbingError(
                "VIDEO_PROJECT_NOT_FOUND",
                404,
                f"Source project {source_project_id} not found.",
            )
        source_locale = normalize_locale_bcp47(
            str(source_project.brief.get("language") or "zh-CN")
        )
        validated_region = validate_enabled_target_region(target_region, required=True)
        assert validated_region is not None
        if not target_locales:
            raise MultilingualDubbingError(
                "LOCALE_NOT_SUPPORTED",
                422,
                "At least one target locale is required.",
            )

        norm_targets: list[str] = []
        for raw_loc in target_locales:
            norm_loc = validate_supported_dubbing_locale(raw_loc)
            if norm_loc == source_locale:
                raise MultilingualDubbingError(
                    "DERIVE_LOCALE_SAME_AS_SOURCE",
                    422,
                    f"Target locale {norm_loc} equals source locale {source_locale}.",
                )
            if norm_loc not in norm_targets:
                norm_targets.append(norm_loc)

        # Validate talent rights and confirmed translations for ALL targets before writing anything.
        selected_facts: list[ProductFact] = []
        if (
            source_project.fact_binding_mode is FactBindingMode.BOUND
            and source_project.fact_snapshot_id is not None
            and source_project.selected_fact_ids
        ):
            all_facts = await self._products.list_facts(source_project.fact_snapshot_id)
            selected_set = set(source_project.selected_fact_ids)
            selected_facts = [f for f in all_facts if f.id in selected_set]

        source_shots = await self._shots.list_shots(source_project_id)
        derived_projects: list[VideoProject] = []
        now = datetime.now(UTC)

        for target_locale in norm_targets:
            disclosure = resolve_ai_disclosure_policy(
                target_region=validated_region,
                locale=target_locale,
                visible_badge=visible_ai_badge,
                acknowledge_disclosure_responsibility=acknowledge_disclosure_responsibility,
            )
            await self._rights.assert_authorized(
                asset_id=voice_asset_id,
                owner_scope=voice_owner_scope,
                expected_subject_type="voice",
                target_region=validated_region,
                locale=target_locale,
                shot_kind=(
                    ShotKind.AVATAR_TALKING_HEAD.value
                    if derivation_mode == "dub_and_lipsync"
                    else ShotKind.STANDARD_GEN.value
                ),
                actor_id=actor_id,
                actor_channel="studio",
                action="derive_locale_voice_rights_check",
            )
            if derivation_mode == "dub_and_lipsync" or avatar_asset_id is not None:
                await self._rights.assert_authorized(
                    asset_id=avatar_asset_id,
                    owner_scope=avatar_owner_scope,
                    expected_subject_type="avatar_likeness",
                    target_region=validated_region,
                    locale=target_locale,
                    shot_kind=ShotKind.AVATAR_TALKING_HEAD.value,
                    actor_id=actor_id,
                    actor_channel="studio",
                    action="derive_locale_avatar_rights_check",
                )

            confirmed_map: dict[UUID, str] = {}
            if selected_facts and source_project.fact_snapshot_id is not None:
                confirmed_map = await self.get_confirmed_translations_map(
                    snapshot_id=source_project.fact_snapshot_id,
                    facts=selected_facts,
                    locale=target_locale,
                )
                missing = [str(f.id) for f in selected_facts if f.id not in confirmed_map]
                if missing:
                    raise MultilingualDubbingError(
                        "FACT_TRANSLATION_UNCONFIRMED",
                        422,
                        f"Human-confirmed translation required for locale {target_locale} "
                        f"before deriving project (missing fact IDs: {', '.join(missing[:3])}).",
                    )

            reusable_source_clips: dict[str, dict[str, Any]] = {}
            if derivation_mode == "dub_only":
                for s in source_shots:
                    if s.shot_kind is ShotKind.STANDARD_GEN and s.clip_storage_path:
                        reusable_source_clips[str(s.position)] = {
                            "clip_storage_path": s.clip_storage_path,
                            "duration_seconds": s.duration_seconds,
                        }

            child_brief = dict(source_project.brief)
            child_brief.update(
                {
                    "language": target_locale,
                    "source_locale": source_locale,
                    "target_region": validated_region,
                    "derivation_kind": "multilingual_dub",
                    "derivation_mode": derivation_mode,
                    "ai_disclosure": disclosure.to_dict(),
                }
            )
            if reusable_source_clips:
                child_brief["reusable_source_clips"] = reusable_source_clips
            if voice_asset_id is not None:
                child_brief["voice_asset_id"] = str(voice_asset_id)
                child_brief["voice_owner_scope"] = voice_owner_scope
            if avatar_asset_id is not None:
                child_brief["avatar_asset_id"] = str(avatar_asset_id)
                child_brief["avatar_owner_scope"] = avatar_owner_scope

            child = VideoProject.create(
                scene=source_project.scene,
                title=f"{source_project.title} [{target_locale}]",
                brief=child_brief,
                now=now,
                product_id=source_project.product_id,
                fact_snapshot_id=source_project.fact_snapshot_id,
                fact_binding_mode=source_project.fact_binding_mode,
                selected_fact_ids=source_project.selected_fact_ids,
                excluded_fact_ids=source_project.excluded_fact_ids,
                created_by_user_id=actor_id,
                target_duration_seconds=source_project.target_duration_seconds,
                sell_price_card_version=settings.avatar_dubbing_sell_price_card_version,
                context_pointers=source_project.context_pointers,
            )
            child = replace(
                child,
                status=VideoProjectStatus.DRAFT,
                parent_project_id=source_project.id,
                derivation_kind="multilingual_dub",
                derivation_mode=derivation_mode,
            )
            await self._projects.add(child)
            await self._rights.record_ai_disclosure_opt_out_audit(
                policy=disclosure,
                project_id=child.id,
                actor_id=actor_id,
                actor_channel="studio",
            )

            child_shots: list[VideoShot] = []
            for s in source_shots:
                translated_line = (
                    confirmed_map[s.bound_fact_ids[0]]
                    if s.bound_fact_ids and s.bound_fact_ids[0] in confirmed_map
                    else s.voiceover_text
                )
                child_shots.append(
                    VideoShot(
                        id=uuid4(),
                        project_id=child.id,
                        position=s.position,
                        source_storyboard_shot_index=s.source_storyboard_shot_index,
                        visual_prompt=s.visual_prompt,
                        voiceover_text=translated_line,
                        caption_text=translated_line,
                        duration_seconds=s.duration_seconds,
                        transition_type=s.transition_type,
                        transition_duration_seconds=s.transition_duration_seconds,
                        bound_fact_ids=s.bound_fact_ids,
                        status=ShotStatus.PENDING,
                        current_version_id=None,
                        current_version_number=0,
                        invalidated_downstream=False,
                        created_at=now,
                        updated_at=now,
                        shot_kind=s.shot_kind,
                        avatar_asset_id=avatar_asset_id or s.avatar_asset_id,
                        avatar_owner_scope=avatar_owner_scope if avatar_asset_id else s.avatar_owner_scope,
                        voice_asset_id=voice_asset_id or s.voice_asset_id,
                        voice_owner_scope=voice_owner_scope if voice_asset_id else s.voice_owner_scope,
                        locale=target_locale,
                        target_region=validated_region,
                        lip_sync_enabled=(derivation_mode == "dub_and_lipsync"),
                    )
                )
            if child_shots:
                await self._shots.add_shots(child_shots)
            derived_projects.append(child)

        return derived_projects
