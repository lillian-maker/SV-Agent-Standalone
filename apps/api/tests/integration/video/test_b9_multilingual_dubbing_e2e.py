"""Integration tests for B9 zh-CN -> en-US translation confirmation, derivation, prohibited rules, and no MPS fallback."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.avatar_dubbing_models import ProductFactTranslationRecord
from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.providers.fake_translation import FakeTranslationProvider
from app.api.routes import studio_avatar_dubbing as b9_routes
from app.application.multilingual_dubbing import (
    MultilingualDubbingError,
    MultilingualDubbingService,
)
from app.application.talent_rights import upsert_platform_talent_asset
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.scripts.validation import validate_prohibited_text
from app.domain.video.avatar_rights import AiDisclosureError
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotKind, ShotStatus, TransitionType, VideoShot
from app.ports.translation_provider import (
    TranslatedSegment,
    TranslationProviderError,
    TranslationRequest,
    TranslationResult,
    TranslationUsage,
)
from app.settings import settings
from tests.integration.api.test_studio_b3_features import (
    HTTPS_ORIGIN,
    _csrf,
    _seed_and_login_tenant,
    _setup_committed_app,
)


def _db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert url, "TEST_DATABASE_URL is required"
    return url


async def test_zh_to_en_translation_confirm_derive_and_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    now = datetime.now(UTC)
    try:
        async with factory() as s, s.begin():
            await s.execute(
                text("INSERT INTO tenants (id, kind, name, status) VALUES (:id, 'organization', 'B9 Dub', 'active')"),
                {"id": tid},
            )
            await s.execute(
                text(
                    "INSERT INTO tenant_points_accounts "
                    "(tenant_id, synthetic_credit_limit, updated_at) "
                    "VALUES (:id, 10000, :now) ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = 10000"
                ),
                {"id": tid, "now": now},
            )
            voice = await upsert_platform_talent_asset(
                s,
                asset_code=f"vo-en-{uuid4().hex[:6]}",
                subject_type="voice",
                source_kind="platform_stock_licensed",
                provider_catalog_ref="fake-voice-en-01",
                display_label="EN Studio Voice",
                supported_locales=["en-US"],
                allowed_shot_kinds=["standard_gen", "avatar_talking_head"],
                allowed_regions=["US", "CN"],
                rights_status="authorized",
                review_status="approved",
                actor_age_verified_adult=True,
                actor_id="ops",
            )

        with tenant_scope(tid):
            prod_id = uuid4()
            snap_id = uuid4()
            fact_id = uuid4()
            async with factory() as s, s.begin():
                await s.execute(
                    text(
                        "INSERT INTO product_sources (id, tenant_id, source_type, retrieved_at, "
                        "content_digest, raw_payload, parse_status) "
                        "VALUES (:id, :tid, 'manual', :now, :dig, '{}'::jsonb, 'parsed')"
                    ),
                    {"id": prod_id, "tid": tid, "now": now, "dig": "1" * 64},
                )
                await s.execute(
                    text(
                        "INSERT INTO product_snapshots (id, source_id, title, category_path, images, "
                        "canonical_digest, created_at) "
                        "VALUES (:id, :pid, 'Cream', '[]'::jsonb, '[]'::jsonb, :dig, :now)"
                    ),
                    {"id": snap_id, "pid": prod_id, "dig": "2" * 64, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO product_facts "
                        "(id, snapshot_id, claim_type, claim, value, evidence_kind, "
                        "evidence_locator, evidence_excerpt, confidence, status, updated_at) "
                        "VALUES (:id, :snap, 'benefit', '温和舒适，适合敏感肌', '{}'::jsonb, "
                        "'user_assertion', 'manual', '温和舒适，适合敏感肌', 1.0000, 'confirmed', :now)"
                    ),
                    {"id": fact_id, "snap": snap_id, "now": now},
                )
                src_proj = VideoProject.create(
                    scene=SceneKey.S1_PRODUCT_DIRECT,
                    title="Source ZH",
                    brief={
                        "product_name": "Hydra Cream",
                        "selling_points": ["温和舒适，适合敏感肌"],
                        "usage_scene": "日常护肤",
                        "tone": "温暖",
                        "language": "zh-CN",
                        "target_region": "CN",
                        "aspect_ratio": "9:16",
                    },
                    now=now,
                    product_id=prod_id,
                    fact_snapshot_id=snap_id,
                    fact_binding_mode=FactBindingMode.BOUND,
                    selected_fact_ids=(fact_id,),
                    target_duration_seconds=15,
                    sell_price_card_version="sell-provisional-v3",
                )
                await VideoProjectRepository(s, tenant_id=tid).add(src_proj)
                shot = VideoShot(
                    id=uuid4(),
                    project_id=src_proj.id,
                    position=1,
                    visual_prompt="Bottle closeup",
                    voiceover_text="温和舒适，适合敏感肌",
                    caption_text="温和舒适，适合敏感肌",
                    duration_seconds=5,
                    transition_type=TransitionType.NONE,
                    transition_duration_seconds=0.0,
                    bound_fact_ids=(fact_id,),
                    status=ShotStatus.SUCCEEDED,
                    current_version_id=None,
                    current_version_number=0,
                    invalidated_downstream=False,
                    created_at=now,
                    updated_at=now,
                    shot_kind=ShotKind.STANDARD_GEN,
                    locale="zh-CN",
                )
                await VideoShotRepository(s, tenant_id=tid).add_shot(shot)

            # 1. Generate machine draft -> proposed, machine_draft, 15 credits (never :included)
            async with factory() as s:
                drafts, charged = await MultilingualDubbingService(
                    s, tenant_id=tid
                ).generate_fact_translations(
                    product_id=prod_id,
                    snapshot_id=snap_id,
                    target_locale="en-US",
                    translation_provider=FakeTranslationProvider(),
                    idempotency_key=f"tr-{uuid4().hex}",
                    actor_id="seller-a",
                    market_code="US",
                )
            assert charged == 15
            assert len(drafts) == 1
            assert drafts[0].status == "proposed"
            assert drafts[0].origin == "machine_draft"
            assert drafts[0].translated_claim == "Gentle comfort for sensitive skin"

            async with factory() as s:
                tr_entries = list(
                    (
                        await s.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.tenant_id == tid,
                                PointsLedgerEntryRecord.operation == "translation",
                            )
                        )
                    ).all()
                )
            assert len(tr_entries) == 2
            for e in tr_entries:
                assert e.credits == 15
                assert ":included" not in (e.entry_metadata or {}).get("spec_key", "")

            # 2. Unconfirmed translation blocks derive-locales.
            with pytest.raises(MultilingualDubbingError) as exc_unconf:
                async with factory() as s, s.begin():
                    await MultilingualDubbingService(s, tenant_id=tid).derive_multilingual_project(
                        source_project_id=src_proj.id,
                        target_locales=["en-US"],
                        target_region="US",
                        voice_asset_id=voice.id,
                        actor_id="seller-a",
                    )
            assert exc_unconf.value.code == "FACT_TRANSLATION_UNCONFIRMED"

            # 3. Same-as-source locale rejected.
            with pytest.raises(MultilingualDubbingError) as exc_same:
                async with factory() as s, s.begin():
                    await MultilingualDubbingService(s, tenant_id=tid).derive_multilingual_project(
                        source_project_id=src_proj.id,
                        target_locales=["zh-CN"],
                        target_region="CN",
                        voice_asset_id=voice.id,
                        actor_id="seller-a",
                    )
            assert exc_same.value.code == "DERIVE_LOCALE_SAME_AS_SOURCE"

            # 4. Human confirm (append-only v2).
            async with factory() as s, s.begin():
                confirmed = await MultilingualDubbingService(s, tenant_id=tid).confirm_fact_translation(
                    product_id=prod_id,
                    translation_id=drafts[0].id,
                    actor_id="seller-a",
                    action="confirm",
                    market_code="US",
                )
                assert confirmed.version == 2
                assert confirmed.status == "confirmed"

            # 5. CN mandatory visible badge & US opt-out ack check.
            with pytest.raises(AiDisclosureError) as exc_cn:
                async with factory() as s, s.begin():
                    await MultilingualDubbingService(s, tenant_id=tid).derive_multilingual_project(
                        source_project_id=src_proj.id,
                        target_locales=["en-US"],
                        target_region="CN",
                        voice_asset_id=voice.id,
                        visible_ai_badge=False,
                        acknowledge_disclosure_responsibility=True,
                        actor_id="seller-a",
                    )
            assert exc_cn.value.code == "AI_DISCLOSURE_BADGE_REQUIRED_FOR_REGION"

            # 6. Derive en-US succeeds with US opt-out acknowledged.
            async with factory() as s, s.begin():
                derived = await MultilingualDubbingService(s, tenant_id=tid).derive_multilingual_project(
                    source_project_id=src_proj.id,
                    target_locales=["en-US"],
                    target_region="US",
                    derivation_mode="dub_only",
                    voice_asset_id=voice.id,
                    visible_ai_badge=False,
                    acknowledge_disclosure_responsibility=True,
                    actor_id="seller-a",
                )
                assert len(derived) == 1
                child = derived[0]
                assert child.parent_project_id == src_proj.id
                assert child.sell_price_card_version == "sell-provisional-v3"
                assert child.brief["derivation_kind"] == "multilingual_dub"
                assert child.brief["language"] == "en-US"
                assert child.brief["source_locale"] == "zh-CN"
                assert child.brief["ai_disclosure"]["implicit_metadata_applied"] is True
                assert child.brief["ai_disclosure"]["visible_badge_applied"] is False
                assert child.brief["ai_disclosure"]["user_opted_out_visible_badge"] is True

        # 7. Market prohibited rules check CN & US.
        assert validate_prohibited_text([("claim", "国家级第一护肤品")], market_code="CN")
        assert validate_prohibited_text([("claim", "FDA approved miracle cure")], market_code="US")
    finally:
        await engine.dispose()


async def _seed_product_for_tenant(
    factory: async_sessionmaker[AsyncSession],
    tid: UUID,
) -> tuple[UUID, UUID, UUID]:
    prod_id = uuid4()
    snap_id = uuid4()
    fact_id = uuid4()
    now = datetime.now(UTC)
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenant_points_accounts "
                "(tenant_id, synthetic_credit_limit, updated_at) "
                "VALUES (:id, 10000, :now) ON CONFLICT (tenant_id) DO UPDATE SET synthetic_credit_limit = 10000"
            ),
            {"id": tid, "now": now},
        )
    with tenant_scope(tid):
        async with factory() as s, s.begin():
            await s.execute(
                text(
                    "INSERT INTO product_sources (id, tenant_id, source_type, retrieved_at, "
                    "content_digest, raw_payload, parse_status) "
                    "VALUES (:id, :tid, 'manual', :now, :dig, '{}'::jsonb, 'parsed')"
                ),
                {"id": prod_id, "tid": tid, "now": now, "dig": uuid4().hex * 2},
            )
            await s.execute(
                text(
                    "INSERT INTO product_snapshots (id, source_id, title, category_path, images, "
                    "canonical_digest, created_at) "
                    "VALUES (:id, :pid, 'Cream', '[]'::jsonb, '[]'::jsonb, :dig, :now)"
                ),
                {"id": snap_id, "pid": prod_id, "dig": uuid4().hex * 2, "now": now},
            )
            await s.execute(
                text(
                    "INSERT INTO product_facts "
                    "(id, snapshot_id, claim_type, claim, value, evidence_kind, "
                    "evidence_locator, evidence_excerpt, confidence, status, updated_at) "
                    "VALUES (:id, :snap, 'benefit', '温和舒适，适合敏感肌', '{}'::jsonb, "
                    "'user_assertion', 'manual', '温和舒适，适合敏感肌', 1.0000, 'confirmed', :now)"
                ),
                {"id": fact_id, "snap": snap_id, "now": now},
            )
    return prod_id, snap_id, fact_id


async def _seed_translation_fixture(
    factory: async_sessionmaker[AsyncSession],
) -> tuple[UUID, UUID, UUID, UUID]:
    tid = uuid4()
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'organization', 'B9 R1-1 Dub', 'active')"
            ),
            {"id": tid},
        )
    prod_id, snap_id, fact_id = await _seed_product_for_tenant(factory, tid)
    return tid, prod_id, snap_id, fact_id


class _SpyTranslationProvider:
    provider_label = "fake-translation"

    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        tenant_id: UUID,
        *,
        output_text: str = "Gentle comfort for sensitive skin",
        raise_error: Exception | None = None,
    ) -> None:
        self._factory = factory
        self._tenant_id = tenant_id
        self._output_text = output_text
        self._raise_error = raise_error
        self.calls = 0
        self.reserve_visible_during_call = False

    async def translate(self, request: TranslationRequest) -> TranslationResult:
        self.calls += 1
        # Independent DB connection MUST already see the committed reserve row.
        async with self._factory() as check_s:
            with tenant_scope(self._tenant_id):
                reserves = list(
                    (
                        await check_s.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.tenant_id == self._tenant_id,
                                PointsLedgerEntryRecord.operation == "translation",
                                PointsLedgerEntryRecord.entry_type == "reserve",
                            )
                        )
                    ).all()
                )
        self.reserve_visible_during_call = len(reserves) == 1
        if self._raise_error is not None:
            raise self._raise_error
        return TranslationResult(
            provider=self.provider_label,
            model=request.model,
            source_locale=request.source_locale,
            target_locale=request.target_locale,
            segments=[
                TranslatedSegment(
                    segment_id=seg.segment_id,
                    text=self._output_text,
                    fact_id=seg.fact_id,
                )
                for seg in request.segments
            ],
            usage=TranslationUsage(prompt_tokens=20, completion_tokens=30, characters=len(self._output_text)),
        )


async def test_translation_prohibited_hit_commits_reserve_and_failed_after_accept_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1-1(1): market prohibited hit MUST commit reserve+release (0 seller credits, cost kept), 0 rows, 422."""
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(app, factory, provider, label="b9prohib")
    prod_id, snap_id, _fact_id = await _seed_product_for_tenant(factory, tid)
    spy = _SpyTranslationProvider(factory, tid, output_text="FDA approved miracle cure")
    monkeypatch.setattr(b9_routes, "build_translation_provider", lambda _cfg: spy)
    try:
        idem_key = f"r1-prohib-{uuid4().hex}"
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            resp = await client.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json={"target_locale": "en-US", "target_region": "US"},
            )
            assert resp.status_code == 422
            assert resp.json()["code"] == "TRANSLATION_MARKET_PROHIBITED"
            assert spy.calls == 1
            assert spy.reserve_visible_during_call is True

            # Replay with same Idempotency-Key MUST NOT re-invoke provider or add ledger rows.
            resp2 = await client.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json={"target_locale": "en-US", "target_region": "US"},
            )
            assert resp2.status_code == 422
            assert resp2.json()["code"] == "TRANSLATION_MARKET_PROHIBITED"
            assert spy.calls == 1

        async with factory() as s:
            with tenant_scope(tid):
                entries = list(
                    (
                        await s.scalars(
                            select(PointsLedgerEntryRecord)
                            .where(
                                PointsLedgerEntryRecord.tenant_id == tid,
                                PointsLedgerEntryRecord.operation == "translation",
                            )
                            .order_by(PointsLedgerEntryRecord.created_at.asc())
                        )
                    ).all()
                )
                translations = list(
                    (
                        await s.scalars(
                            select(ProductFactTranslationRecord).where(
                                ProductFactTranslationRecord.snapshot_id == snap_id
                            )
                        )
                    ).all()
                )
        assert len(translations) == 0
        assert len(entries) == 2
        by_type = {e.entry_type: e for e in entries}
        assert set(by_type) == {"reserve", "release"}
        resv_e = by_type["reserve"]
        rel_e = by_type["release"]
        assert resv_e.credits == 15
        assert Decimal(str(resv_e.estimated_cost_cny)) > 0
        assert rel_e.credits == 15
        assert rel_e.outcome == "failed_after_accept"
        assert rel_e.reason_code == "TRANSLATION_MARKET_PROHIBITED"
        assert Decimal(str(rel_e.estimated_cost_cny)) > 0
        # Seller net charge = reserve(15) - release(15) = 0; active reserved = 0.
        assert resv_e.credits - rel_e.credits == 0
    finally:
        await engine.dispose()


async def test_translation_provider_error_commits_reserve_and_release_zero_credits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1-1(2): provider failure MUST leave reserve + failed_after_accept release committed (0 seller credits)."""
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid, prod_id, snap_id, _fact_id = await _seed_translation_fixture(factory)
    spy = _SpyTranslationProvider(
        factory, tid, raise_error=TranslationProviderError("upstream timeout")
    )
    try:
        with tenant_scope(tid), pytest.raises(TranslationProviderError):
            async with factory() as s:
                await MultilingualDubbingService(s, tenant_id=tid).generate_fact_translations(
                    product_id=prod_id,
                    snapshot_id=snap_id,
                    target_locale="en-US",
                    translation_provider=spy,
                    idempotency_key=f"r1-err-{uuid4().hex}",
                    actor_id="seller-r1",
                    market_code="US",
                )
        assert spy.calls == 1
        assert spy.reserve_visible_during_call is True
        async with factory() as s:
            with tenant_scope(tid):
                entries = list(
                    (
                        await s.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.tenant_id == tid,
                                PointsLedgerEntryRecord.operation == "translation",
                            )
                        )
                    ).all()
                )
                translations = list(
                    (
                        await s.scalars(
                            select(ProductFactTranslationRecord).where(
                                ProductFactTranslationRecord.snapshot_id == snap_id
                            )
                        )
                    ).all()
                )
        assert len(translations) == 0
        assert len(entries) == 2
        by_type = {e.entry_type: e for e in entries}
        assert set(by_type) == {"reserve", "release"}
        assert by_type["release"].outcome == "failed_after_accept"
        assert by_type["release"].reason_code == "TRANSLATION_PROVIDER_ERROR"
        assert by_type["reserve"].credits == by_type["release"].credits == 15
    finally:
        await engine.dispose()


async def test_translation_idempotency_key_replay_does_not_reinvoke_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1-1(3): replaying same Idempotency-Key returns cached 201 and does NOT call provider again."""
    monkeypatch.setattr(settings, "studio_feature_avatar_dubbing", True)
    app, factory, engine, provider = await _setup_committed_app(monkeypatch)
    tid, _bid, _sub, sid, csrf = await _seed_and_login_tenant(app, factory, provider, label="b9idem")
    prod_id, _snap_id, _fact_id = await _seed_product_for_tenant(factory, tid)
    spy = _SpyTranslationProvider(factory, tid, output_text="Gentle comfort for sensitive skin")
    monkeypatch.setattr(b9_routes, "build_translation_provider", lambda _cfg: spy)
    try:
        idem_key = f"r1-idem-{uuid4().hex}"
        async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
            client.cookies.set(WEB_SESSION_COOKIE_NAME, sid)
            r1 = await client.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json={"target_locale": "en-US", "target_region": "US"},
            )
            r2 = await client.post(
                f"/api/v1/products/{prod_id}/fact-translations/generate",
                headers=_csrf(csrf, idem=idem_key),
                json={"target_locale": "en-US", "target_region": "US"},
            )
        assert r1.status_code == 201
        assert r2.status_code == 201
        assert r1.json() == r2.json()
        assert r1.json()["credits_charged"] == 15
        assert spy.calls == 1
        assert spy.reserve_visible_during_call is True

        async with factory() as s:
            with tenant_scope(tid):
                entries = list(
                    (
                        await s.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.tenant_id == tid,
                                PointsLedgerEntryRecord.operation == "translation",
                            )
                        )
                    ).all()
                )
        assert len(entries) == 2
        assert {e.entry_type for e in entries} == {"reserve", "settle"}
    finally:
        await engine.dispose()
