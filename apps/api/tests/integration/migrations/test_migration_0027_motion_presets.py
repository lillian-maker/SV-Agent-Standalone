from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"
PREV_REVISION = "0026_video_project_fact_binding"


def _run_alembic(db_url: str, *args: str) -> None:
    env = {**os.environ, "REM_DATABASE_URL": db_url}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, f"alembic {args} failed:\n{result.stdout}\n{result.stderr}"


async def test_migration_0027_roundtrip_zero_seed_and_constraints(
    test_database_url: str,
) -> None:
    base, _dbname = test_database_url.rsplit("/", 1)
    admin_url = f"{base}/postgres"
    disposable_name = f"rem_test_m25_mig_{uuid4().hex[:8]}"
    disposable_url = f"{base}/{disposable_name}"

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{disposable_name}"'))
        try:
            _run_alembic(disposable_url, "upgrade", PREV_REVISION)
            _run_alembic(disposable_url, "upgrade", "head")
            _run_alembic(disposable_url, "downgrade", PREV_REVISION)
            _run_alembic(disposable_url, "upgrade", "head")

            engine = create_async_engine(disposable_url)
            try:
                async with engine.begin() as conn:
                    count = (
                        await conn.execute(text("SELECT count(*) FROM motion_reference_presets"))
                    ).scalar_one()
                    assert count == 0

                    tenant_id = uuid4()
                    await conn.execute(
                        text(
                            """
                            INSERT INTO tenants (id, kind, name, status)
                            VALUES (:id, 'personal', 'Migration Test Tenant', 'active')
                            """
                        ),
                        {"id": tenant_id},
                    )
                    fk_deltype = (
                        await conn.execute(
                            text(
                                """
                                SELECT c.confdeltype::text
                                FROM pg_constraint c
                                JOIN pg_class t ON c.conrelid = t.oid
                                WHERE t.relname = 'motion_reference_presets'
                                  AND c.contype = 'f'
                                """
                            )
                        )
                    ).scalar_one()
                    assert fk_deltype == "r"

                # Reject URL stored in object_key
                with pytest.raises(IntegrityError):
                    async with engine.begin() as conn:
                        await conn.execute(
                            text(
                                """
                                INSERT INTO motion_reference_presets
                                    (id, tenant_id, preset_key, label, object_key,
                                     storage_scope, duration_seconds)
                                VALUES (:id, :tid, 'bad_url', 'Bad', 'https://example.com/v.mp4',
                                        'tenant', 5.0)
                                """
                            ),
                            {"id": uuid4(), "tid": tenant_id},
                        )

                # Reject invalid storage_scope
                with pytest.raises(IntegrityError):
                    async with engine.begin() as conn:
                        await conn.execute(
                            text(
                                """
                                INSERT INTO motion_reference_presets
                                    (id, tenant_id, preset_key, label, object_key,
                                     storage_scope, duration_seconds)
                                VALUES (:id, :tid, 'bad_scope', 'Bad', 'tenants/x/motion-references/a.mp4',
                                        'global', 5.0)
                                """
                            ),
                            {"id": uuid4(), "tid": tenant_id},
                        )

                # Reject duplicate (tenant_id, preset_key)
                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            """
                            INSERT INTO motion_reference_presets
                                (id, tenant_id, preset_key, label, object_key,
                                 storage_scope, duration_seconds)
                            VALUES (:id, :tid, 'dup_key', 'First',
                                    'tenants/x/motion-references/a.mp4', 'tenant', 6.0)
                            """
                        ),
                        {"id": uuid4(), "tid": tenant_id},
                    )
                with pytest.raises(IntegrityError):
                    async with engine.begin() as conn:
                        await conn.execute(
                            text(
                                """
                                INSERT INTO motion_reference_presets
                                    (id, tenant_id, preset_key, label, object_key,
                                     storage_scope, duration_seconds)
                                VALUES (:id, :tid, 'dup_key', 'Second',
                                        'tenants/x/motion-references/b.mp4', 'tenant', 6.0)
                                """
                            ),
                            {"id": uuid4(), "tid": tenant_id},
                        )
            finally:
                await engine.dispose()
        finally:
            async with admin_engine.connect() as conn:
                await conn.execute(
                    text(f'DROP DATABASE IF EXISTS "{disposable_name}" WITH (FORCE)')
                )
    finally:
        await admin_engine.dispose()
