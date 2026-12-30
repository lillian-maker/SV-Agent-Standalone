"""PostgreSQL migration round-trip & trigger guard tests for 0031_media_asset_library."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

REPO_ROOT = Path(__file__).resolve().parents[5]
API_DIR = REPO_ROOT / "apps" / "api"
PREV_REVISION = "0030_points_ledger_and_pricing"
THIS_REVISION = "0031_media_asset_library"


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


async def test_migration_0031_roundtrip_constraints_and_immutable_triggers() -> None:
    base_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert base_url, "TEST_DATABASE_URL is required"
    mig_db = f"rem_test_mig_0031_{uuid4().hex[:8]}"
    admin_url = _derive_db_url(base_url, "postgres")
    db_url = _derive_db_url(base_url, mig_db)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    engine: AsyncEngine | None = None
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{mig_db}"'))

        _run_alembic(db_url, "upgrade", "0029_tighten_sv_task_head_guard")
        _run_alembic(db_url, "upgrade", PREV_REVISION)
        _run_alembic(db_url, "upgrade", THIS_REVISION)
        _run_alembic(db_url, "downgrade", PREV_REVISION)
        _run_alembic(db_url, "upgrade", THIS_REVISION)

        engine = create_async_engine(db_url, poolclass=NullPool)
        tenant_id = uuid4()
        project_id = uuid4()
        asset_id = uuid4()
        now = datetime.now(UTC)

        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO tenants (id, kind, name, status) "
                    "VALUES (:tid, 'organization', 'Mig0031 Tenant', 'active')"
                ),
                {"tid": tenant_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO video_projects ("
                    "id, tenant_id, scene_key, title, brief, status, steps, "
                    "current_step_index, revision, fact_binding_mode, "
                    "selected_fact_ids, excluded_fact_ids, created_at, updated_at"
                    ") VALUES ("
                    ":pid, :tid, 'fast_mode', 'Mig0031 Proj', '{}'::jsonb, 'running', "
                    "'[]'::jsonb, 0, 1, 'exempt', '[]'::jsonb, '[]'::jsonb, :now, :now)"
                ),
                {"pid": project_id, "tid": tenant_id, "now": now},
            )
            await conn.execute(
                text(
                    "INSERT INTO media_assets ("
                    "id, tenant_id, asset_kind, source_project_id, scene_key, step_key, "
                    "step_revision, artifact_index, sha256, size_bytes, mime_type, "
                    "object_key, storage_status, title, tags, review_verdict, rights_status, "
                    "created_at, updated_at"
                    ") VALUES ("
                    ":aid, :tid, 'final_video', :pid, 'fast_mode', 'assemble_final', "
                    "1, 0, :sha, 123, 'video/mp4', :obj, 'available', 'Test Final', "
                    "'[]'::jsonb, 'pending', 'unverified', :now, :now)"
                ),
                {
                    "aid": asset_id,
                    "tid": tenant_id,
                    "pid": project_id,
                    "sha": "a" * 64,
                    "obj": f"tenants/{tenant_id}/{project_id}/final.mp4",
                    "now": now,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO media_asset_events (asset_id, event_type, actor_id, payload, created_at) "
                    "VALUES (:aid, 'registered', 'tester', '{}'::jsonb, :now)"
                ),
                {"aid": asset_id, "now": now},
            )

        # Immutable column update must be blocked by trigger.
        with pytest.raises(DBAPIError, match="immutable"):
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE media_assets SET sha256 = :sha WHERE id = :aid"),
                    {"sha": "b" * 64, "aid": asset_id},
                )

        # Physical delete on media_assets must be blocked by trigger.
        with pytest.raises(DBAPIError, match="physically deleted"):
            async with engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM media_assets WHERE id = :aid"),
                    {"aid": asset_id},
                )

        # Append-only media_asset_events update/delete must be blocked.
        with pytest.raises(DBAPIError, match="append-only"):
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE media_asset_events SET actor_id = 'tampered' WHERE asset_id = :aid"),
                    {"aid": asset_id},
                )

        with pytest.raises(DBAPIError, match="append-only"):
            async with engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM media_asset_events WHERE asset_id = :aid"),
                    {"aid": asset_id},
                )

        # Non-missing artifact without sha256/size_bytes must fail CHECK constraint.
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO media_assets ("
                        "id, tenant_id, asset_kind, source_project_id, scene_key, step_key, "
                        "step_revision, artifact_index, sha256, size_bytes, mime_type, "
                        "object_key, storage_status, title, tags, review_verdict, rights_status, "
                        "created_at, updated_at"
                        ") VALUES ("
                        ":aid, :tid, 'video_clip', :pid, 'fast_mode', 'seedance_clips', "
                        "1, 0, NULL, NULL, 'video/mp4', :obj, 'available', 'Bad', "
                        "'[]'::jsonb, 'pending', 'unverified', :now, :now)"
                    ),
                    {
                        "aid": uuid4(),
                        "tid": tenant_id,
                        "pid": project_id,
                        "obj": f"tenants/{tenant_id}/{project_id}/clips/bad.mp4",
                        "now": now,
                    },
                )

        # Missing artifact with NULL sha256 and NULL size_bytes must succeed.
        missing_id = uuid4()
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO media_assets ("
                    "id, tenant_id, asset_kind, source_project_id, scene_key, step_key, "
                    "step_revision, artifact_index, sha256, size_bytes, mime_type, "
                    "object_key, storage_status, title, tags, review_verdict, rights_status, "
                    "created_at, updated_at"
                    ") VALUES ("
                    ":aid, :tid, 'video_clip', :pid, 'fast_mode', 'seedance_clips', "
                    "2, 0, NULL, NULL, 'video/mp4', :obj, 'missing_artifact', 'Missing', "
                    "'[]'::jsonb, 'pending', 'unverified', :now, :now)"
                ),
                {
                    "aid": missing_id,
                    "tid": tenant_id,
                    "pid": project_id,
                    "obj": f"tenants/{tenant_id}/{project_id}/clips/missing.mp4",
                    "now": now,
                },
            )

        # Verify clean downgrade + upgrade to head on the isolated database.
        _run_alembic(db_url, "downgrade", PREV_REVISION)
        _run_alembic(db_url, "upgrade", "head")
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
