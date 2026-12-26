"""Real PostgreSQL 17 integration tests for M3-1 points ledger, concurrency, reconciliation, and isolation."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.models import JobRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.providers.deterministic import DeterministicScriptProvider
from app.application.points_ledger import PointsLedgerService
from app.application.points_reconciliation import PointsLedgerReconciliationService
from app.application.script_ledger_provider import LedgerGuardedScriptProvider
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_project_reconciliation import (
    ReconciliationCommand,
    VideoProjectReconciliationService,
)
from app.domain.jobs.entities import JobState, JobType
from app.domain.scripts.models import ScriptDraft
from app.domain.scripts.patterns import compile_pattern
from app.domain.video.budget import BudgetLimits
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.ports.script_provider import ScriptGenerationRequest, SupportedFact
from app.ports.video_project_journal import JournalSubmitBlocked
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


async def _create_project(
    factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID = SYNTHETIC_TEST_TENANT_ID,
    title: str = "Ledger test project",
) -> VideoProject:
    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title=title,
        brief={"prompt": "A bottle on a counter"},
        fact_binding_mode=FactBindingMode.EXEMPT,
        now=datetime.now(UTC),
    )
    with tenant_scope(tenant_id):
        async with factory() as session, session.begin():
            await VideoProjectRepository(session, tenant_id=tenant_id).add(project)
    return project


async def _seed_tenant(factory: async_sessionmaker[AsyncSession], tenant_id: UUID) -> None:
    async with factory() as session, session.begin():
        await session.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'personal', :name, 'active') "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"id": tenant_id, "name": f"Tenant {str(tenant_id)[:8]}"},
        )


async def test_concurrent_race_for_last_tenant_credit_allows_at_most_one() -> None:
    """Negative concurrency test: 10 workers across separate projects compete for 1 final slot."""
    concurrency_database_url = os.environ["SV_CONCURRENCY_TEST_DATABASE_URL"]
    engine = create_async_engine(concurrency_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tenant_id = uuid4()
    try:
        await _seed_tenant(factory, tenant_id)
        projects = [await _create_project(factory, tenant_id=tenant_id) for _ in range(10)]
        # pixverse-video-c1 540p 5s costs exactly 60 synthetic credits -> only 1 succeeds!
        with tenant_scope(tenant_id):
            async with factory() as session, session.begin():
                await PointsLedgerRepository(
                    session, tenant_id=tenant_id
                ).set_tenant_synthetic_credit_limit(60)

        barrier = asyncio.Barrier(10)

        async def _attempt(proj: VideoProject) -> str:
            await barrier.wait()
            with tenant_scope(tenant_id):
                journal = DbVideoProjectStepJournal(factory, tenant_id=tenant_id)
                try:
                    await journal.reserve_video_submit(
                        proj.id,
                        "seedance_clips",
                        input_digest=uuid4().hex + uuid4().hex,
                        idempotency_key=f"idem-{proj.id.hex[:16]}",
                        provider="fake",
                        model="pixverse-video-c1",
                        duration_seconds=5.0,
                        resolution="540p",
                        limits=BudgetLimits(max_credits=500),
                    )
                    return "ok"
                except JournalSubmitBlocked as exc:
                    return exc.code

        results = await asyncio.gather(*(_attempt(p) for p in projects))
        assert results.count("ok") == 1, f"Expected exactly 1 success, got {results}"
        assert results.count("BUDGET_CREDITS_LIMIT") == 9
    finally:
        await engine.dispose()


async def test_four_call_types_unknown_reconcile_confirm_charged_and_over_1000_events(
    test_database_url: str,
) -> None:
    engine = create_async_engine(test_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tenant_id = uuid4()
    try:
        await _seed_tenant(factory, tenant_id)
        project = await _create_project(factory, tenant_id=tenant_id, title="4 ops project")
        journal = DbVideoProjectStepJournal(factory, tenant_id=tenant_id)
        limits = BudgetLimits(max_credits=10000, max_paid_submits=20, max_text_calls=20)

        with tenant_scope(tenant_id):
            # 1. Text: reserve -> succeed (settle)
            r_text = await journal.reserve_text_submit(
                project.id,
                "fast_draft",
                input_digest="1" * 64,
                idempotency_key="txt-1",
                provider="tokenhub",
                model="deepseek-v4-flash",
                estimated_prompt_tokens=200,
                max_output_tokens=500,
                limits=limits,
            )
            assert r_text.attempt_id is not None
            await journal.mark_submit_succeeded(
                r_text.attempt_id,
                actual_units={"prompt_tokens": 200, "completion_tokens": 300},
            )

            # 2. Image: reserve -> rejected pre-acceptance (release + refund paid_submits)
            r_img_rej = await journal.reserve_image_submit(
                project.id,
                "keyframe_images",
                input_digest="2" * 64,
                idempotency_key="img-rej",
                provider="fake-image",
                model="OG:image2_high",
                image_count=1,
                resolution="1K",
                limits=limits,
            )
            assert r_img_rej.attempt_id is not None
            await journal.mark_submit_rejected(
                r_img_rej.attempt_id,
                project_id=project.id,
                step_key="keyframe_images",
                operation="image",
                error_code="IMAGE_INPUT_UNSUPPORTED",
                error_detail="bad prompt",
            )

            # 3. Video: reserve -> accepted -> post-accept terminal failure (release credits ONLY)
            r_vid = await journal.reserve_video_submit(
                project.id,
                "seedance_clips",
                input_digest="3" * 64,
                idempotency_key="vid-fail",
                provider="fake",
                model="pixverse-video-c1",
                duration_seconds=5.0,
                resolution="540p",
                limits=limits,
            )
            assert r_vid.attempt_id is not None
            await journal.mark_submit_accepted(r_vid.attempt_id, external_task_id="task-fail-1")
            await journal.mark_submit_failed_after_accept(
                r_vid.attempt_id,
                error_code="VIDEO_RENDER_FAILED",
                error_detail="render failed",
                settle_instead_of_release=False,
            )

            # 4. TTS: reserve -> unknown -> manual confirm_charged (Q4=A -> settle)
            r_tts = await journal.reserve_tts_submit(
                project.id,
                "tts_audio",
                input_digest="4" * 64,
                idempotency_key="tts-unk",
                provider="tencent_mps",
                model="tts-l1-v3",
                tts_characters=200,
                limits=limits,
            )
            assert r_tts.attempt_id is not None
            await journal.mark_submit_unreconciled(
                r_tts.attempt_id,
                error_code="TTS_SUBMIT_UNRECONCILED",
                error_detail="timeout",
            )

            async with factory() as session:
                mid_summary = await PointsLedgerRepository(
                    session, tenant_id=tenant_id
                ).get_project_summary(project.id)
                assert mid_summary.credits_reserved_active > 0  # TTS still reserved!

            async with factory() as session, session.begin():
                rec, _replayed = await VideoProjectReconciliationService(session).reconcile(
                    project.id,
                    ReconciliationCommand(
                        attempt_id=r_tts.attempt_id,
                        resolution="confirm_charged",
                        operator="ops-reviewer",
                        evidence="Confirmed on provider billing console",
                        idempotency_key="rec-tts-charged-1",
                    ),
                )
                assert rec.resolution == "confirm_charged"

            async with factory() as session:
                final_summary = await PointsLedgerRepository(
                    session, tenant_id=tenant_id
                ).get_project_summary(project.id)
                assert final_summary.credits_reserved_active == 0
                assert final_summary.credits_settled > 0
                assert final_summary.credits_released > 0
                assert final_summary.is_legacy_unpriced is False

            # paid_submits should be 2 (video post-accept failure NOT refunded + TTS charged;
            # image pre-acceptance rejection WAS refunded).
            usage_after = await journal.usage(project.id)
            assert usage_after.paid_submits == 2
            assert usage_after.text_calls == 1

            # 5. Over 1,000 events consistency check.
            async with factory() as session, session.begin():
                repo = VideoProjectRepository(session, tenant_id=tenant_id)
                for _i in range(1050):
                    await repo.append_event(
                        project.id,
                        "video.project.provider_completed",
                        {"operation": "image", "status": "failed", "units": {"images": 1}},
                    )
                # Plus 1 real succeeded image event at the very tail (>1000th event!).
                await repo.append_event(
                    project.id,
                    "video.project.provider_completed",
                    {"operation": "image", "status": "succeeded", "units": {"images": 3}},
                )
            usage_1051 = await journal.usage(project.id)
            assert usage_1051.images == 3
    finally:
        await engine.dispose()


async def test_script_generation_worker_ledger_and_daily_reconciliation(
    test_database_url: str,
) -> None:
    engine = create_async_engine(test_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tenant_id = uuid4()
    job_id = uuid4()
    try:
        await _seed_tenant(factory, tenant_id)
        with tenant_scope(tenant_id):
            async with factory() as session, session.begin():
                session.add(
                    JobRecord(
                        id=job_id,
                        tenant_id=tenant_id,
                        job_type=JobType.SCRIPT_GENERATION.value,
                        state=JobState.QUEUED.value,
                        idempotency_key=f"script-{job_id.hex[:12]}",
                        input_digest="a" * 64,
                        attempt_count=0,
                    )
                )

            class _FakeScriptProvider:
                def __init__(self) -> None:
                    self.last_usage = {"prompt_tokens": 100, "completion_tokens": 200}

                async def generate(self, req: ScriptGenerationRequest) -> ScriptDraft:
                    return await DeterministicScriptProvider().generate(req)

            pattern = compile_pattern(
                "problem_solution",
                duration_seconds=15,
                language="en",
                audience_profile_key="general",
            )
            guarded = LedgerGuardedScriptProvider(
                session_factory=factory,
                job_id=job_id,
                provider=_FakeScriptProvider(),
                model="deepseek-v4-flash",
            )
            await guarded.generate(
                ScriptGenerationRequest(
                    snapshot_id=uuid4(),
                    title="Bottle",
                    facts=[SupportedFact(id=uuid4(), claim="Compact bottle", claim_type="spec")],
                    target_duration_seconds=15,
                    language="en",
                    audience="general",
                    pattern_definition=pattern,
                )
            )

            # Also seed an aged dangling reservation to verify daily reconciliation detects it.
            dangling_res = uuid4()
            async with factory() as session, session.begin():
                await PointsLedgerService(session, tenant_id=tenant_id).repository.append_entry(
                    entry_id=uuid4(),
                    reservation_id=dangling_res,
                    idempotency_key=f"dangling-{dangling_res.hex[:8]}",
                    entry_type="reserve",
                    scope_type="standalone",
                    operation="tts",
                    provider="tencent_mps",
                    model="tts-l1-v3",
                    price_card_version="synthetic-2026-12-v1",
                    pricing_mode="synthetic",
                    live_charge_applied=False,
                    credits=5,
                    estimated_cost_cny=Decimal("0.100000"),
                    cost_per_credit_cny=Decimal("0.020000"),
                    units={"characters": 500},
                    outcome="reserved",
                    created_at=datetime.now(UTC) - timedelta(hours=3),
                )

            async with factory() as session:
                report = await PointsLedgerReconciliationService(
                    session, tenant_id=tenant_id
                ).run()
                assert report.ok is False
                assert any(
                    d.kind == "dangling_reservation" and d.reservation_id == dangling_res
                    for d in report.discrepancies
                )
    finally:
        await engine.dispose()
