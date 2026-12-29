"""Integration tests for B9 zh-CN -> en-US translation confirmation, derivation, prohibited rules, and no MPS fallback."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.providers.fake_translation import FakeTranslationProvider
from app.application.multilingual_dubbing import (
    MultilingualDubbingError,
    MultilingualDubbingService,
)
from app.application.talent_rights import upsert_platform_talent_asset
from app.domain.scripts.validation import validate_prohibited_text
from app.domain.video.avatar_rights import AiDisclosureError
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotKind, ShotStatus, TransitionType, VideoShot
from app.settings import settings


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
            async with factory() as s, s.begin():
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
