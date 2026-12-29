"""PostgreSQL migration round-trip & trigger guard tests for 0034_shots_and_multiclip."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.tenant_guard import bind_session_tenant
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.video_shots import ShotCreateInput, VideoShotService
from app.domain.video.projects import FactBindingMode, VideoProject, VideoStepStatus
from app.domain.video.scenes import SceneKey, StepKey
from app.domain.video.shots import LegacyProjectReadOnlyError, legacy_single_clip_shot_id

REPO_ROOT = Path(__file__).resolve().parents[5]
API_DIR = REPO_ROOT / "apps" / "api"
BASE_REVISION = "0033_web_sessions_and_tickets"
TARGET_REVISION = "0034_shots_and_multiclip"


def _run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["REM_DATABASE_URL"] = db_url
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(API_DIR / "alembic.ini"), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


def _derive_db_url(base_url: str, db_name: str) -> str:
    prefix, _old = base_url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


async def test_migration_0034_round_trip_triggers_and_legacy_readonly() -> None:
    base_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert base_url, "TEST_DATABASE_URL is required"
    mig_db = f"rem_test_mig_0034_{uuid4().hex[:8]}"
    admin_url = _derive_db_url(base_url, "postgres")
    mig_url = _derive_db_url(base_url, mig_db)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    engine = None
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{mig_db}"'))

        _run_alembic(mig_url, "upgrade", BASE_REVISION)
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)
        _run_alembic(mig_url, "downgrade", BASE_REVISION)
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)

        engine = create_async_engine(mig_url, poolclass=NullPool)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session, session.begin():
            triggers = set(
                (
                    await session.scalars(
                        text(
                            "SELECT tgname FROM pg_trigger "
                            "WHERE NOT tgisinternal AND tgname IN ("
                            "'trg_video_projects_storyboard_binding_immutable',"
                            "'trg_vps_no_delete',"
                            "'trg_vpsv_append_only_guard',"
                            "'trg_vpsv_terminal_no_open_attempt',"
                            "'trg_vpse_append_only'"
                            ")"
                        )
                    )
                ).all()
            )
            assert triggers == {
                "trg_video_projects_storyboard_binding_immutable",
                "trg_vps_no_delete",
                "trg_vpsv_append_only_guard",
                "trg_vpsv_terminal_no_open_attempt",
                "trg_vpse_append_only",
            }
        # Advance to head before exercising current ORM repositories (later revisions may add columns).
        _run_alembic(mig_url, "upgrade", "head")
        async with factory() as session, session.begin():
            tenant_id = uuid4()
            now = datetime.now(UTC)
            await session.execute(
                text(
                    "INSERT INTO tenants (id, kind, name, status) "
                    "VALUES (:id, 'organization', 'Mig0034 Tenant', 'active')"
                ),
                {"id": tenant_id},
            )
            bind_session_tenant(session, tenant_id)
            base_proj = VideoProject.create(
                scene=SceneKey.FAST_MODE,
                title="Pre-existing single-clip",
                brief={"prompt": "mug"},
                fact_binding_mode=FactBindingMode.EXEMPT,
                now=now,
            )
            steps = list(base_proj.steps)
            for idx, step in enumerate(steps):
                if step.key is StepKey.SEEDANCE_CLIPS:
                    steps[idx] = type(step)(
                        key=step.key,
                        label=step.label,
                        gate_after=step.gate_after,
                        status=VideoStepStatus.COMPLETED,
                        output={
                            "data": {
                                "storage_path": f"tenants/{tenant_id}/{base_proj.id}/clips/seedance_clips.mp4",
                                "duration_seconds": 5,
                            }
                        },
                    )
            legacy_proj = type(base_proj)(
                **{**{f: getattr(base_proj, f) for f in base_proj.__slots__}, "steps": tuple(steps)}
            )
            await VideoProjectRepository(session, tenant_id=tenant_id).add(legacy_proj)

            svc = VideoShotService(session, tenant_id=tenant_id)
            shots = await svc.list_shots(legacy_proj.id)
            assert len(shots) == 1
            assert shots[0].id == legacy_single_clip_shot_id(legacy_proj.id)
            assert shots[0].is_legacy_single_clip is True

            with pytest.raises(LegacyProjectReadOnlyError):
                await svc.create_shot(
                    legacy_proj.id,
                    ShotCreateInput(visual_prompt="new shot", duration_seconds=3),
                )

            await session.execute(
                text(
                    "INSERT INTO video_project_stream_events "
                    "(project_id, sequence, event_type, payload, occurred_at) "
                    "VALUES (:pid, 1, 'project.created', '{}'::jsonb, :now)"
                ),
                {"pid": legacy_proj.id, "now": now},
            )
            with pytest.raises(DBAPIError):
                async with session.begin_nested():
                    await session.execute(
                        text(
                            "UPDATE video_project_stream_events SET event_type = 'tampered' "
                            "WHERE project_id = :pid AND sequence = 1"
                        ),
                        {"pid": legacy_proj.id},
                    )
            await session.rollback()
    finally:
        if engine is not None:
            await engine.dispose()
        async with admin_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{mig_db}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{mig_db}" WITH (FORCE)'))
        await admin_engine.dispose()
