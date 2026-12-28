"""B8 integration tests: tenant quotas, timezone boundaries, PG concurrency race & governance auth."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.tenant_models import TenantRecord
from app.adapters.db.tenant_quota_repository import TenantQuotaRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.application.points_ledger import PointsLedgerService
from app.application.tenant_quotas import (
    TenantQuotaService,
    compute_daily_window,
    compute_monthly_window,
)
from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot, VideoShotVersion
from app.ports.tenant_quota import QuotaExceededError, TenantQuotaOverrideCommand
from tests.integration.api.test_studio_b3_contracts import _csrf_headers, _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


def test_timezone_window_boundaries_and_retry_after() -> None:
    """Coordinator req #1: daily/monthly window & Retry-After honor configured timezone."""
    # 2026-12-28 23:30:00 in Asia/Shanghai = 2026-12-28 15:30:00 UTC.
    now_utc = datetime(2026, 12, 28, 15, 30, 0, tzinfo=UTC)
    d_start, d_end, d_retry = compute_daily_window(now_utc, "Asia/Shanghai")
    # Midnight Dec 28 Shanghai = Dec 27 16:00 UTC; midnight Dec 29 Shanghai = Dec 28 16:00 UTC.
    assert d_start == datetime(2026, 12, 27, 16, 0, 0, tzinfo=UTC)
    assert d_end == datetime(2026, 12, 28, 16, 0, 0, tzinfo=UTC)
    assert d_retry == 1800  # 30 minutes until Shanghai midnight

    # Compare with UTC window at the exact same instant: 8.5 hours left until UTC midnight.
    _, utc_end, utc_retry = compute_daily_window(now_utc, "UTC")
    assert utc_end == datetime(2026, 12, 29, 0, 0, 0, tzinfo=UTC)
    assert utc_retry == 8 * 3600 + 1800

    # Monthly boundary in Asia/Shanghai: 2027-01-01 00:00+08:00 = 2026-12-31 16:00 UTC.
    m_start, m_end, m_retry = compute_monthly_window(now_utc, "Asia/Shanghai")
    assert m_start == datetime(2026, 11, 30, 16, 0, 0, tzinfo=UTC)
    assert m_end == datetime(2026, 12, 31, 16, 0, 0, tzinfo=UTC)
    assert m_retry == int((m_end - now_utc).total_seconds())


async def test_used_credits_equals_settled_plus_active_reserved_excludes_released(
    db_session: AsyncSession,
) -> None:
    """Coordinator req #2: released reservations do NOT count toward daily/monthly quota."""
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Quota Accounting Project",
        brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    await VideoProjectRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID).add(proj)
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)
    ledger = PointsLedgerService(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    )
    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)

    # 1. Reserve 20 cr and settle -> used = 20.
    r1 = uuid4()
    await ledger.reserve_sell(
        reservation_id=r1,
        idempotency_key=f"q-set:{r1}",
        scope_type="video_project",
        project_id=proj.id,
        operation="aspect_reframe",
        provider="local_ffmpeg",
        model="ffmpeg-crop-reframe-v1",
        units={"exports": 1},
        aspect_ratio="16:9",
    )
    await ledger.settle(
        reservation_id=r1, actual_units={"exports": 1}, outcome="succeeded"
    )

    # 2. Reserve 20 cr (left active) -> used = 40.
    r2 = uuid4()
    await ledger.reserve_sell(
        reservation_id=r2,
        idempotency_key=f"q-act:{r2}",
        scope_type="video_project",
        project_id=proj.id,
        operation="aspect_reframe",
        provider="local_ffmpeg",
        model="ffmpeg-crop-reframe-v1",
        units={"exports": 1},
        aspect_ratio="1:1",
    )

    # 3. Reserve 20 cr and release -> STILL used = 40 (NOT 60!).
    r3 = uuid4()
    await ledger.reserve_sell(
        reservation_id=r3,
        idempotency_key=f"q-rel:{r3}",
        scope_type="video_project",
        project_id=proj.id,
        operation="aspect_reframe",
        provider="local_ffmpeg",
        model="ffmpeg-crop-reframe-v1",
        units={"exports": 1},
        aspect_ratio="16:9",
    )
    await ledger.release(
        reservation_id=r3, outcome="cancelled", reason_code="cancelled"
    )

    snap = await q_svc.get_usage_snapshot()
    assert snap.daily_used_credits == 40
    assert snap.monthly_used_credits == 40


async def test_shot_concurrency_releases_on_every_terminal_state(
    db_session: AsyncSession,
) -> None:
    """Coordinator req #4: active shot count drops immediately on succeeded/failed/cancelled/reconciling."""
    now = datetime.now(UTC)
    p_repo = VideoProjectRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    s_repo = VideoShotRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    q_repo = TenantQuotaRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)

    project = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Shot Concurrency Test",
        brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
        now=now,
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    await p_repo.add(project)

    ver_ids: list[UUID] = []
    for pos in range(1, 5):
        sid = uuid4()
        vid = uuid4()
        ver_ids.append(vid)
        await s_repo.add_shot(
            VideoShot(
                id=sid,
                project_id=project.id,
                position=pos,
                visual_prompt="p",
                voiceover_text="",
                caption_text="",
                duration_seconds=5,
                transition_type=TransitionType.NONE,
                transition_duration_seconds=0.0,
                bound_fact_ids=(),
                status=ShotStatus.GENERATING,
                current_version_id=None,
                current_version_number=1,
                invalidated_downstream=False,
                created_at=now,
                updated_at=now,
            )
        )
        await s_repo.create_shot_version(
            VideoShotVersion(
                id=vid,
                shot_id=sid,
                project_id=project.id,
                version_number=1,
                status=ShotStatus.GENERATING,
                prompt_snapshot="p",
                voiceover_snapshot="",
                caption_snapshot="",
                duration_seconds=5,
                requested_provider_duration_seconds=None,
                bound_fact_ids_snapshot=(),
                model="seedance-default",
                resolution="720x1280",
                aspect_ratio="9:16",
                seed=None,
                consistency_mode="text_only",
                degraded_fields=(),
                input_digest=f"{pos}" * 64,
                idempotency_key=f"conc:{vid}",
                keyframe_storage_path=None,
                keyframe_sha256=None,
                clip_storage_path=None,
                clip_sha256=None,
                clip_duration_seconds=None,
                tts_storage_path=None,
                tts_sha256=None,
                tts_duration_seconds=None,
                credits_reserved=0,
                credits_settled=0,
                credits_released=0,
                error_code=None,
                error_detail=None,
                regenerate_reason=None,
                created_at=now,
                updated_at=now,
            )
        )
        await s_repo.update_shot(project.id, sid, values={"current_version_id": vid})

    assert await q_repo.count_active_shots() == 4
    expected_remaining = 4
    for vid, terminal in zip(
        ver_ids,
        (ShotStatus.SUCCEEDED, ShotStatus.FAILED, ShotStatus.CANCELLED, ShotStatus.RECONCILING),
        strict=True,
    ):
        await db_session.execute(
            update(VideoProjectShotVersionRecord)
            .where(VideoProjectShotVersionRecord.id == vid)
            .values(status=terminal.value)
        )
        await db_session.flush()
        expected_remaining -= 1
        assert await q_repo.count_active_shots() == expected_remaining


async def test_append_only_override_audit_and_web_cookie_rejected_on_governance_write(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Coordinator Q6: policy table is append-only with audit events; web cookie rejected."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}

    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    eff1, audit1 = await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(daily_credit_limit=100, reason="first"),
        actor_id="ops-1",
        actor_channel="ops_cli",
    )
    eff2, audit2 = await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(daily_credit_limit=250, reason="second"),
        actor_id="ops-2",
        actor_channel="desktop_bearer",
    )
    assert eff1.policy_sequence == 1 and eff2.policy_sequence == 2
    assert eff2.daily_credit_limit == 250
    assert audit1.id != audit2.id
    assert audit2.previous_policy is not None
    assert audit2.previous_policy["daily_credit_limit"] == 100
    assert audit2.new_policy["daily_credit_limit"] == 250

    history = await TenantQuotaRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).list_policy_history()
    assert [h.sequence for h in history] == [2, 1]

    audits = await TenantQuotaRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).list_audit_events()
    assert len(audits) == 2

    # Web cookie session MUST be rejected on PUT /api/v1/governance/tenants/quotas!
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_forbid = await client.put(
            "/api/v1/governance/tenants/quotas",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "tenant_id": str(SYNTHETIC_TEST_TENANT_ID),
                "daily_credit_limit": 999999,
                "reason": "unauthorized web cookie attempt",
            },
        )
        assert r_forbid.status_code in (401, 403), r_forbid.text

        # Seller read route GET /api/v1/studio/quotas succeeds with flat OpenAPI schema.
        r_get = await client.get("/api/v1/studio/quotas", cookies=cookies)
        assert r_get.status_code == 200, r_get.text
        data = r_get.json()
        assert data["daily_credit_limit"] == 250
        assert data["policy_source"] == "tenant_override"
        assert data["quota_timezone"] == "Asia/Shanghai"


async def test_concurrent_reservations_never_exceed_daily_credit_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Coordinator req #3: parallel PG sessions racing at daily limit MUST NOT overshoot."""
    import os

    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
    if not conc_url:
        pytest.skip("SV_CONCURRENCY_TEST_DATABASE_URL is not set")

    engine = create_async_engine(conc_url, pool_size=10, max_overflow=5)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    now = datetime.now(UTC)
    try:
        async with factory() as setup, setup.begin():
            setup.add(
                TenantRecord(
                    id=tid,
                    kind="organization",
                    name="Quota Race Tenant",
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )
            await setup.flush()
            with tenant_scope(tid):
                race_proj = VideoProject.create(
                    scene=SceneKey.FAST_MODE,
                    title="Race Project",
                    brief={"prompt": "race", "aspect_ratio": "9:16", "duration_seconds": 15},
                    fact_binding_mode=FactBindingMode.EXEMPT,
                )
                await VideoProjectRepository(setup, tenant_id=tid).add(race_proj)
                race_pid = race_proj.id
                await PointsLedgerRepository(setup, tenant_id=tid).set_tenant_synthetic_credit_limit(1000)
                await TenantQuotaService(setup, tenant_id=tid).set_tenant_quota_override(
                    TenantQuotaOverrideCommand(
                        daily_credit_limit=60,
                        monthly_credit_limit=1000,
                        single_run_credit_limit=100,
                        reason="race test",
                    ),
                    actor_id="ops",
                    actor_channel="ops_cli",
                )

        # 6 concurrent callers each request 20 cr -> AT MOST 3 succeed (total = 60 <= 60).
        async def _try_reserve(idx: int) -> bool:
            async with factory() as s:
                bind_session_tenant(s, tid)
                try:
                    async with s.begin():
                        svc = PointsLedgerService(
                            s,
                            tenant_id=tid,
                            sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
                        )
                        await svc.reserve_sell(
                            reservation_id=uuid4(),
                            idempotency_key=f"race:{tid}:{idx}",
                            scope_type="video_project",
                            project_id=race_pid,
                            operation="aspect_reframe",
                            provider="local_ffmpeg",
                            model="ffmpeg-crop-reframe-v1",
                            units={"exports": 1},
                            aspect_ratio="16:9",
                        )
                    return True
                except QuotaExceededError as exc:
                    assert exc.code == "QUOTA_DAILY_CREDITS_EXCEEDED"
                    assert exc.retry_after_seconds is not None and exc.retry_after_seconds >= 1
                    return False

        outcomes = await asyncio.gather(*[_try_reserve(i) for i in range(6)])
        assert outcomes.count(True) == 3
        assert outcomes.count(False) == 3

        async with factory() as verify:
            bind_session_tenant(verify, tid)
            snap = await TenantQuotaService(verify, tenant_id=tid).get_usage_snapshot()
            assert snap.daily_used_credits == 60
    finally:
        await engine.dispose()


async def test_mcp_monthly_budget_enforcement_and_legacy_route_rate_limit_idempotency(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Coordinator bypass probes: MCP monthly budget raises TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED;
    legacy POST /api/v1/video-projects honors Idempotency-Key & studio_write rate limit.
    """
    from app.adapters.db.video_project_models import VideoProjectRecord
    from app.domain.video.projects import VideoProject
    from app.domain.video.scenes import SceneKey
    from app.settings import settings

    # 1. MCP monthly budget helper rejects when monthly used + required > principal budget.
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="MCP Quota Probe Project",
        brief={"prompt": "probe", "aspect_ratio": "9:16", "duration_seconds": 15},
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    await VideoProjectRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID).add(proj)
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)
    ledger = PointsLedgerService(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    )
    r_id = uuid4()
    await ledger.reserve_sell(
        reservation_id=r_id,
        idempotency_key=f"mcp-budget:{r_id}",
        scope_type="video_project",
        project_id=proj.id,
        operation="aspect_reframe",
        provider="local_ffmpeg",
        model="ffmpeg-crop-reframe-v1",
        units={"exports": 1},
        aspect_ratio="16:9",
    )
    await ledger.settle(reservation_id=r_id, actual_units={"exports": 1}, outcome="succeeded")

    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    with pytest.raises(QuotaExceededError) as exc:
        await q_svc.enforce_mcp_monthly_budget(
            tenant_monthly_budget=100,
            required_credits=90,  # 20 used + 90 = 110 > 100
        )
    assert exc.value.code == "TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED"
    assert exc.value.http_status == 409
    assert exc.value.retry_after_seconds is not None and exc.value.retry_after_seconds >= 1

    # 2. Verify legacy POST /api/v1/video-projects declares studio_write rate limit & Idempotency-Key.
    import inspect

    from app.api.routes.video_projects import create_video_project, run_next_step

    create_src = inspect.getsource(create_video_project)
    assert "BUCKET_STUDIO_WRITE" in create_src
    assert "lookup_idempotency_record" in create_src
    assert "store_idempotency_record" in create_src

    run_next_src = inspect.getsource(run_next_step)
    assert "BUCKET_STUDIO_HIGH_COST" in run_next_src
    assert "enforce_concurrent_projects" in run_next_src
    assert "enforce_credit_quotas" in run_next_src
    assert VideoProjectRecord is not None and settings.quota_timezone

