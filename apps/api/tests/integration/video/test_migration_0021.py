import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.domain.common.canonical import canonical_digest

REPO_ROOT = Path(__file__).resolve().parents[5]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


def _run_alembic(db_url: str, *args: str) -> None:
    env = dict(os.environ)
    env["REM_DATABASE_URL"] = db_url
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"alembic {' '.join(args)} failed:\n{result.stderr}"


async def test_migration_0021_round_trip_and_guards(test_database_url: str) -> None:
    admin_url = test_database_url.rsplit("/", 1)[0] + "/postgres"
    db_name = f"rem_mig_0021_{uuid4().hex[:8]}"
    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
        tmp_url = test_database_url.rsplit("/", 1)[0] + f"/{db_name}"

        _run_alembic(tmp_url, "upgrade", "0020_paid_submit_safety")
        _run_alembic(tmp_url, "upgrade", "0021_video_project_outbox")
        _run_alembic(tmp_url, "downgrade", "0020_paid_submit_safety")
        _run_alembic(tmp_url, "upgrade", "0021_video_project_outbox")

        tmp_engine = create_async_engine(tmp_url)
        try:
            now = datetime.now(UTC)
            project_id = uuid4()
            outbox_id = uuid4()
            dl_id = uuid4()
            digest = canonical_digest({"project_id": str(project_id)})

            async with tmp_engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO video_projects "
                        "(id, scene_key, title, brief, status, steps, current_step_index, "
                        "revision, created_at, updated_at) "
                        "VALUES (:id, 'product_direct', 't', '{}'::jsonb, 'running', "
                        "'[]'::jsonb, 0, 2, :now, :now)"
                    ),
                    {"id": project_id, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO video_project_outbox_events "
                        "(id, event_type, project_id, step_key, project_revision, "
                        "dispatch_seq, task_name, payload, payload_digest, delivery_state, "
                        "delivery_attempt_count, delivery_cycle_started_at, "
                        "manual_retry_count, available_at, created_at) "
                        "VALUES (:id, 'video_project.step.dispatch.v1', :pid, 'scripts', 2, "
                        "0, 'app.worker.tasks.run_video_project_step', '{}'::jsonb, :digest, "
                        "'pending', 0, :now, 0, :now, :now)"
                    ),
                    {"id": outbox_id, "pid": project_id, "digest": digest, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO worker_dead_letters "
                        "(id, task_name, entity_type, entity_id, retries, error_code, "
                        "error_detail, dead_lettered_at) "
                        "VALUES (:id, 'app.worker.tasks.run_video_project_step', "
                        "'video_project', :pid, 3, 'STEP_RETRY_EXHAUSTED', 'boom', :now)"
                    ),
                    {"id": dl_id, "pid": project_id, "now": now},
                )

            with pytest.raises(DBAPIError, match="immutable"):
                async with tmp_engine.begin() as conn:
                    await conn.execute(
                        text(
                            "UPDATE video_project_outbox_events "
                            "SET step_key = 'other' WHERE id = :id"
                        ),
                        {"id": outbox_id},
                    )

            with pytest.raises(DBAPIError, match="cannot be deleted"):
                async with tmp_engine.begin() as conn:
                    await conn.execute(
                        text("DELETE FROM video_project_outbox_events WHERE id = :id"),
                        {"id": outbox_id},
                    )

            with pytest.raises(DBAPIError, match="append-only"):
                async with tmp_engine.begin() as conn:
                    await conn.execute(
                        text(
                            "UPDATE worker_dead_letters SET error_code = 'X' WHERE id = :id"
                        ),
                        {"id": dl_id},
                    )

            with pytest.raises(DBAPIError, match="append-only"):
                async with tmp_engine.begin() as conn:
                    await conn.execute(
                        text("DELETE FROM worker_dead_letters WHERE id = :id"),
                        {"id": dl_id},
                    )
        finally:
            await tmp_engine.dispose()
    finally:
        async with admin_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": db_name},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        await admin_engine.dispose()
