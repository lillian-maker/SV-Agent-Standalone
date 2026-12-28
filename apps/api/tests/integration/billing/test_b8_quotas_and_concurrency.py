"""B8 integration tests: tenant quotas, journal enforcement, concurrency races, governance auth & MCP."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import os
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.tenant_quota_repository import TenantQuotaRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.mcp.models import McpKeyMonthlyUsageRecord
from app.application.points_ledger import PointsLedgerService
from app.application.tenant_quotas import (
    TenantQuotaService,
    compute_daily_window,
    compute_monthly_window,
)
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_shot_executor import VideoShotExecutor
from app.domain.billing.sell_price_card import DEFAULT_B8_SELL_PRICE_CARD_VERSION
from app.domain.identity.web_session import WEB_SESSION_COOKIE_NAME
from app.domain.video.budget import BudgetLimits
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import ShotStatus, TransitionType, VideoShot, VideoShotVersion
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.tenant_quota import QuotaExceededError, TenantQuotaOverrideCommand
from app.ports.video_project_journal import JournalSubmitBlocked
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoSubmission,
    VideoTaskState,
    VideoTaskStatus,
)
from app.settings import settings
from tests.integration.api.test_studio_b3_contracts import _csrf_headers, _login_web_client
from tests.integration.api.test_web_session_auth import HTTPS_ORIGIN
from tests.integration.billing.test_points_ledger_and_concurrency import (
    _create_project,
    _seed_tenant,
)
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


class _SimpleFakeVideoProvider:
    provider_label = "tokenhub"

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id=f"vid-{uuid4().hex[:10]}",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=VideoTaskState.SUCCEEDED,
            output_url="https://example.invalid/clip.mp4",
        )


class _SimpleFakeIntake:
    async def download(self, _url: str, dest: Path) -> DownloadedMedia:
        data = b"fake-video-clip"
        out_file = dest / "downloaded.mp4" if dest.is_dir() or not dest.suffix else dest
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(data)
        return DownloadedMedia(
            path=out_file,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            mime_type="video/mp4",
        )


class _SimpleFakeProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=False,
        )


class _SimpleFakeAssembler:
    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        data = b"fake-final-mp4"
        request.output_path.write_bytes(data)
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            duration_seconds=5.0,
            width=request.width,
            height=request.height,
            video_codec="h264",
            has_audio=True,
        )


def test_timezone_window_boundaries_and_retry_after() -> None:
    """Coordinator req #1: daily/monthly window & Retry-After honor configured timezone."""
    now_utc = datetime(2026, 12, 28, 15, 30, 0, tzinfo=UTC)
    d_start, d_end, d_retry = compute_daily_window(now_utc, "Asia/Shanghai")
    assert d_start == datetime(2026, 12, 27, 16, 0, 0, tzinfo=UTC)
    assert d_end == datetime(2026, 12, 28, 16, 0, 0, tzinfo=UTC)
    assert d_retry == 1800

    _, utc_end, utc_retry = compute_daily_window(now_utc, "UTC")
    assert utc_end == datetime(2026, 12, 29, 0, 0, 0, tzinfo=UTC)
    assert utc_retry == 8 * 3600 + 1800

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
    await ledger.settle(reservation_id=r1, actual_units={"exports": 1}, outcome="succeeded")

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
    await ledger.release(reservation_id=r3, outcome="cancelled", reason_code="cancelled")

    snap = await q_svc.get_usage_snapshot()
    assert snap.daily_used_credits == 40
    assert snap.monthly_used_credits == 40


async def test_journal_video_submit_respects_daily_quota() -> None:
    """Coordinator probe (Item #1): journal.reserve_video_submit MUST enforce daily credit quota."""
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
    if not conc_url:
        pytest.skip("SV_CONCURRENCY_TEST_DATABASE_URL is not set")
    engine = create_async_engine(conc_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    try:
        await _seed_tenant(factory, tid)
        p1 = await _create_project(factory, tenant_id=tid)
        p2 = await _create_project(factory, tenant_id=tid)
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(10_000)
                await TenantQuotaService(s, tenant_id=tid).set_tenant_quota_override(
                    TenantQuotaOverrideCommand(
                        daily_credit_limit=60,
                        monthly_credit_limit=10_000,
                        single_run_credit_limit=100,
                        reason="coord probe item #1",
                    ),
                    actor_id="ops",
                    actor_channel="ops_cli",
                )
            results: list[tuple[str, int | None]] = []
            for p in (p1, p2):
                journal = DbVideoProjectStepJournal(factory, tenant_id=tid)
                try:
                    r = await journal.reserve_video_submit(
                        p.id,
                        "seedance_clips",
                        input_digest=uuid4().hex + uuid4().hex,
                        idempotency_key=f"idem-{p.id.hex[:16]}",
                        provider="fake",
                        model="pixverse-video-c1",
                        duration_seconds=5.0,
                        resolution="540p",
                        limits=BudgetLimits(max_credits=500),
                    )
                    results.append(("ok", r.credits_reserved))
                except JournalSubmitBlocked as exc:
                    results.append((exc.code, None))

            async with factory() as v:
                bind_session_tenant(v, tid)
                snap = await TenantQuotaService(v, tenant_id=tid).get_usage_snapshot()

            assert results[0][0] == "ok"
            assert results[1][0] == "QUOTA_DAILY_CREDITS_EXCEEDED"
            assert snap.daily_used_credits <= 60
    finally:
        await engine.dispose()


async def test_journal_concurrent_video_submit_race_never_exceeds_daily_quota() -> None:
    """Item #1: 6 concurrent journal.reserve_video_submit calls (20 cr each, cap 60) -> <=3 succeed."""
    conc_url = os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
    if not conc_url:
        pytest.skip("SV_CONCURRENCY_TEST_DATABASE_URL is not set")
    engine = create_async_engine(conc_url, pool_size=10, max_overflow=5)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    tid = uuid4()
    try:
        await _seed_tenant(factory, tid)
        projects = [await _create_project(factory, tenant_id=tid) for _ in range(6)]
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(10_000)
                await TenantQuotaService(s, tenant_id=tid).set_tenant_quota_override(
                    TenantQuotaOverrideCommand(
                        daily_credit_limit=60,
                        monthly_credit_limit=10_000,
                        single_run_credit_limit=200,
                        reason="journal concurrent race",
                    ),
                    actor_id="ops",
                    actor_channel="ops_cli",
                )

        async def _try_journal_reserve(proj_id: UUID, idx: int) -> str:
            with tenant_scope(tid):
                journal = DbVideoProjectStepJournal(factory, tenant_id=tid)
                try:
                    res = await journal.reserve_video_submit(
                        proj_id,
                        "seedance_clips",
                        input_digest=f"{idx:064x}",
                        idempotency_key=f"jrace:{tid}:{idx}",
                        provider="fake",
                        model="pixverse-video-c1",
                        duration_seconds=2.0,
                        resolution="540p",
                        limits=BudgetLimits(max_credits=500),
                    )
                    return f"ok:{res.credits_reserved}"
                except JournalSubmitBlocked as exc:
                    return exc.code

        from app.domain.billing.price_card import get_default_price_card_registry

        single_cr = get_default_price_card_registry().quote(
            operation="video",
            model="pixverse-video-c1",
            units={"seconds": 2.0},
            resolution="540p",
        ).credits
        assert single_cr > 0
        with tenant_scope(tid):
            async with factory() as s, s.begin():
                await TenantQuotaService(s, tenant_id=tid).set_tenant_quota_override(
                    TenantQuotaOverrideCommand(
                        daily_credit_limit=single_cr * 3,
                        monthly_credit_limit=10_000,
                        single_run_credit_limit=single_cr * 5,
                        reason="journal concurrent race exact 3x",
                    ),
                    actor_id="ops",
                    actor_channel="ops_cli",
                )

        outcomes = await asyncio.gather(
            *[_try_journal_reserve(p.id, i) for i, p in enumerate(projects)]
        )
        ok_count = sum(1 for o in outcomes if o.startswith("ok:"))
        quota_count = sum(1 for o in outcomes if o == "QUOTA_DAILY_CREDITS_EXCEEDED")
        assert ok_count == 3, outcomes
        assert quota_count == 3, outcomes

        async with factory() as v:
            bind_session_tenant(v, tid)
            snap = await TenantQuotaService(v, tenant_id=tid).get_usage_snapshot()
            assert snap.daily_used_credits == single_cr * 3
    finally:
        await engine.dispose()


async def test_shot_concurrency_releases_on_every_terminal_state(
    db_session: AsyncSession,
) -> None:
    """Coordinator req #4: active shot count tracks 'generating' and drops on every terminal state."""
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
                model="pixverse-video-c1",
                resolution="540p",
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


async def test_shot_concurrency_limit_defers_fifth_shot_and_resumes_after_completion(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Item #2: 5th shot is deferred in PENDING when 4 are generating; once 1 completes, 5th runs."""
    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid
    )
    now = datetime.now(UTC)
    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with factory() as s, s.begin():
        await PointsLedgerRepository(
            s, tenant_id=SYNTHETIC_TEST_TENANT_ID
        ).set_tenant_synthetic_credit_limit(50_000)
        p_repo = VideoProjectRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        s_repo = VideoShotRepository(s, tenant_id=SYNTHETIC_TEST_TENANT_ID)
        project = VideoProject.create(
            scene=SceneKey.FAST_MODE,
            title="Five Shot Cap Test",
            brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
            now=now,
            fact_binding_mode=FactBindingMode.EXEMPT,
        )
        await p_repo.add(project)
        ver_ids: list[UUID] = []
        for pos in range(1, 6):
            st = ShotStatus.GENERATING if pos <= 4 else ShotStatus.PENDING
            sid, vid = uuid4(), uuid4()
            ver_ids.append(vid)
            await s_repo.add_shot(
                VideoShot(
                    id=sid,
                    project_id=project.id,
                    position=pos,
                    visual_prompt=f"shot {pos}",
                    voiceover_text="",
                    caption_text="",
                    duration_seconds=5,
                    transition_type=TransitionType.NONE,
                    transition_duration_seconds=0.0,
                    bound_fact_ids=(),
                    status=st,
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
                    status=st,
                    prompt_snapshot=f"shot {pos}",
                    voiceover_snapshot="",
                    caption_snapshot="",
                    duration_seconds=5,
                    requested_provider_duration_seconds=None,
                    bound_fact_ids_snapshot=(),
                    model="pixverse-video-c1",
                    resolution="540p",
                    aspect_ratio="9:16",
                    seed=None,
                    consistency_mode="text_only",
                    degraded_fields=(),
                    input_digest=f"{pos}" * 64,
                    idempotency_key=f"cap5:{vid}",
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

    executor = VideoShotExecutor(
        session_factory=factory,
        video_provider=_SimpleFakeVideoProvider(),
        intake=_SimpleFakeIntake(),
        probe=_SimpleFakeProbe(),
        assembler=_SimpleFakeAssembler(),
        journal=DbVideoProjectStepJournal(factory, tenant_id=SYNTHETIC_TEST_TENANT_ID),
        output_root=tmp_path,
        poll_interval_seconds=0.1,
        requeue_on_poll_pending=False,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
    )

    # With 4 generating shots (default cap=4), 5th shot MUST stay PENDING (deferred, NOT failed).
    res_deferred = await executor.execute_shot_version(project.id, ver_ids[4])
    assert res_deferred.status is ShotStatus.PENDING

    # Once shot #1 finishes, 5th shot proceeds and succeeds.
    async with factory() as s, s.begin():
        await s.execute(
            update(VideoProjectShotVersionRecord)
            .where(VideoProjectShotVersionRecord.id == ver_ids[0])
            .values(status=ShotStatus.SUCCEEDED.value)
        )
    res_done = await executor.execute_shot_version(project.id, ver_ids[4])
    assert res_done.status is ShotStatus.SUCCEEDED


async def test_studio_routes_honor_tenant_override_concurrent_project_limit(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Item #2: studio generate-all route reads effective tenant override, not static settings."""
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    await TenantQuotaService(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_quota_override(
        TenantQuotaOverrideCommand(max_concurrent_projects=1, reason="tighten to 1"),
        actor_id="ops",
        actor_channel="ops_cli",
    )
    p1 = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Running P1",
        brief={"prompt": "p1", "aspect_ratio": "9:16", "duration_seconds": 15},
        fact_binding_mode=FactBindingMode.EXEMPT,
    ).start_current_step()
    p2 = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Blocked P2",
        brief={"prompt": "p2", "aspect_ratio": "9:16", "duration_seconds": 15},
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    p_repo = VideoProjectRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    await p_repo.add(p1)
    await p_repo.add(p2)
    await db_session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        resp = await client.post(
            f"/api/v1/video-projects/{p2.id}/shots/generate-all",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="conc-override-check"),
        )
        assert resp.status_code == 429, resp.text
        assert resp.json()["code"] == "CONCURRENT_PROJECT_LIMIT_REACHED"


async def test_append_only_override_audit_and_governance_http_restrictions(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Coordinator Q6 & Item #3: append-only history, web cookie 403, cross-tenant 404,
    raising above platform default via HTTP 403 (ops_cli succeeds).
    """
    from app.adapters.db.session import get_db_session
    from app.domain.tenancy.models import AccountContext, AuthenticatedPrincipal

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

    # Web cookie rejected (401/403) + read endpoint returns flat OpenAPI schema.
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_forbid = await client.put(
            "/api/v1/governance/tenants/quotas",
            cookies=cookies,
            headers=_csrf_headers(csrf),
            json={
                "tenant_id": str(SYNTHETIC_TEST_TENANT_ID),
                "daily_credit_limit": 200,
                "reason": "web cookie forbidden",
            },
        )
        assert r_forbid.status_code in (401, 403), r_forbid.text

        r_get = await client.get("/api/v1/studio/quotas", cookies=cookies)
        assert r_get.status_code == 200, r_get.text
        data = r_get.json()
        assert data["daily_credit_limit"] == 250
        assert data["policy_source"] == "tenant_override"
        assert data["quota_timezone"] == "Asia/Shanghai"

    # Desktop governance principal negative tests (Item #3):
    # - Cross-tenant -> 404
    # - Raising above platform default -> 403
    from fastapi import FastAPI, Request

    from app.api.account_context import get_account_context
    from app.api.problems import ApiProblem, problem_response
    from app.api.routes.studio_quotas import router as quotas_router

    gov_app = FastAPI()

    @gov_app.exception_handler(ApiProblem)
    async def _handle_api_problem(request: Request, exc: ApiProblem):
        return problem_response(
            request,
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            headers=exc.headers,
        )

    gov_app.include_router(quotas_router)
    gov_principal = AuthenticatedPrincipal(
        actor_id="gov-user",
        auth_source="oidc_bearer",
        credential_tenant_id=SYNTHETIC_TEST_TENANT_ID,
        user_id="gov-user",
        credential_role="admin",
        scopes=frozenset({"desktop.governance.write"}),
    )
    gov_ctx = AccountContext(
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        tenant_kind="organization",
        tenant_name="Test Org",
        role="admin",
        account_id=None,
        user_id="gov-user",
        auth_source="oidc_bearer",
    )

    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def _override_db() -> AsyncSession:  # type: ignore[misc]
        async with factory() as gov_session:
            yield gov_session

    async def _override_ctx() -> AccountContext:
        return gov_ctx

    gov_app.dependency_overrides[get_db_session] = _override_db
    gov_app.dependency_overrides[get_account_context] = _override_ctx

    @gov_app.middleware("http")
    async def _inject_principal(request: Request, call_next: object) -> object:
        request.state.auth_principal = gov_principal
        request.state.account_context = gov_ctx
        return await call_next(request)  # type: ignore[operator]

    await db_session.commit()
    async with AsyncClient(transport=ASGITransport(app=gov_app), base_url=HTTPS_ORIGIN) as gclient:
        other_tid = uuid4()
        r_cross = await gclient.put(
            "/api/v1/governance/tenants/quotas",
            json={
                "tenant_id": str(other_tid),
                "daily_credit_limit": 100,
                "reason": "cross tenant attempt",
            },
        )
        assert r_cross.status_code == 404, r_cross.text

        r_raise = await gclient.put(
            "/api/v1/governance/tenants/quotas",
            json={
                "tenant_id": str(SYNTHETIC_TEST_TENANT_ID),
                "daily_credit_limit": settings.quota_default_daily_credits + 1,
                "reason": "raise above default",
            },
        )
        assert r_raise.status_code == 403, r_raise.text

    # ops_cli CAN raise above platform default.
    eff_ops, _ = await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(
            daily_credit_limit=settings.quota_default_daily_credits + 500,
            reason="ops cli raise",
        ),
        actor_id="ops-admin",
        actor_channel="ops_cli",
    )
    assert eff_ops.daily_credit_limit == settings.quota_default_daily_credits + 500


async def test_mcp_monthly_budget_ignores_web_spend_and_legacy_route_guards(
    db_session: AsyncSession,
) -> None:
    """Item #13: Web spending 600 cr MUST NOT block MCP when MCP key/channel budget is 500;
    MCP-channel usage exceeding principal.monthly_credit_budget raises TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED.
    """
    from app.adapters.mcp.models import McpApiKeyRecord
    from app.api.routes.video_projects import create_video_project, run_next_step

    now = datetime.now(UTC)
    utc_month = now.strftime("%Y-%m")
    proj = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="Web Spend Project",
        brief={"prompt": "web", "aspect_ratio": "9:16", "duration_seconds": 15},
        fact_binding_mode=FactBindingMode.EXEMPT,
    )
    await VideoProjectRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID).add(proj)
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)

    # Spend 600 credits on the WEB channel (30 × 20 cr aspect_reframe entries).
    ledger = PointsLedgerService(
        db_session,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        sell_price_card_version=DEFAULT_B8_SELL_PRICE_CARD_VERSION,
    )
    for i in range(30):
        rid = uuid4()
        await ledger.reserve_sell(
            reservation_id=rid,
            idempotency_key=f"web-spend:{i}:{rid}",
            scope_type="video_project",
            project_id=proj.id,
            operation="aspect_reframe",
            provider="local_ffmpeg",
            model="ffmpeg-crop-reframe-v1",
            units={"exports": 1},
            aspect_ratio="16:9",
        )
        await ledger.settle(reservation_id=rid, actual_units={"exports": 1}, outcome="succeeded")

    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    snap = await q_svc.get_usage_snapshot(now=now)
    assert snap.monthly_used_credits == 600

    # Web spent 600 cr, MCP channel spent 0 cr -> MCP budget 500 MUST allow a 100 cr call!
    await q_svc.enforce_mcp_monthly_budget(
        tenant_monthly_budget=500,
        required_credits=100,
        now=now,
    )

    # Seed 450 cr of real MCP-channel usage -> MCP budget 500 MUST reject another 100 cr call!
    key_id = f"k-{uuid4().hex[:12]}"
    db_session.add(
        McpApiKeyRecord(
            id=uuid4(),
            key_id=key_id,
            key_hash="c" * 64,
            key_prefix="sv_test_",
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            created_by="test",
            purpose="external_ai_tool",
            scopes=[],
            read_only_cap=False,
            monthly_credit_budget=500,
            single_run_cap=500,
            source="dev_fake_store",
        )
    )
    await db_session.flush()
    db_session.add(
        McpKeyMonthlyUsageRecord(
            id=uuid4(),
            tenant_id=SYNTHETIC_TEST_TENANT_ID,
            key_id=key_id,
            utc_month=utc_month,
            reserved_credits=250,
            settled_credits=200,
        )
    )
    await db_session.flush()
    with pytest.raises(QuotaExceededError) as exc:
        await q_svc.enforce_mcp_monthly_budget(
            tenant_monthly_budget=500,
            required_credits=100,
            now=now,
        )
    assert exc.value.code == "TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED"
    assert exc.value.http_status == 409

    # Legacy route guards: POST /video-projects has rate limit + optional idempotency;
    # run-next keeps concurrent project limit and drops vacuous required_credits=0 call.
    create_src = inspect.getsource(create_video_project)
    assert "BUCKET_STUDIO_WRITE" in create_src
    assert "lookup_idempotency_record" in create_src
    run_next_src = inspect.getsource(run_next_step)
    assert "BUCKET_STUDIO_HIGH_COST" in run_next_src
    assert "enforce_concurrent_projects" in run_next_src
    assert "required_credits=0" not in run_next_src


async def test_viral_replication_decompose_enforces_daily_quota_with_zero_side_effects(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """B7+B8 sync #4: daily limit=100 -> first decompose(60) succeeds, second decompose(60)
    is rejected by QuotaExceededError with ZERO ledger/job/outbox side effects.
    """
    from pathlib import Path

    from sqlalchemy import func, select

    from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
    from app.adapters.db.viral_replication_models import (
        ViralReplicationJobRecord,
        ViralReplicationOutboxEventRecord,
    )
    from app.application.viral_replication import ViralReplicationService
    from tests.integration.api.test_viral_replication_coord_probes import (
        RIGHTS,
        _seed_verified_upload,
        _set_relative_credit_limit,
    )

    assert isinstance(tmp_path, Path)

    monkeypatch.setattr(settings, "viral_replication_enabled", True)
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(settings, "video_project_output_dir", str(tmp_path))

    await _set_relative_credit_limit(db_session, SYNTHETIC_TEST_TENANT_ID, 1000)
    await TenantQuotaService(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_quota_override(
        TenantQuotaOverrideCommand(daily_credit_limit=100, reason="b7 sync daily cap 100"),
        actor_id="ops",
        actor_channel="ops_cli",
    )

    upload1, _ = await _seed_verified_upload(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, output_root=tmp_path
    )
    upload2, _ = await _seed_verified_upload(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID, output_root=tmp_path
    )

    vr_svc = ViralReplicationService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    job1 = await vr_svc.create_job(
        reference_upload_id=upload1.id,
        target_duration_seconds=15,
        aspect_ratio="9:16",
        rights_declaration_input=RIGHTS,
        idempotency_key=f"b7q-job1-{uuid4().hex[:8]}",
    )
    job2 = await vr_svc.create_job(
        reference_upload_id=upload2.id,
        target_duration_seconds=15,
        aspect_ratio="9:16",
        rights_declaration_input=RIGHTS,
        idempotency_key=f"b7q-job2-{uuid4().hex[:8]}",
    )

    # First decompose (60 credits) fits within daily limit 100.
    d1 = await vr_svc.request_decompose(job_id=job1.id)
    assert d1.status == "decomposing"
    assert d1.credits_reserved == 60

    # Second decompose (60 credits -> 120 > 100) MUST be rejected with zero side effects.
    with pytest.raises(QuotaExceededError) as exc:
        await vr_svc.request_decompose(job_id=job2.id)
    assert exc.value.code == "QUOTA_DAILY_CREDITS_EXCEEDED"

    refreshed_job2 = await db_session.get(
        ViralReplicationJobRecord, job2.id, populate_existing=True
    )
    assert refreshed_job2 is not None
    assert refreshed_job2.status == "draft"
    assert refreshed_job2.decompose_reservation_id is None
    assert refreshed_job2.decompose_credits is None

    ledger_job2 = int(
        (
            await db_session.execute(
                select(func.count())
                .select_from(PointsLedgerEntryRecord)
                .where(
                    PointsLedgerEntryRecord.tenant_id == SYNTHETIC_TEST_TENANT_ID,
                    PointsLedgerEntryRecord.idempotency_key == f"vr:decompose:{job2.id}",
                )
            )
        ).scalar_one()
    )
    assert ledger_job2 == 0

    outbox_job2 = int(
        (
            await db_session.execute(
                select(func.count())
                .select_from(ViralReplicationOutboxEventRecord)
                .where(ViralReplicationOutboxEventRecord.job_id == job2.id)
            )
        ).scalar_one()
    )
    assert outbox_job2 == 0


async def test_m3_governance_http_cannot_loosen_ops_override_or_change_timezone(
    db_session: AsyncSession,
) -> None:
    """Round 2 M-3: HTTP governance route may only tighten relative to CURRENT effective quota
    (not platform default) and may NOT change quota_timezone.
    """
    from fastapi import FastAPI, Request

    from app.adapters.db.session import get_db_session
    from app.api.account_context import get_account_context
    from app.api.problems import ApiProblem, problem_response
    from app.api.routes.studio_quotas import router as quotas_router
    from app.domain.tenancy.models import AccountContext, AuthenticatedPrincipal

    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(daily_credit_limit=1000, reason="ops tighten to 1000"),
        actor_id="ops-cli",
        actor_channel="ops_cli",
    )

    gov_app = FastAPI()

    @gov_app.exception_handler(ApiProblem)
    async def _handle(request: Request, exc: ApiProblem):
        return problem_response(
            request,
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
            headers=exc.headers,
        )

    gov_app.include_router(quotas_router)
    gov_principal = AuthenticatedPrincipal(
        actor_id="gov-user",
        auth_source="oidc_bearer",
        credential_tenant_id=SYNTHETIC_TEST_TENANT_ID,
        user_id="gov-user",
        credential_role="admin",
        scopes=frozenset({"desktop.governance.write"}),
    )
    gov_ctx = AccountContext(
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
        tenant_kind="organization",
        tenant_name="Test Org",
        role="admin",
        account_id=None,
        user_id="gov-user",
        auth_source="oidc_bearer",
    )

    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    async def _override_db() -> AsyncSession:  # type: ignore[misc]
        async with factory() as gov_session:
            yield gov_session

    async def _override_ctx() -> AccountContext:
        return gov_ctx

    gov_app.dependency_overrides[get_db_session] = _override_db
    gov_app.dependency_overrides[get_account_context] = _override_ctx

    @gov_app.middleware("http")
    async def _inject(request: Request, call_next: object) -> object:
        request.state.auth_principal = gov_principal
        request.state.account_context = gov_ctx
        return await call_next(request)  # type: ignore[operator]

    async with AsyncClient(transport=ASGITransport(app=gov_app), base_url=HTTPS_ORIGIN) as gclient:
        # Attempt to loosen ops override (1000 -> 2000, still < default 5000) -> 403!
        r_loosen = await gclient.put(
            "/api/v1/governance/tenants/quotas",
            json={
                "tenant_id": str(SYNTHETIC_TEST_TENANT_ID),
                "daily_credit_limit": 2000,
                "reason": "attempt loosen",
            },
        )
        assert r_loosen.status_code == 403, r_loosen.text

        # Attempt to change quota_timezone -> 403!
        r_tz = await gclient.put(
            "/api/v1/governance/tenants/quotas",
            json={
                "tenant_id": str(SYNTHETIC_TEST_TENANT_ID),
                "quota_timezone": "UTC",
                "reason": "attempt change tz",
            },
        )
        assert r_tz.status_code == 403, r_tz.text

        # Tightening further (1000 -> 800) -> 200!
        r_tighten = await gclient.put(
            "/api/v1/governance/tenants/quotas",
            json={
                "tenant_id": str(SYNTHETIC_TEST_TENANT_ID),
                "daily_credit_limit": 800,
                "reason": "tighten further",
            },
        )
        assert r_tighten.status_code == 200, r_tighten.text
        assert r_tighten.json()["limits"]["daily_credits"] == 800


async def test_m1_script_ledger_provider_maps_quota_exceeded_error(
    db_session: AsyncSession,
) -> None:
    """Round 2 M-1: LedgerGuardedScriptProvider maps QuotaExceededError to ScriptLedgerBlockedError."""
    from unittest.mock import AsyncMock

    from app.application.script_ledger_provider import (
        LedgerGuardedScriptProvider,
        ScriptLedgerBlockedError,
    )
    from app.domain.scripts.models import ScriptDraft
    from app.domain.scripts.patterns import compile_pattern
    from app.ports.script_provider import ScriptGenerationRequest, SupportedFact

    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)
    await TenantQuotaService(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_quota_override(
        TenantQuotaOverrideCommand(daily_credit_limit=0, reason="m1 zero daily"),
        actor_id="ops",
        actor_channel="ops_cli",
    )
    fake_provider = AsyncMock()
    fake_provider.generate = AsyncMock(return_value=AsyncMock(spec=ScriptDraft))
    guarded = LedgerGuardedScriptProvider(
        session_factory=factory,
        job_id=uuid4(),
        provider=fake_provider,
        model="gpt-4o-mini",
    )
    pattern = compile_pattern(
        "problem_solution",
        duration_seconds=15,
        language="en",
        audience_profile_key="general",
    )
    req = ScriptGenerationRequest(
        snapshot_id=uuid4(),
        title="Mug",
        facts=[SupportedFact(id=uuid4(), claim="Keeps hot", claim_type="feature")],
        target_duration_seconds=15,
        language="en",
        audience="general",
        pattern_definition=pattern,
    )
    with pytest.raises(ScriptLedgerBlockedError) as exc:
        await guarded.generate(req)
    assert exc.value.code == "QUOTA_DAILY_CREDITS_EXCEEDED"


async def test_i5_non_batch_project_blocked_by_quota_visible_in_detail_and_resumable(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Round 2 I-5: non-batch project blocked by QUOTA_DAILY_CREDITS_EXCEEDED shows status='blocked'
    and error_code in GET detail; after raising quota, POST generate-all resumes cleanly (202).
    """
    from app.application.video_project_journal import DbVideoProjectStepJournal
    from app.application.video_shot_executor import VideoShotExecutor
    from app.application.video_shots import ShotCreateInput, VideoShotService
    from app.domain.video.shots import ShotStatus
    from app.ports.media_assembly import MediaAssemblyResult
    from app.ports.media_intake import DownloadedMedia, MediaProbeResult
    from app.ports.tts_provider import TtsResult
    from app.ports.video_provider import VideoSubmission, VideoTaskState, VideoTaskStatus

    async def _allow_paid(_op: str) -> None:
        return None

    monkeypatch.setattr(
        "app.application.video_shot_executor.ensure_paid_calls_enabled", _allow_paid
    )
    app, _provider, sid, csrf = await _login_web_client(db_session, monkeypatch)
    cookies = {WEB_SESSION_COOKIE_NAME: sid}
    await PointsLedgerRepository(
        db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID
    ).set_tenant_synthetic_credit_limit(50_000)
    q_svc = TenantQuotaService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    await q_svc.set_tenant_quota_override(
        TenantQuotaOverrideCommand(daily_credit_limit=10, reason="i5 block shot"),
        actor_id="ops",
        actor_channel="ops_cli",
    )

    p = VideoProject.create(
        scene=SceneKey.FAST_MODE,
        title="I5 Blocked Project",
        brief={
            "prompt": "mug",
            "aspect_ratio": "9:16",
            "duration_seconds": 15,
            "voice_id": "voice-warm-zh-1",
        },
        fact_binding_mode=FactBindingMode.EXEMPT,
    ).start_current_step()
    await VideoProjectRepository(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID).add(p)
    await db_session.flush()
    shot_svc = VideoShotService(db_session, tenant_id=SYNTHETIC_TEST_TENANT_ID)
    created_shot = await shot_svc.create_shot(
        p.id,
        ShotCreateInput(visual_prompt="mug on desk", duration_seconds=5, voiceover_text="Hi"),
    )
    dispatched = await shot_svc.dispatch_shot_generation(p.id, created_shot.id)
    await db_session.flush()

    class _VP:
        provider_label = "tokenhub"
        async def submit(self, req: object) -> VideoSubmission:
            return VideoSubmission(provider="tokenhub", model="minimax-video-h3", task_id="t1", state=VideoTaskState.QUEUED)
        async def get_status(self, sub: VideoSubmission) -> VideoTaskStatus:
            return VideoTaskStatus(task_id=sub.task_id, state=VideoTaskState.SUCCEEDED, output_url="https://x.invalid/a.mp4")

    class _TP:
        provider_label = "tencent_mps"
        async def synthesize(self, req: object) -> TtsResult:
            return TtsResult(
                model=str(getattr(req, "model", "tts-l1-v3")),
                audio=b"fake-tts-audio-bytes",
                mime_type="audio/mpeg",
                duration_seconds=2.0,
            )

    class _Intake:
        async def download(self, _u: str, dest: Path) -> DownloadedMedia:
            out_file = dest / "clip.mp4" if dest.is_dir() or not dest.suffix else dest
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_bytes(b"mp4")
            return DownloadedMedia(
                path=out_file,
                size_bytes=3,
                mime_type="video/mp4",
                sha256="b" * 64,
            )

    class _Probe:
        async def probe(self, _m: DownloadedMedia) -> MediaProbeResult:
            return MediaProbeResult(
                duration_seconds=5.0,
                width=720,
                height=1280,
                has_audio=True,
                video_codec="h264",
            )

    class _Asm:
        async def compose(self, req: object) -> MediaAssemblyResult:
            out = req.output_path  # type: ignore[attr-defined]
            out.write_bytes(b"out")
            return MediaAssemblyResult(
                path=out,
                duration_seconds=5.0,
                width=720,
                height=1280,
                size_bytes=3,
                sha256="c" * 64,
                has_audio=True,
            )

    factory = async_sessionmaker(
        db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    ex = VideoShotExecutor(
        session_factory=factory,
        video_provider=_VP(),  # type: ignore[arg-type]
        tts_provider=_TP(),  # type: ignore[arg-type]
        intake=_Intake(),  # type: ignore[arg-type]
        probe=_Probe(),  # type: ignore[arg-type]
        assembler=_Asm(),  # type: ignore[arg-type]
        journal=DbVideoProjectStepJournal(factory, tenant_id=SYNTHETIC_TEST_TENANT_ID),
        output_root=tmp_path,
        requeue_on_poll_pending=False,
        tenant_id=SYNTHETIC_TEST_TENANT_ID,
    )
    blocked_ver = await ex.execute_shot_version(p.id, dispatched.version.id)
    assert blocked_ver.status is ShotStatus.PENDING
    assert blocked_ver.error_code == "QUOTA_DAILY_CREDITS_EXCEEDED"

    # Detail endpoint exposes blocked status + error_code.
    async with AsyncClient(transport=ASGITransport(app=app), base_url=HTTPS_ORIGIN) as client:
        r_det = await client.get(f"/api/v1/studio/video-projects/{p.id}", cookies=cookies)
        assert r_det.status_code == 200, r_det.text
        body = r_det.json()
        assert body["status"] == "blocked"
        assert body["error_code"] == "QUOTA_DAILY_CREDITS_EXCEEDED"

        # Raise daily quota and resume via existing generate-all endpoint.
        await q_svc.set_tenant_quota_override(
            TenantQuotaOverrideCommand(daily_credit_limit=5000, reason="i5 raise"),
            actor_id="ops",
            actor_channel="ops_cli",
        )
        r_resume = await client.post(
            f"/api/v1/video-projects/{p.id}/shots/generate-all",
            cookies=cookies,
            headers=_csrf_headers(csrf, idempotency_key="i5-resume-all"),
        )
        assert r_resume.status_code == 202, r_resume.text

    done_ver = await ex.execute_shot_version(p.id, dispatched.version.id)
    assert done_ver.status is ShotStatus.SUCCEEDED
