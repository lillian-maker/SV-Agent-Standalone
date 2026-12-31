"""F-ACC-010 TDD tests: shot.generation_started and shot.regenerating emit integer credits_reserved."""

from __future__ import annotations

import os
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import bind_session_tenant, tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.video_shots import ShotCreateInput, VideoShotService
from app.application.video_stream_events import VideoStreamEventService
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey
from app.domain.video.stream_events import (
    EVENT_SHOT_GENERATION_STARTED,
    EVENT_SHOT_REGENERATING,
    assert_sanitized_event_payload,
)


def _db_url() -> str:
    return (
        os.environ.get("SV_CONCURRENCY_TEST_DATABASE_URL")
        or os.environ.get("TEST_DATABASE_URL")
        or os.environ["REM_DATABASE_URL"]
    )


async def test_shot_generation_and_regenerating_events_include_integer_credits_reserved() -> None:
    engine = create_async_engine(_db_url(), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        tid = uuid4()
        async with factory() as s, s.begin():
            await s.execute(
                text(
                    "INSERT INTO tenants (id, kind, name, status) "
                    "VALUES (:id, 'organization', :n, 'active')"
                ),
                {"id": tid, "n": f"FFIXB-010-{tid.hex[:6]}"},
            )
            bind_session_tenant(s, tid)
            await PointsLedgerRepository(s, tenant_id=tid).set_tenant_synthetic_credit_limit(5000)
            proj = VideoProject.create(
                scene=SceneKey.FAST_MODE,
                title="Event credits_reserved test",
                brief={"prompt": "test", "aspect_ratio": "9:16", "duration_seconds": 15},
                fact_binding_mode=FactBindingMode.EXEMPT,
                target_duration_seconds=15,
                sell_price_card_version="sell-provisional-v1",
            )
            await VideoProjectRepository(s, tenant_id=tid).add(proj)
            svc = VideoShotService(s, tenant_id=tid)
            silent = await svc.create_shot(
                proj.id,
                ShotCreateInput(
                    visual_prompt="Silent clip", voiceover_text="", caption_text="", duration_seconds=5
                ),
            )
            voiced = await svc.create_shot(
                proj.id,
                ShotCreateInput(
                    visual_prompt="Voiced clip",
                    voiceover_text="测试口播",
                    caption_text="字幕",
                    duration_seconds=5,
                ),
            )
            d_silent = await svc.dispatch_shot_generation(proj.id, silent.id)
            await svc.dispatch_shot_generation(proj.id, voiced.id)
            # Mark silent v1 succeeded before triggering regeneration v2.
            from app.adapters.db.video_shot_repository import VideoShotRepository
            from app.domain.video.shots import ShotStatus

            s_repo = VideoShotRepository(s, tenant_id=tid)
            await s_repo.update_shot_version(
                d_silent.version.id, values={"status": ShotStatus.SUCCEEDED.value}
            )
            await s_repo.update_shot(
                proj.id, silent.id, values={"status": ShotStatus.SUCCEEDED.value}
            )
            await svc.dispatch_shot_generation(proj.id, silent.id, regenerate_reason="retry")

        with tenant_scope(tid):
            async with factory() as s:
                bind_session_tenant(s, tid)
                events = await VideoStreamEventService(s, tenant_id=tid).list_after(
                    proj.id, after_sequence=0, limit=50
                )

        started = [e for e in events if e.event_type == EVENT_SHOT_GENERATION_STARTED]
        regens = [e for e in events if e.event_type == EVENT_SHOT_REGENERATING]
        assert len(started) == 2
        assert len(regens) == 1

        for ev in started + regens:
            assert_sanitized_event_payload(ev.event_type, ev.payload)
            assert "credits_reserved" in ev.payload, f"missing credits_reserved in {ev.event_type}: {ev.payload}"
            assert isinstance(ev.payload["credits_reserved"], int)
            assert not isinstance(ev.payload["credits_reserved"], bool)
            assert ev.payload["credits_reserved"] > 0

        silent_ev = next(e for e in started if e.payload["shot_id"] == str(silent.id))
        voiced_ev = next(e for e in started if e.payload["shot_id"] == str(voiced.id))
        assert voiced_ev.payload["credits_reserved"] > silent_ev.payload["credits_reserved"]
        assert regens[0].payload["credits_reserved"] == silent_ev.payload["credits_reserved"]
    finally:
        await engine.dispose()
