import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

REPO_ROOT = Path(__file__).parents[5]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


def _admin_and_temp_db(suffix: str) -> tuple[str, str]:
    base_url = os.getenv("SV_CONCURRENCY_TEST_DATABASE_URL") or os.getenv("TEST_DATABASE_URL")
    assert base_url is not None, "TEST_DATABASE_URL or SV_CONCURRENCY_TEST_DATABASE_URL is required"
    parsed = make_url(base_url)
    temp_name = f"rem_mig_0020_{suffix}_{uuid4().hex[:8]}"
    admin_url = parsed.set(database="postgres", drivername="postgresql+asyncpg").render_as_string(
        hide_password=False
    )
    temp_async_url = parsed.set(
        database=temp_name, drivername="postgresql+asyncpg"
    ).render_as_string(hide_password=False)
    return admin_url, temp_async_url


def _run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["REM_DATABASE_URL"] = db_url
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


async def _create_db(admin_url: str, temp_async_url: str) -> str:
    db_name = make_url(temp_async_url).database
    assert db_name is not None
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        await engine.dispose()
    return db_name


async def _drop_db(admin_url: str, db_name: str) -> None:
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": db_name},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
    finally:
        await engine.dispose()


async def test_migration_0020_round_trip_and_reconciliation_immutability() -> None:
    admin_url, temp_async_url = _admin_and_temp_db("rt")
    db_name = await _create_db(admin_url, temp_async_url)
    try:
        res = _run_alembic(temp_async_url, "upgrade", "0019_video_project_assets")
        assert res.returncode == 0, res.stderr + res.stdout

        res = _run_alembic(temp_async_url, "upgrade", "0020_paid_submit_safety")
        assert res.returncode == 0, res.stderr + res.stdout

        # Verify video_project_reconciliations append-only trigger rejects UPDATE and DELETE.
        engine = create_async_engine(temp_async_url)
        try:
            project_id = uuid4()
            rec_id = uuid4()
            now = datetime.now(UTC)
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO video_projects "
                        "(id, scene_key, title, brief, status, steps, "
                        "current_step_index, revision, created_at, updated_at) "
                        "VALUES (:id, 'fast_mode', 'Mig Test', '{}'::jsonb, 'failed', "
                        "'[]'::jsonb, 0, 1, :now, :now)"
                    ),
                    {"id": project_id, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO video_project_reconciliations "
                        "(id, project_id, step_key, operation, legacy_attempt_sequence, "
                        "resolution, external_task_id, operator, evidence, request_digest, "
                        "created_at) "
                        "VALUES (:id, :pid, 'seedance_clips', 'video', 1, "
                        "'confirm_not_charged', NULL, 'ops-1', 'checked statement', :digest, :now)"
                    ),
                    {"id": rec_id, "pid": project_id, "digest": "a" * 64, "now": now},
                )
            with pytest.raises(DBAPIError, match="append-only"):
                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            "UPDATE video_project_reconciliations "
                            "SET evidence = 'mutated' WHERE id = :id"
                        ),
                        {"id": rec_id},
                    )
            with pytest.raises(DBAPIError, match="append-only"):
                async with engine.begin() as conn:
                    await conn.execute(
                        text("DELETE FROM video_project_reconciliations WHERE id = :id"),
                        {"id": rec_id},
                    )
        finally:
            await engine.dispose()

        res = _run_alembic(temp_async_url, "downgrade", "0019_video_project_assets")
        assert res.returncode == 0, res.stderr + res.stdout

        res = _run_alembic(temp_async_url, "upgrade", "head")
        assert res.returncode == 0, res.stderr + res.stdout
    finally:
        await _drop_db(admin_url, db_name)


async def test_migration_0020_aborts_losslessly_on_duplicate_historical_attempts() -> None:
    admin_url, temp_async_url = _admin_and_temp_db("dups")
    db_name = await _create_db(admin_url, temp_async_url)
    try:
        res = _run_alembic(temp_async_url, "upgrade", "0019_video_project_assets")
        assert res.returncode == 0, res.stderr + res.stdout

        project_id = uuid4()
        now = datetime.now(UTC)
        engine = create_async_engine(temp_async_url)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO video_projects "
                        "(id, scene_key, title, brief, status, steps, "
                        "current_step_index, revision, created_at, updated_at) "
                        "VALUES (:id, 'fast_mode', 'Dup Test', '{}'::jsonb, 'failed', "
                        "'[]'::jsonb, 0, 1, :now, :now)"
                    ),
                    {"id": project_id, "now": now},
                )
                for _ in range(2):
                    await conn.execute(
                        text(
                            "INSERT INTO video_project_events "
                            "(project_id, event_type, payload, created_at) "
                            "VALUES (:pid, 'video.project.video_submit_attempted', "
                            "'{\"step\":\"seedance_clips\"}'::jsonb, :now)"
                        ),
                        {"pid": project_id, "now": now},
                    )
        finally:
            await engine.dispose()

        res = _run_alembic(temp_async_url, "upgrade", "head")
        assert res.returncode != 0
        combined = res.stderr + res.stdout
        assert "Migration 0020 aborted" in combined
        assert "No historical rows were deleted or modified" in combined
        assert "Reconcile duplicate billing records" in combined

        engine = create_async_engine(temp_async_url)
        try:
            async with engine.connect() as conn:
                count = await conn.scalar(
                    text("SELECT count(*) FROM video_project_events WHERE project_id = :pid"),
                    {"pid": project_id},
                )
                assert count == 2
        finally:
            await engine.dispose()
    finally:
        await _drop_db(admin_url, db_name)
