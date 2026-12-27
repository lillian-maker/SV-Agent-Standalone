from __future__ import annotations

import os
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
BASE_REVISION = "0035_studio_uploads_limits_cap"
TARGET_REVISION = "0036_delivery_envelopes_ctx"


def _run_alembic(db_url: str, *args: str) -> None:
    env = {**os.environ, "REM_DATABASE_URL": db_url}
    result = subprocess.run(
        ["alembic", "-c", "apps/api/alembic.ini", *args],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )


async def _verify_migration_0036(mig_url: str) -> None:
    # First ensure we can upgrade to 0035, seed a pre-0036 row, then upgrade to 0036.
    _run_alembic(mig_url, "upgrade", BASE_REVISION)

    tenant_id = uuid4()
    project_id = uuid4()
    envelope_id = uuid4()

    engine = create_async_engine(mig_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO tenants (id, kind, name, status) "
                    "VALUES (:tid, 'organization', 'Mig Test Tenant', 'active')"
                ),
                {"tid": tenant_id},
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO video_projects (
                        id, tenant_id, scene_key, title, brief, status, steps,
                        current_step_index, revision, created_at, updated_at
                    ) VALUES (
                        :pid, :tid, 'product_direct', 'Legacy Row', '{}'::jsonb, 'draft',
                        '[]'::jsonb, 0, 1, NOW(), NOW()
                    )
                    """
                ),
                {"pid": project_id, "tid": tenant_id},
            )

        # Upgrade to 0036, downgrade back to 0035, and upgrade again to 0036.
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)
        _run_alembic(mig_url, "downgrade", BASE_REVISION)
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)

        async with engine.begin() as conn:
            # Verify ON DELETE RESTRICT FK definitions exist on video_delivery_envelopes.
            fk_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT c.conname, c.confdeltype
                        FROM pg_constraint c
                        JOIN pg_class t ON t.oid = c.conrelid
                        WHERE t.relname = 'video_delivery_envelopes' AND c.contype = 'f'
                        """
                    )
                )
            ).all()
            assert len(fk_rows) == 2
            # PostgreSQL confdeltype 'r' == RESTRICT.
            assert all(row.confdeltype in ("r", b"r") for row in fk_rows)

            # Updating non-context columns on the pre-0036 row must succeed.
            await conn.execute(
                text("UPDATE video_projects SET title = 'Legacy Row Updated' WHERE id = :pid"),
                {"pid": project_id},
            )

            # Updating context_pointers (even from default {} to non-empty) must FAIL.
            with pytest.raises(DBAPIError, match="context_pointers is immutable"):
                async with conn.begin_nested():
                    await conn.execute(
                        text(
                            "UPDATE video_projects SET context_pointers = :ctx WHERE id = :pid"
                        ),
                        {"ctx": '{"case_id":"tampered"}', "pid": project_id},
                    )

            # Insert immutable envelope row.
            await conn.execute(
                text(
                    """
                    INSERT INTO video_delivery_envelopes (
                        id, tenant_id, project_id, artifact_id, stage_id,
                        producer_role_label, schema_ver, version, supersedes_artifact_id,
                        content_hash, evidence_refs, known_unknowns, acceptance_status,
                        context_pointers, assembly_storage_path, created_at
                    ) VALUES (
                        :eid, :tid, :pid, :aid, 'STG-05',
                        '视觉视频与素材生产', 'video-delivery-envelope.v1', 1, NULL,
                        :chash, '[]'::jsonb, '[]'::jsonb, 'pending_review',
                        '{}'::jsonb, 'tenants/x/final.mp4', NOW()
                    )
                    """
                ),
                {
                    "eid": envelope_id,
                    "tid": tenant_id,
                    "pid": project_id,
                    "aid": f"env-{project_id}-v1",
                    "chash": "a" * 64,
                },
            )

            # UPDATE on video_delivery_envelopes must FAIL.
            with pytest.raises(DBAPIError, match="immutable"):
                async with conn.begin_nested():
                    await conn.execute(
                        text(
                            "UPDATE video_delivery_envelopes SET acceptance_status = 'accepted' "
                            "WHERE id = :eid"
                        ),
                        {"eid": envelope_id},
                    )

            # DELETE on video_delivery_envelopes must FAIL.
            with pytest.raises(DBAPIError, match="immutable"):
                async with conn.begin_nested():
                    await conn.execute(
                        text("DELETE FROM video_delivery_envelopes WHERE id = :eid"),
                        {"eid": envelope_id},
                    )
    finally:
        await engine.dispose()


async def test_migration_0036_round_trip_and_immutability_triggers() -> None:
    raw_url = os.environ.get("TEST_DATABASE_URL", "")
    assert raw_url, "TEST_DATABASE_URL must be set for migration tests"
    parsed = make_url(raw_url)
    mig_db = f"rem_mig_0036_{uuid4().hex[:8]}"
    mig_url = parsed.set(database=mig_db).render_as_string(hide_password=False)

    admin_engine = create_async_engine(raw_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as admin_conn:
            await admin_conn.execute(text(f'CREATE DATABASE "{mig_db}"'))
    finally:
        await admin_engine.dispose()

    try:
        await _verify_migration_0036(mig_url)
    finally:
        drop_engine = create_async_engine(raw_url, isolation_level="AUTOCOMMIT")
        try:
            async with drop_engine.connect() as admin_conn:
                await admin_conn.execute(text(f'DROP DATABASE IF EXISTS "{mig_db}" WITH (FORCE)'))
        finally:
            await drop_engine.dispose()
