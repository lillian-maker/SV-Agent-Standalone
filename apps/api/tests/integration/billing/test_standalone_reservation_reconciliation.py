"""Integration tests for B9 legacy fix #2: standalone reservation timeout reconciliation."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.points_ledger import PointsLedgerService
from app.application.points_reconciliation import (
    STANDALONE_RESERVATION_TIMEOUT_REASON,
    PointsLedgerReconciliationService,
    reconcile_timed_out_standalone_reservations,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.settings import settings


def _conc_db_url() -> str:
    return os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL") or os.environ["TEST_DATABASE_URL"]


async def _seed_tenant(factory: async_sessionmaker[AsyncSession], *, name: str) -> UUID:
    tid = uuid4()
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO tenants (id, kind, name, status) "
                "VALUES (:id, 'organization', :name, 'active')"
            ),
            {"id": tid, "name": name},
        )
        await s.execute(
            text(
                "INSERT INTO tenant_points_accounts "
                "(tenant_id, synthetic_credit_limit, updated_at) "
                "VALUES (:id, 1000, :now)"
            ),
            {"id": tid, "now": datetime.now(UTC)},
        )
    return tid


async def _seed_project(factory: async_sessionmaker[AsyncSession], tid: UUID) -> UUID:
    now = datetime.now(UTC)
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="W4F1 Reconcile Project",
        brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
        target_duration_seconds=15,
    )
    async with factory() as s, s.begin():
        with tenant_scope(tid):
            await VideoProjectRepository(s, tenant_id=tid).add(proj)
    return proj.id


async def _seed_job(factory: async_sessionmaker[AsyncSession], tid: UUID) -> UUID:
    job_id = uuid4()
    now = datetime.now(UTC)
    async with factory() as s, s.begin():
        await s.execute(
            text(
                "INSERT INTO jobs "
                "(id, tenant_id, job_type, idempotency_key, state, input_digest, attempt_count, created_at) "
                "VALUES (:id, :tid, 'script_generation', :idem, 'running', :dig, 1, :now)"
            ),
            {
                "id": job_id,
                "tid": tid,
                "idem": f"idem-{job_id.hex}",
                "dig": uuid4().hex * 2,
                "now": now,
            },
        )
    return job_id


async def test_translation_and_script_timeout_release_and_manual_cost_review() -> None:
    assert settings.standalone_reservation_timeout_seconds == 1800
    engine = create_async_engine(_conc_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, name="W4F1 Timeout")
        proj_id = await _seed_project(factory, tid)
        job_id = await _seed_job(factory, tid)
        now = datetime.now(UTC)
        aged_ts = now - timedelta(seconds=1805)
        fresh_ts = now - timedelta(seconds=100)

        r_tr_standalone = uuid4()
        r_tr_project = uuid4()
        r_tr_fresh = uuid4()
        r_script = uuid4()

        async with factory() as s, s.begin():
            with tenant_scope(tid):
                repo = PointsLedgerService(s, tenant_id=tid).repository
                await repo.append_entry(
                    entry_id=uuid4(),
                    reservation_id=r_tr_standalone,
                    idempotency_key=f"translation:old-s-{r_tr_standalone.hex[:8]}",
                    entry_type="reserve",
                    scope_type="standalone",
                    operation="translation",
                    provider="fake-translation",
                    model="fake-translation-v1",
                    price_card_version="synthetic-2026-12-v1",
                    pricing_mode="synthetic",
                    live_charge_applied=False,
                    credits=15,
                    estimated_cost_cny=Decimal("0.042000"),
                    cost_per_credit_cny=Decimal("0.002800"),
                    units={"prompt_tokens": 20, "completion_tokens": 20, "target_locale": "en-US"},
                    outcome="reserved",
                    step_key="b9_fact_translation",
                    pricing_kind="sell",
                    sell_price_card_version="sell-provisional-v3",
                    provisional=True,
                    created_at=aged_ts,
                )
                await repo.append_entry(
                    entry_id=uuid4(),
                    reservation_id=r_tr_project,
                    idempotency_key=f"translation:old-p-{r_tr_project.hex[:8]}",
                    entry_type="reserve",
                    scope_type="video_project",
                    project_id=proj_id,
                    operation="translation",
                    provider="fake-translation",
                    model="fake-translation-v1",
                    price_card_version="synthetic-2026-12-v1",
                    pricing_mode="synthetic",
                    live_charge_applied=False,
                    credits=15,
                    estimated_cost_cny=Decimal("0.031000"),
                    cost_per_credit_cny=Decimal("0.002067"),
                    units={"prompt_tokens": 15, "completion_tokens": 15, "target_locale": "en-US"},
                    outcome="reserved",
                    step_key="b9_fact_translation",
                    pricing_kind="sell",
                    sell_price_card_version="sell-provisional-v3",
                    provisional=True,
                    created_at=aged_ts,
                )
                await repo.append_entry(
                    entry_id=uuid4(),
                    reservation_id=r_tr_fresh,
                    idempotency_key=f"translation:fresh-{r_tr_fresh.hex[:8]}",
                    entry_type="reserve",
                    scope_type="standalone",
                    operation="translation",
                    provider="fake-translation",
                    model="fake-translation-v1",
                    price_card_version="synthetic-2026-12-v1",
                    pricing_mode="synthetic",
                    live_charge_applied=False,
                    credits=15,
                    estimated_cost_cny=Decimal("0.020000"),
                    cost_per_credit_cny=Decimal("0.001333"),
                    units={"prompt_tokens": 10, "completion_tokens": 10, "target_locale": "en-US"},
                    outcome="reserved",
                    step_key="b9_fact_translation",
                    pricing_kind="sell",
                    sell_price_card_version="sell-provisional-v3",
                    provisional=True,
                    created_at=fresh_ts,
                )
                await repo.append_entry(
                    entry_id=uuid4(),
                    reservation_id=r_script,
                    idempotency_key=f"script_gen:{r_script.hex[:12]}",
                    entry_type="reserve",
                    scope_type="script_generation",
                    job_id=job_id,
                    operation="text",
                    provider="openai_compatible",
                    model="gpt-4o-mini",
                    price_card_version="synthetic-2026-12-v1",
                    pricing_mode="synthetic",
                    live_charge_applied=False,
                    credits=8,
                    estimated_cost_cny=Decimal("0.095000"),
                    cost_per_credit_cny=Decimal("0.011875"),
                    units={"prompt_tokens": 500, "completion_tokens": 1000},
                    outcome="reserved",
                    step_key="script.generate",
                    created_at=aged_ts,
                )

        res1 = await reconcile_timed_out_standalone_reservations(factory, now=now)
        assert res1.released_count == 3
        assert set(res1.released_reservation_ids) == {r_tr_standalone, r_tr_project, r_script}
        assert res1.estimated_cost_cny_total == Decimal("0.168000")

        # Idempotent on repeat run.
        res2 = await reconcile_timed_out_standalone_reservations(factory, now=now)
        assert res2.released_count == 0
        assert res2.released_reservation_ids == ()

        async with factory() as s:
            with tenant_scope(tid):
                for rid, expected_credits, expected_cost in (
                    (r_tr_standalone, 15, Decimal("0.042000")),
                    (r_tr_project, 15, Decimal("0.031000")),
                    (r_script, 8, Decimal("0.095000")),
                ):
                    rel = await s.scalar(
                        select(PointsLedgerEntryRecord).where(
                            PointsLedgerEntryRecord.tenant_id == tid,
                            PointsLedgerEntryRecord.reservation_id == rid,
                            PointsLedgerEntryRecord.entry_type == "release",
                        )
                    )
                    assert rel is not None
                    assert rel.credits == expected_credits
                    assert rel.estimated_cost_cny == expected_cost
                    assert rel.outcome == "failed_after_accept"
                    assert rel.reason_code == STANDALONE_RESERVATION_TIMEOUT_REASON
                    assert rel.entry_metadata.get("manual_cost_review_required") is True
                    assert rel.entry_metadata.get("cost_review_status") == "pending_manual_review"

                fresh_term = await s.scalar(
                    select(PointsLedgerEntryRecord).where(
                        PointsLedgerEntryRecord.tenant_id == tid,
                        PointsLedgerEntryRecord.reservation_id == r_tr_fresh,
                        PointsLedgerEntryRecord.entry_type.in_(("settle", "release")),
                    )
                )
                assert fresh_term is None

                # Balance only holds the fresh 15 credits; the 3 timed-out reserves were restored.
                bal = await PointsLedgerService(s, tenant_id=tid).repository.get_tenant_balance_breakdown(
                    default_limit=1000
                )
                assert bal.reserved_credits == 15
                assert bal.available_credits == 985

                report = await PointsLedgerReconciliationService(s, tenant_id=tid).run(now=now)
                flagged_manual = {
                    d.reservation_id
                    for d in report.discrepancies
                    if d.metadata.get("manual_cost_review_required") is True
                }
                assert {r_tr_standalone, r_tr_project, r_script}.issubset(flagged_manual)
                assert r_tr_fresh not in flagged_manual
    finally:
        await engine.dispose()


async def test_non_target_reservation_types_are_untouched() -> None:
    engine = create_async_engine(_conc_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, name="W4F1 Untouched")
        proj_id = await _seed_project(factory, tid)
        now = datetime.now(UTC)
        aged_ts = now - timedelta(hours=3)
        r_tts = uuid4()
        r_reframe = uuid4()

        async with factory() as s, s.begin():
            with tenant_scope(tid):
                repo = PointsLedgerService(s, tenant_id=tid).repository
                await repo.append_entry(
                    entry_id=uuid4(),
                    reservation_id=r_tts,
                    idempotency_key=f"tts-keep-{r_tts.hex[:8]}",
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
                    created_at=aged_ts,
                )
                await repo.append_entry(
                    entry_id=uuid4(),
                    reservation_id=r_reframe,
                    idempotency_key=f"reframe-keep-{r_reframe.hex[:8]}",
                    entry_type="reserve",
                    scope_type="video_project",
                    project_id=proj_id,
                    operation="aspect_reframe",
                    provider="local_ffmpeg",
                    model="ffmpeg-crop-reframe-v1",
                    price_card_version="synthetic-2026-12-v1",
                    pricing_mode="synthetic",
                    live_charge_applied=False,
                    credits=10,
                    estimated_cost_cny=Decimal("0.000000"),
                    cost_per_credit_cny=Decimal("0.000000"),
                    units={"exports": 1},
                    outcome="reserved",
                    pricing_kind="sell",
                    sell_price_card_version="sell-provisional-v2",
                    provisional=True,
                    created_at=aged_ts,
                )

        res = await reconcile_timed_out_standalone_reservations(factory, now=now)
        assert res.released_count == 0
        assert r_tts not in res.released_reservation_ids
        assert r_reframe not in res.released_reservation_ids
    finally:
        await engine.dispose()


async def test_concurrent_reconciler_release_vs_late_settle_single_winner() -> None:
    engine = create_async_engine(_conc_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = await _seed_tenant(factory, name="W4F1 Race")
        job_id = await _seed_job(factory, tid)
        now = datetime.now(UTC)
        aged_ts = now - timedelta(seconds=2000)

        for kind in ("translation", "script_generation"):
            rid = uuid4()
            async with factory() as s, s.begin():
                with tenant_scope(tid):
                    repo = PointsLedgerService(s, tenant_id=tid).repository
                    if kind == "translation":
                        await repo.append_entry(
                            entry_id=uuid4(),
                            reservation_id=rid,
                            idempotency_key=f"translation:race-{rid.hex[:12]}",
                            entry_type="reserve",
                            scope_type="standalone",
                            operation="translation",
                            provider="fake-translation",
                            model="fake-translation-v1",
                            price_card_version="synthetic-2026-12-v1",
                            pricing_mode="synthetic",
                            live_charge_applied=False,
                            credits=15,
                            estimated_cost_cny=Decimal("0.050000"),
                            cost_per_credit_cny=Decimal("0.003333"),
                            units={
                                "prompt_tokens": 20,
                                "completion_tokens": 20,
                                "target_locale": "en-US",
                            },
                            outcome="reserved",
                            step_key="b9_fact_translation",
                            pricing_kind="sell",
                            sell_price_card_version="sell-provisional-v3",
                            provisional=True,
                            created_at=aged_ts,
                        )
                    else:
                        await repo.append_entry(
                            entry_id=uuid4(),
                            reservation_id=rid,
                            idempotency_key=f"script_gen:race-{rid.hex[:12]}",
                            entry_type="reserve",
                            scope_type="script_generation",
                            job_id=job_id,
                            operation="text",
                            provider="openai_compatible",
                            model="gpt-4o-mini",
                            price_card_version="synthetic-2026-12-v1",
                            pricing_mode="synthetic",
                            live_charge_applied=False,
                            credits=8,
                            estimated_cost_cny=Decimal("0.090000"),
                            cost_per_credit_cny=Decimal("0.011250"),
                            units={"prompt_tokens": 300, "completion_tokens": 600},
                            outcome="reserved",
                            step_key="script.generate",
                            created_at=aged_ts,
                        )

            async def _late_settle(reservation_id: UUID):
                async with factory() as s, s.begin():
                    with tenant_scope(tid):
                        return await PointsLedgerService(
                            s,
                            tenant_id=tid,
                            sell_price_card_version="sell-provisional-v3",
                        ).settle(reservation_id=reservation_id, outcome="succeeded")

            async def _reconcile():
                return await reconcile_timed_out_standalone_reservations(factory, now=now)

            outcomes = await asyncio.gather(_late_settle(rid), _reconcile(), return_exceptions=True)
            errors = [o for o in outcomes if isinstance(o, BaseException)]
            assert errors == [], f"Unexpected errors in {kind} race: {errors}"

            async with factory() as s:
                terminals = list(
                    (
                        await s.scalars(
                            select(PointsLedgerEntryRecord).where(
                                PointsLedgerEntryRecord.tenant_id == tid,
                                PointsLedgerEntryRecord.reservation_id == rid,
                                PointsLedgerEntryRecord.entry_type.in_(("settle", "release")),
                            )
                        )
                    ).all()
                )
            assert len(terminals) == 1, f"{kind}: expected exactly 1 terminal row, got {terminals}"
            assert terminals[0].entry_type in {"settle", "release"}

            # Deterministic lock serialization check: hold lock in settle tx while reconciler runs.
            rid_locked = uuid4()
            async with factory() as s, s.begin():
                with tenant_scope(tid):
                    await PointsLedgerService(s, tenant_id=tid).repository.append_entry(
                        entry_id=uuid4(),
                        reservation_id=rid_locked,
                        idempotency_key=f"translation:lock-{rid_locked.hex[:12]}",
                        entry_type="reserve",
                        scope_type="standalone",
                        operation="translation",
                        provider="fake-translation",
                        model="fake-translation-v1",
                        price_card_version="synthetic-2026-12-v1",
                        pricing_mode="synthetic",
                        live_charge_applied=False,
                        credits=15,
                        estimated_cost_cny=Decimal("0.050000"),
                        cost_per_credit_cny=Decimal("0.003333"),
                        units={
                            "prompt_tokens": 20,
                            "completion_tokens": 20,
                            "target_locale": "en-US",
                        },
                        outcome="reserved",
                        step_key="b9_fact_translation",
                        pricing_kind="sell",
                        sell_price_card_version="sell-provisional-v3",
                        provisional=True,
                        created_at=aged_ts,
                    )

            settle_acquired = asyncio.Event()
            allow_commit = asyncio.Event()

            async def _held_settle(
                target_rid: UUID = rid_locked,
                acquired_ev: asyncio.Event = settle_acquired,
                commit_ev: asyncio.Event = allow_commit,
            ):
                async with factory() as s, s.begin():
                    with tenant_scope(tid):
                        res = await PointsLedgerService(
                            s,
                            tenant_id=tid,
                            sell_price_card_version="sell-provisional-v3",
                        ).settle(reservation_id=target_rid, outcome="succeeded")
                        acquired_ev.set()
                        await commit_ev.wait()
                        return res

            t_settle = asyncio.create_task(_held_settle())
            await asyncio.wait_for(settle_acquired.wait(), timeout=5.0)
            t_rec = asyncio.create_task(reconcile_timed_out_standalone_reservations(factory, now=now))
            await asyncio.sleep(0.1)
            allow_commit.set()
            res_settle, res_rec = await asyncio.wait_for(
                asyncio.gather(t_settle, t_rec), timeout=5.0
            )
            assert res_settle is not None
            assert res_rec.released_count == 0
            assert rid_locked not in res_rec.released_reservation_ids
    finally:
        await engine.dispose()
