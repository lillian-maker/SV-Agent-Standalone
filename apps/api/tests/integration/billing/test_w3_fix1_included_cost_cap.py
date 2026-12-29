"""W3-FIX1 integration & concurrency tests for per-project `:included` sell cost cap."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectRecord,
    VideoProjectSubmitAttemptRecord,
)
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.points_ledger import PointsLedgerService
from app.application.points_reconciliation import PointsLedgerReconciliationService
from app.application.video_project_executor import StepBlocked, VideoProjectStepExecutor
from app.application.video_project_facts import (
    load_pending_product_confirmed_bundle,
    verify_bound_facts_for_update,
)
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.domain.billing.price_card import (
    CostCapExceeded,
    PriceCardRegistry,
    get_default_price_card_registry,
    parse_price_card,
)
from app.domain.billing.sell_price_card import (
    SellPriceCardRegistry,
    get_default_sell_price_card_registry,
    parse_sell_price_card,
)
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.budget import BudgetLimits
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.text_provider import TextGenerationRequest, TextGenerationResult
from app.ports.tts_provider import TtsRequest, TtsResult
from app.ports.video_project_journal import JournalSubmitBlocked
from app.ports.video_provider import VideoGenerationRequest, VideoSubmission, VideoTaskStatus
from app.settings import settings
from tests.integration.api.test_studio_b3_contracts import _csrf_headers, _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


class _BoundTextProvider:
    provider_label = "fake_text"
    model = "fake-text"

    def __init__(self, *, claims: list[str], fact_ids: list[str]) -> None:
        self._claims = claims
        self._fact_ids = fact_ids
        self.call_count = 0

    async def generate(self, request: TextGenerationRequest) -> TextGenerationResult:
        self.call_count += 1
        shots = [
            {
                "index": idx,
                "duration_seconds": 5,
                "visual": "Product close-up",
                "voiceover": claim,
                "product_claims": [claim],
                "supported_fact_ids": [fid],
            }
            for idx, (claim, fid) in enumerate(zip(self._claims, self._fact_ids, strict=True), start=1)
        ]
        payload = {
            "voiceover": " ".join(self._claims),
            "shots": shots,
            "summary": "included cost cap repro script",
            "items": [],
            "notes": "ok",
        }
        return TextGenerationResult(
            model="fake-text",
            content=json.dumps(payload, ensure_ascii=False),
            usage={"prompt_tokens": 100, "completion_tokens": 120},
        )


class _UnusedVideoProvider:
    provider_label = "fake_video"

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        raise AssertionError("video submit should not run")

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        raise AssertionError("video get_status should not run")


class _UnusedTtsProvider:
    provider_label = "fake_tts"

    async def synthesize(self, request: TtsRequest) -> TtsResult:
        raise AssertionError("tts synthesize should not run")


class _UnusedIntake:
    async def download(self, _url: str, _dest: Path) -> DownloadedMedia:
        raise AssertionError("intake should not run")


class _UnusedProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        raise AssertionError("probe should not run")


class _UnusedAssembler:
    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        raise AssertionError("assembler should not run")


def _registry_with_included_cap(cap_cny: str, *, version: str = "sell-cap-test") -> SellPriceCardRegistry:
    base = get_default_sell_price_card_registry()
    card = parse_sell_price_card(
        {
            "version": version,
            "effective_from": "2026-12-28T00:00:00Z",
            "provisional": True,
            "max_variable_cost_per_credit_cny": "0.025",
            "included_operation_max_cost_cny_per_project": cap_cny,
            "storyboard_credits": 150,
            "tts_assembly_credits_per_shot": 4,
            "video_credits_per_request_second": {"standard": 25, "high": 45},
            "allowed_aspect_ratios": ["9:16", "16:9", "1:1"],
            "mcp_workflow_credits": {},
        }
    )
    return base.with_card(card, make_default=True)


def _advance_to_step(project: VideoProject, target: StepKey) -> VideoProject:
    idx = next(i for i, step in enumerate(project.steps) if step.key is target)
    return replace(project, current_step_index=idx)


async def _seed_tenant_and_project(
    factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    sell_version: str = "sell-provisional-v1",
    credit_limit: int = 50_000,
    title: str = "W3-FIX1 project",
) -> VideoProject:
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'personal', :name, 'active') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"id": tenant_id, "name": f"Tenant {str(tenant_id)[:8]}"},
        )
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title=title,
        brief={
            "product_name": "Bottle",
            "selling_points": ["Lightweight"],
            "usage_scene": "Daily commute",
            "tone": "Clean and factual",
            "aspect_ratio": "9:16",
        },
        fact_binding_mode=FactBindingMode.EXEMPT,
        sell_price_card_version=sell_version,
    )
    with tenant_scope(tenant_id):
        async with factory() as s, s.begin():
            await PointsLedgerRepository(s, tenant_id=tenant_id).set_tenant_synthetic_credit_limit(
                credit_limit
            )
            await VideoProjectRepository(s, tenant_id=tenant_id).add(project)
    return project


async def test_web_entry_default_sell_card_scripts_and_image_included_succeed_zero_credits(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Repro #1: web intent creates default sell-priced project; scripts & image succeed with 0 credits and recorded cost."""
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_project_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )

    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    claim = "续航24小时"

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_intent = await client.post(
            "/api/v1/studio/intents",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="w3-fix1-repro-1"),
            json={
                "intent_kind": "idea_text",
                "idea_text": claim,
                "target_duration_seconds": 15,
                "aspect_ratio": "9:16",
                "fast_mode": False,
            },
        )
        assert r_intent.status_code == 201, r_intent.text
        body = r_intent.json()
        product_id = body["product_id"]
        project_id = UUID(body["project_id"])

        r_prod = await client.get(f"/api/v1/studio/products/{product_id}", cookies=cookies)
        assert r_prod.status_code == 200
        fact_id = r_prod.json()["facts"][0]["id"]
        r_confirm = await client.patch(
            f"/api/v1/products/{product_id}/facts/{fact_id}",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={"status": "confirmed"},
        )
        assert r_confirm.status_code == 200

    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    async with factory() as s, s.begin():
        repo_init = PointsLedgerRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        await repo_init.set_tenant_synthetic_credit_limit(50_000)
        bal_before = await repo_init.get_tenant_balance_breakdown(default_limit=0)

    project = await VideoProjectRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).get(project_id)
    assert project is not None
    assert project.sell_price_card_version == settings.sell_price_card_version

    async def _fact_loader(target_project: VideoProject) -> Any:
        async with factory() as fs:
            if target_project.fact_binding_mode is FactBindingMode.BOUND:
                return await verify_bound_facts_for_update(fs, target_project)
            return await load_pending_product_confirmed_bundle(fs, target_project)

    journal = DbVideoProjectStepJournal(factory, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    text_provider = _BoundTextProvider(claims=[claim], fact_ids=[fact_id])
    executor = VideoProjectStepExecutor(
        text_provider=text_provider,
        video_provider=_UnusedVideoProvider(),
        tts_provider=_UnusedTtsProvider(),
        default_voice_id="voice-1",
        intake=_UnusedIntake(),
        probe=_UnusedProbe(),
        assembler=_UnusedAssembler(),
        journal=journal,
        output_root=tmp_path,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        require_tenant_for_paths=True,
        fact_loader=_fact_loader,
    )

    cur = _advance_to_step(project, StepKey.SCRIPTS)
    scripts_out = await executor.execute(cur, cur.current_step)
    assert scripts_out["step"] == StepKey.SCRIPTS.value
    assert text_provider.call_count == 1

    # Also verify image:included succeeds with 0 credits and positive estimated_cost_cny
    img_res = await journal.reserve_image_submit(
        project_id,
        StepKey.KEYFRAME_IMAGES.value,
        input_digest="a" * 64,
        idempotency_key="w3-fix1-img-1",
        provider="fake_image",
        model="OG:image2_high",
        image_count=1,
        resolution="1K",
        limits=BudgetLimits(max_credits=5000, max_paid_submits=10, max_text_calls=20),
    )
    assert img_res.kind == "proceed"
    assert img_res.credits_reserved == 0
    assert img_res.attempt_id is not None
    await journal.mark_submit_succeeded(img_res.attempt_id, actual_units={"images": 1}, resolution="1K")

    async with factory() as s:
        repo = PointsLedgerRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        bal = await repo.get_tenant_balance_breakdown(default_limit=0)
        assert bal.available_credits == bal_before.available_credits
        assert bal.reserved_credits == bal_before.reserved_credits
        summary = await repo.get_project_summary(project_id)
        assert summary.credits_reserved_active == 0
        assert summary.credits_settled == 0
        entries = await repo.list_project_entries(project_id)

    text_entries = [e for e in entries if e.operation == "text"]
    image_entries = [e for e in entries if e.operation == "image"]
    assert {e.entry_type for e in text_entries} == {"reserve", "settle"}
    assert {e.entry_type for e in image_entries} == {"reserve", "settle"}
    for e in text_entries:
        assert e.pricing_kind == "sell"
        assert e.credits == 0
        assert e.entry_metadata.get("spec_key") == "text:included"
        assert Decimal(str(e.estimated_cost_cny)) > Decimal(0)
    for e in image_entries:
        assert e.pricing_kind == "sell"
        assert e.credits == 0
        assert e.entry_metadata.get("spec_key") == "image:included"
        assert Decimal(str(e.estimated_cost_cny)) > Decimal(0)


async def test_included_cap_exceeded_blocks_second_call_with_zero_side_effects(
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Repro #2: small cap permits 1st included call and rejects 2nd with COST_CAP_EXCEEDED and zero side effects."""
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_project_executor.ensure_paid_calls_enabled",
        _allow_paid,
    )

    tid = uuid4()
    engine = create_async_engine(test_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        small_reg = _registry_with_included_cap("0.015000", version="sell-small-cap")
        project = await _seed_tenant_and_project(
            factory, tenant_id=tid, sell_version="sell-small-cap", title="Small cap"
        )
        journal = DbVideoProjectStepJournal(
            factory,
            tenant_id=tid,
            sell_price_card_registry=small_reg,
        )
        text_provider = _BoundTextProvider(claims=["Lightweight"], fact_ids=["f-1"])
        executor = VideoProjectStepExecutor(
            text_provider=text_provider,
            video_provider=_UnusedVideoProvider(),
            tts_provider=_UnusedTtsProvider(),
            default_voice_id="voice-1",
            intake=_UnusedIntake(),
            probe=_UnusedProbe(),
            assembler=_UnusedAssembler(),
            journal=journal,
            output_root=tmp_path,
            tenant_id=tid,
            require_tenant_for_paths=True,
        )

        with tenant_scope(tid):
            # First included text reserve costs ~¥0.010-0.011 (< ¥0.015 cap) -> succeeds
            r1 = await journal.reserve_text_submit(
                project.id,
                StepKey.STRATEGY.value,
                input_digest="1" * 64,
                idempotency_key="cap-txt-1",
                provider="fake_text",
                model="fake-text",
                estimated_prompt_tokens=200,
                max_output_tokens=2500,
                limits=BudgetLimits(max_credits=5000, max_text_calls=20),
            )
            assert r1.attempt_id is not None
            await journal.mark_submit_succeeded(
                r1.attempt_id,
                actual_units={"prompt_tokens": 200, "completion_tokens": 2000},
            )

            # Snapshot DB state before rejected 2nd call
            async with factory() as s:
                ledger_count_before = int(
                    await s.scalar(
                        select(func.count(PointsLedgerEntryRecord.id)).where(
                            PointsLedgerEntryRecord.project_id == project.id
                        )
                    )
                    or 0
                )
                attempts_before = int(
                    await s.scalar(
                        select(func.count(VideoProjectSubmitAttemptRecord.id)).where(
                            VideoProjectSubmitAttemptRecord.project_id == project.id
                        )
                    )
                    or 0
                )
                proj_before = await s.get(VideoProjectRecord, project.id)
                assert proj_before is not None
                state_before = (
                    proj_before.status,
                    proj_before.current_step_index,
                    proj_before.revision,
                    proj_before.steps,
                )

            # 2nd included call via executor hits COST_CAP_EXCEEDED
            cur = _advance_to_step(project, StepKey.SCRIPTS)
            with pytest.raises(StepBlocked) as exc_info:
                await executor.execute(cur, cur.current_step)
            assert exc_info.value.code == "COST_CAP_EXCEEDED"
            assert text_provider.call_count == 0

            # Verify ZERO side effects
            async with factory() as s:
                ledger_count_after = int(
                    await s.scalar(
                        select(func.count(PointsLedgerEntryRecord.id)).where(
                            PointsLedgerEntryRecord.project_id == project.id
                        )
                    )
                    or 0
                )
                attempts_after = int(
                    await s.scalar(
                        select(func.count(VideoProjectSubmitAttemptRecord.id)).where(
                            VideoProjectSubmitAttemptRecord.project_id == project.id
                        )
                    )
                    or 0
                )
                proj_after = await s.get(VideoProjectRecord, project.id)
                assert proj_after is not None
                state_after = (
                    proj_after.status,
                    proj_after.current_step_index,
                    proj_after.revision,
                    proj_after.steps,
                )

            assert ledger_count_after == ledger_count_before
            assert attempts_after == attempts_before
            assert state_after == state_before
    finally:
        await engine.dispose()


async def test_included_without_project_id_always_rejected(
    db_session: AsyncSession,
) -> None:
    """Included sell reserves without project_id must fail closed even for zero-cost models."""
    tid = uuid4()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'personal', 'no-proj', 'active')"
            ),
            {"id": tid},
        )
    with tenant_scope(tid):
        async with factory() as s, s.begin():
            svc = PointsLedgerService(s, tenant_id=tid, sell_price_card_version="sell-provisional-v1")
            for model in ("fake-text", "deterministic-v1"):
                with pytest.raises(CostCapExceeded) as exc_info:
                    await svc.reserve_sell(
                        reservation_id=uuid4(),
                        idempotency_key=f"no-proj-{model}",
                        scope_type="standalone",
                        operation="text",
                        provider="fake",
                        model=model,
                        units={"prompt_tokens": 100, "completion_tokens": 100},
                        project_id=None,
                    )
                assert exc_info.value.code == "COST_CAP_EXCEEDED"
            count = int(
                await s.scalar(
                    select(func.count(PointsLedgerEntryRecord.id)).where(
                        PointsLedgerEntryRecord.tenant_id == tid
                    )
                )
                or 0
            )
            assert count == 0


async def test_project_isolation_released_excluded_and_settled_uses_actual_cost(
    db_session: AsyncSession,
) -> None:
    """Cumulative cap is per-project, ignores released reservations, and uses actual settled cost."""
    tid = uuid4()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    cap_reg = _registry_with_included_cap("0.25", version="sell-iso-cap")
    proj_a = await _seed_tenant_and_project(factory, tenant_id=tid, sell_version="sell-iso-cap", title="A")
    proj_b = await _seed_tenant_and_project(factory, tenant_id=tid, sell_version="sell-iso-cap", title="B")
    proj_c = await _seed_tenant_and_project(factory, tenant_id=tid, sell_version="sell-iso-cap", title="C")
    proj_d = await _seed_tenant_and_project(factory, tenant_id=tid, sell_version="sell-iso-cap", title="D")

    with tenant_scope(tid):
        async with factory() as s, s.begin():
            svc = PointsLedgerService(
                s,
                tenant_id=tid,
                sell_registry=cap_reg,
                sell_price_card_version="sell-iso-cap",
            )
            # Project A: 1 image 1K OG:image2_high (¥0.20) succeeds; 2nd (¥0.40 > ¥0.25) fails
            await svc.reserve_sell(
                reservation_id=uuid4(),
                idempotency_key="a-1",
                scope_type="video_project",
                operation="image",
                provider="vod",
                model="OG:image2_high",
                units={"images": 1},
                resolution="1K",
                project_id=proj_a.id,
            )
            with pytest.raises(CostCapExceeded):
                await svc.reserve_sell(
                    reservation_id=uuid4(),
                    idempotency_key="a-2",
                    scope_type="video_project",
                    operation="image",
                    provider="vod",
                    model="OG:image2_high",
                    units={"images": 1},
                    resolution="1K",
                    project_id=proj_a.id,
                )

            # Project B: unaffected by Project A
            await svc.reserve_sell(
                reservation_id=uuid4(),
                idempotency_key="b-1",
                scope_type="video_project",
                operation="image",
                provider="vod",
                model="OG:image2_high",
                units={"images": 1},
                resolution="1K",
                project_id=proj_b.id,
            )

            # Project C: reserve ¥0.20 -> release -> reserve ¥0.20 succeeds
            c_res = uuid4()
            await svc.reserve_sell(
                reservation_id=c_res,
                idempotency_key="c-1",
                scope_type="video_project",
                operation="image",
                provider="vod",
                model="OG:image2_high",
                units={"images": 1},
                resolution="1K",
                project_id=proj_c.id,
            )
            await svc.release(reservation_id=c_res, outcome="rejected_not_accepted", reason_code="TEST")
            await svc.reserve_sell(
                reservation_id=uuid4(),
                idempotency_key="c-2",
                scope_type="video_project",
                operation="image",
                provider="vod",
                model="OG:image2_high",
                units={"images": 1},
                resolution="1K",
                project_id=proj_c.id,
            )

            # Project D: reserve gpt-5.5 ~¥0.1752 -> settle tiny (~¥0.00073) -> reserve another ~¥0.1752 succeeds
            d_res = uuid4()
            await svc.reserve_sell(
                reservation_id=d_res,
                idempotency_key="d-1",
                scope_type="video_project",
                operation="text",
                provider="tokenhub",
                model="gpt-5.5",
                units={"prompt_tokens": 2000, "completion_tokens": 2500},
                project_id=proj_d.id,
            )
            await svc.settle(
                reservation_id=d_res,
                actual_units={"prompt_tokens": 10, "completion_tokens": 10},
            )
            await svc.reserve_sell(
                reservation_id=uuid4(),
                idempotency_key="d-2",
                scope_type="video_project",
                operation="text",
                provider="tokenhub",
                model="gpt-5.5",
                units={"prompt_tokens": 2000, "completion_tokens": 2500},
                project_id=proj_d.id,
            )


async def test_included_settle_post_hoc_breach_flags_and_reconciles_without_charging(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settlement pushing cumulative included cost over cap sets cost_cap_breach_post_hoc=True, credits=0, detected by reconciliation."""
    tid = uuid4()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    cap_reg = _registry_with_included_cap("0.15", version="sell-posthoc-cap")
    project = await _seed_tenant_and_project(
        factory, tenant_id=tid, sell_version="sell-posthoc-cap", title="Posthoc"
    )
    monkeypatch.setattr(
        "app.domain.billing.sell_price_card.get_default_sell_price_card_registry",
        lambda **_kw: cap_reg,
    )

    with tenant_scope(tid):
        async with factory() as s, s.begin():
            svc = PointsLedgerService(
                s,
                tenant_id=tid,
                sell_registry=cap_reg,
                sell_price_card_version="sell-posthoc-cap",
            )
            rid = uuid4()
            # Estimate: (1k*0.002 + 1k*0.008) * 7.30 = ¥0.073 <= ¥0.15
            await svc.reserve_sell(
                reservation_id=rid,
                idempotency_key="ph-1",
                scope_type="video_project",
                operation="text",
                provider="tokenhub",
                model="gpt-5.5",
                units={"prompt_tokens": 1000, "completion_tokens": 1000},
                project_id=project.id,
            )
            # Actual settle: (1k*0.002 + 4k*0.008) * 7.30 = ¥0.2482 > ¥0.15
            settled_pair = await svc.settle(
                reservation_id=rid,
                actual_units={"prompt_tokens": 1000, "completion_tokens": 4000},
            )
            assert settled_pair is not None
            settled_entry, settled_quote = settled_pair
            assert settled_entry.credits == 0
            assert settled_entry.entry_metadata.get("cost_cap_breach_post_hoc") is True
            assert settled_quote.cost_cap_breach_post_hoc is True
            assert settled_entry.entry_metadata.get("spec_key") == "text:included"
            assert settled_entry.estimated_cost_cny > Decimal("0.15")

            report = await PointsLedgerReconciliationService(s, tenant_id=tid).run()
            assert any(
                d.kind == "cost_cap_breach_post_hoc" and d.reservation_id == rid
                for d in report.discrepancies
            )


async def test_non_included_sell_and_cost_reserve_behavior_unchanged(
    db_session: AsyncSession,
) -> None:
    """Non-included sell (video) still enforces per-credit D-75 cap; cost reserve() charges credits normally."""
    tid = uuid4()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    project = await _seed_tenant_and_project(factory, tenant_id=tid, title="Unchanged")
    expensive_cost_card = parse_price_card(
        {
            "version": "expensive-cost-v1",
            "effective_from": "2026-12-01T00:00:00Z",
            "is_synthetic": True,
            "fx_usd_cny": "7.30",
            "max_variable_cost_per_credit_cny": "0.025",
            "target_cost_per_credit_cny": "0.020",
            "rules": [
                {
                    "operation": "video",
                    "model": "minimax-video-h3",
                    "resolution": "768P",
                    "currency": "CNY",
                    "unit": "second",
                    "unit_price": "1.000000",  # ¥1/s vs 25 credits * ¥0.025 = ¥0.625/s -> MUST reject!
                },
                {
                    "operation": "text",
                    "model": "fake-text",
                    "currency": "CNY",
                    "unit": "1k_tokens",
                    "input_unit_price": "0.002000",
                    "output_unit_price": "0.004000",
                },
            ],
        }
    )
    expensive_reg = PriceCardRegistry({"expensive-cost-v1": expensive_cost_card}, default_version="expensive-cost-v1")

    with tenant_scope(tid):
        async with factory() as s, s.begin():
            sell_svc = PointsLedgerService(
                s,
                tenant_id=tid,
                registry=expensive_reg,
                price_card_version="expensive-cost-v1",
                sell_price_card_version="sell-provisional-v1",
            )
            with pytest.raises(CostCapExceeded) as exc_info:
                await sell_svc.reserve_sell(
                    reservation_id=uuid4(),
                    idempotency_key="vid-over-cap",
                    scope_type="video_project",
                    operation="video",
                    provider="fake",
                    model="minimax-video-h3",
                    units={"seconds": 4},
                    resolution="768P",
                    project_id=project.id,
                )
            assert exc_info.value.code == "COST_CAP_EXCEEDED"

            # Non-sell reserve() charges credits normally
            cost_svc = PointsLedgerService(
                s,
                tenant_id=tid,
                registry=get_default_price_card_registry(),
            )
            entry, quote = await cost_svc.reserve(
                reservation_id=uuid4(),
                idempotency_key="cost-text-1",
                scope_type="video_project",
                operation="text",
                provider="fake",
                model="fake-text",
                units={"prompt_tokens": 1000, "completion_tokens": 1000},
                project_id=project.id,
            )
            assert entry.pricing_kind == "cost"
            assert entry.credits == quote.credits
            assert entry.credits > 0


async def test_concurrent_included_reserves_serialize_on_project_row_lock() -> None:
    """Multi-connection concurrency test: lock_tenant=False and journal callers both allow strictly 1 of 4."""
    conc_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    engine = create_async_engine(conc_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    cap_reg = _registry_with_included_cap("0.25", version="sell-conc-cap")
    try:
        proj_a = await _seed_tenant_and_project(factory, tenant_id=tid, sell_version="sell-conc-cap", title="Conc A")
        proj_b = await _seed_tenant_and_project(factory, tenant_id=tid, sell_version="sell-conc-cap", title="Conc B")

        # Case A: 4 concurrent direct reserve_sell(..., lock_tenant=False) -> strictly 1 ok, 3 COST_CAP_EXCEEDED
        barrier_a = asyncio.Barrier(4)

        async def _direct_worker(idx: int) -> str:
            await barrier_a.wait()
            with tenant_scope(tid):
                try:
                    async with factory() as s, s.begin():
                        svc = PointsLedgerService(
                            s,
                            tenant_id=tid,
                            sell_registry=cap_reg,
                            sell_price_card_version="sell-conc-cap",
                        )
                        await svc.reserve_sell(
                            reservation_id=uuid4(),
                            idempotency_key=f"conc-a-{idx}-{uuid4().hex[:6]}",
                            scope_type="video_project",
                            operation="image",
                            provider="vod",
                            model="OG:image2_high",
                            units={"images": 1},
                            resolution="1K",
                            project_id=proj_a.id,
                            lock_tenant=False,
                        )
                    return "ok"
                except CostCapExceeded as exc:
                    return exc.code

        results_a = await asyncio.gather(*(_direct_worker(i) for i in range(4)))
        assert results_a.count("ok") == 1, f"Expected 1 ok, got {results_a}"
        assert results_a.count("COST_CAP_EXCEEDED") == 3
        async with factory() as s:
            count_a = int(
                await s.scalar(
                    select(func.count(PointsLedgerEntryRecord.id)).where(
                        PointsLedgerEntryRecord.project_id == proj_a.id
                    )
                )
                or 0
            )
            assert count_a == 1

        # Case B: 4 concurrent journal reserve_text_submit -> strictly 1 ok, 3 COST_CAP_EXCEEDED
        barrier_b = asyncio.Barrier(4)

        async def _journal_worker(idx: int) -> str:
            await barrier_b.wait()
            with tenant_scope(tid):
                journal = DbVideoProjectStepJournal(
                    factory,
                    tenant_id=tid,
                    sell_price_card_registry=cap_reg,
                )
                try:
                    await journal.reserve_text_submit(
                        proj_b.id,
                        f"step_{idx}",
                        input_digest=f"{idx}" * 64,
                        idempotency_key=f"conc-b-{idx}-{uuid4().hex[:6]}",
                        provider="tokenhub",
                        model="gpt-5.5",
                        estimated_prompt_tokens=2000,
                        max_output_tokens=2500,
                        limits=BudgetLimits(max_credits=5000, max_text_calls=20),
                    )
                    return "ok"
                except JournalSubmitBlocked as exc:
                    return exc.code

        results_b = await asyncio.gather(*(_journal_worker(i) for i in range(4)))
        assert results_b.count("ok") == 1, f"Expected 1 ok, got {results_b}"
        assert results_b.count("COST_CAP_EXCEEDED") == 3
        async with factory() as s:
            count_b = int(
                await s.scalar(
                    select(func.count(PointsLedgerEntryRecord.id)).where(
                        PointsLedgerEntryRecord.project_id == proj_b.id
                    )
                )
                or 0
            )
            assert count_b == 1
    finally:
        await engine.dispose()


async def test_legacy_run_next_rate_limited_returns_429_retry_after_and_zero_side_effects(
    test_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B8 addendum: legacy /run-next exceeding high-cost rate limit returns 429 + Retry-After + STUDIO_RATE_LIMITED with zero side effects."""
    from collections.abc import AsyncIterator

    from pydantic import SecretStr

    from app.adapters.db.session import get_db_session
    from app.adapters.db.video_project_models import VideoProjectOutboxEventRecord
    from app.adapters.identity.rate_limiter import InMemoryProvisioningRateLimiter
    from app.api.routes import video_projects as video_project_routes
    from app.main import create_app
    from tests.helpers.local_oidc import LocalTestOidcIssuer
    from tests.helpers.rate_limit_clock import pin_studio_rate_limit_clock
    from tests.integration.api.conftest import (
        TEST_IDENTITY_HASH_KEY,
        TEST_RESOURCE_TICKET_SECRET,
        seed_bearer_identity,
    )

    pin_studio_rate_limit_clock(monkeypatch)

    tid = uuid4()
    billing_id = uuid4()
    sub = f"sub-rl-{tid.hex[:8]}"
    email = f"rl-{tid.hex[:8]}@example.test"
    issuer = LocalTestOidcIssuer()
    engine = create_async_engine(test_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    dispatched: list[UUID] = []

    def _recording_dispatch(_task_name: str, project_id: UUID) -> None:
        dispatched.append(project_id)

    monkeypatch.setattr(settings, "environment", "test")
    monkeypatch.setattr(settings, "break_glass_access_enabled", False)
    monkeypatch.setattr(settings, "sage_desktop_oidc_issuer", issuer.issuer)
    monkeypatch.setattr(settings, "sage_desktop_oidc_jwks_uri", issuer.jwks_uri)
    monkeypatch.setattr(settings, "sage_desktop_oidc_audience", issuer.audience)
    monkeypatch.setattr(settings, "sage_desktop_oidc_client_id", None)
    monkeypatch.setattr(settings, "sage_governance_write_transition_enabled", False)
    monkeypatch.setattr(settings, "identity_hash_key", SecretStr(TEST_IDENTITY_HASH_KEY))
    monkeypatch.setattr(settings, "resource_ticket_secret", SecretStr(TEST_RESOURCE_TICKET_SECRET))
    monkeypatch.setattr(settings, "studio_high_cost_rate_limit_per_minute", 1)
    monkeypatch.setattr(video_project_routes, "dispatch_video_project_step", _recording_dispatch)

    try:
        async with factory() as seed_session, seed_session.begin():
            await seed_bearer_identity(
                seed_session,
                tenant_id=tid,
                billing_account_id=billing_id,
                user_id=f"user-rl-{tid.hex[:8]}",
                issuer=issuer.issuer,
                subject=sub,
                email=email,
                role="owner",
                hash_key=TEST_IDENTITY_HASH_KEY.encode("utf-8"),
            )

        bearer_jwt = issuer.sign(sub=sub, email=email, email_verified=True)
        app = create_app()
        app.state.jwks_client = issuer.build_jwks_client()
        app.state.provisioning_rate_limiter = InMemoryProvisioningRateLimiter()

        async def _override_db() -> AsyncIterator[AsyncSession]:
            async with factory() as req_session:
                yield req_session

        app.dependency_overrides[get_db_session] = _override_db

        p1 = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="RL Project 1",
            brief={"prompt": "Bottle one"},
            fact_binding_mode=FactBindingMode.EXEMPT,
        )
        p2 = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="RL Project 2",
            brief={"prompt": "Bottle two"},
            fact_binding_mode=FactBindingMode.EXEMPT,
        )
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                repo = VideoProjectRepository(s, tenant_id=tid)
                await repo.add(p1)
                await repo.add(p2)

        headers = {
            "Authorization": f"Bearer {bearer_jwt}",
            "X-Billing-Account": str(billing_id),
        }
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as client:
            r1 = await client.post(f"/api/desktop/v1/video-projects/{p1.id}/run-next")
            assert r1.status_code == 202, r1.text
            assert p1.id in dispatched

            async with factory() as s:
                p2_before = await s.get(VideoProjectRecord, p2.id)
                assert p2_before is not None
                state_before = (
                    p2_before.status,
                    p2_before.current_step_index,
                    p2_before.revision,
                    p2_before.steps,
                )

            r2 = await client.post(f"/api/desktop/v1/video-projects/{p2.id}/run-next")
            assert r2.status_code == 429, r2.text
            retry_after = r2.headers.get("retry-after")
            assert retry_after is not None
            assert int(retry_after) >= 1
            body = r2.json()
            err = body.get("error") if isinstance(body.get("error"), dict) else body
            assert err.get("code") == "RATE_LIMITED", body
            assert err.get("reason_code") == "STUDIO_RATE_LIMITED", body

        # Zero side effects on project 2
        assert p2.id not in dispatched
        async with factory() as s:
            p2_after = await s.get(VideoProjectRecord, p2.id)
            assert p2_after is not None
            state_after = (
                p2_after.status,
                p2_after.current_step_index,
                p2_after.revision,
                p2_after.steps,
            )
            outbox_count = int(
                await s.scalar(
                    select(func.count(VideoProjectOutboxEventRecord.id)).where(
                        VideoProjectOutboxEventRecord.project_id == p2.id
                    )
                )
                or 0
            )
            ledger_count = int(
                await s.scalar(
                    select(func.count(PointsLedgerEntryRecord.id)).where(
                        PointsLedgerEntryRecord.project_id == p2.id
                    )
                )
                or 0
            )
            attempt_count = int(
                await s.scalar(
                    select(func.count(VideoProjectSubmitAttemptRecord.id)).where(
                        VideoProjectSubmitAttemptRecord.project_id == p2.id
                    )
                )
                or 0
            )

        assert state_after == state_before
        assert state_after[0] == "draft"
        assert state_after[3][0]["status"] == "pending"
        assert outbox_count == 0
        assert ledger_count == 0
        assert attempt_count == 0
    finally:
        await engine.dispose()
