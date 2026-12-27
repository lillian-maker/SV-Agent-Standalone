from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
BASE_REVISION = "0036_delivery_envelopes_ctx"
TARGET_REVISION = "0038_mcp_real_runs_auth_audit"


def _run_alembic(db_url: str, *args: str) -> None:
    env = {**os.environ, "REM_DATABASE_URL": db_url}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "apps/api/alembic.ini", *args],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )


async def _verify_migration_0038(mig_url: str) -> None:
    _run_alembic(mig_url, "upgrade", BASE_REVISION)
    _run_alembic(mig_url, "upgrade", TARGET_REVISION)
    _run_alembic(mig_url, "downgrade", BASE_REVISION)
    _run_alembic(mig_url, "upgrade", TARGET_REVISION)

    tenant_id = uuid4()
    engine = create_async_engine(mig_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO tenants (id, kind, name, status) "
                    "VALUES (:tid, 'organization', 'B6 Mig Tenant', 'active')"
                ),
                {"tid": tenant_id},
            )

            # Verify ON DELETE RESTRICT on all 6 direct tenant MCP tables.
            for tbl in (
                "mcp_api_keys",
                "mcp_key_monthly_usage",
                "mcp_uploads",
                "mcp_quotes",
                "mcp_runs",
                "mcp_appeals",
            ):
                fk_rows = (
                    await conn.execute(
                        text(
                            """
                            SELECT c.conname, c.confdeltype
                            FROM pg_constraint c
                            JOIN pg_class t ON t.oid = c.conrelid
                            WHERE t.relname = :tbl AND c.contype = 'f'
                            """
                        ),
                        {"tbl": tbl},
                    )
                ).all()
                assert fk_rows, f"Expected RESTRICT FKs on {tbl}"
                assert all(r.confdeltype in ("r", b"r") for r in fk_rows), (tbl, fk_rows)

            # Verify 'settled' is NOT in mcp_runs.status CHECK constraint.
            ck_rows = (
                await conn.execute(
                    text(
                        """
                        SELECT pg_get_constraintdef(c.oid) AS cdef
                        FROM pg_constraint c
                        JOIN pg_class t ON t.oid = c.conrelid
                        WHERE t.relname = 'mcp_runs' AND c.conname = 'ck_mcp_runs_status'
                        """
                    )
                )
            ).all()
            assert len(ck_rows) == 1
            assert "'settled'" not in ck_rows[0].cdef

            # Verify mcp_audit_events is append-only (UPDATE and DELETE blocked by trigger).
            audit_id = uuid4()
            await conn.execute(
                text(
                    """
                    INSERT INTO mcp_audit_events (
                        id, request_id, actor_id, credential_path, credential_id,
                        purpose, tenant_id, action, http_status, result, occurred_at
                    ) VALUES (
                        :aid, 'req-mig-1', 'actor-1', 'store_api_key', 'k_mig_01',
                        'external_ai_tool', :tid, 'mcp.tools_list', 200, 'succeeded', NOW()
                    )
                    """
                ),
                {"aid": audit_id, "tid": tenant_id},
            )
            with pytest.raises(DBAPIError, match="append-only"):
                async with conn.begin_nested():
                    await conn.execute(
                        text("UPDATE mcp_audit_events SET result = 'failed' WHERE id = :aid"),
                        {"aid": audit_id},
                    )
            with pytest.raises(DBAPIError, match="append-only"):
                async with conn.begin_nested():
                    await conn.execute(
                        text("DELETE FROM mcp_audit_events WHERE id = :aid"),
                        {"aid": audit_id},
                    )
    finally:
        await engine.dispose()


async def test_migration_0038_roundtrip_restrict_and_audit_trigger(
    test_database_url: str,
) -> None:
    admin_url = make_url(test_database_url).set(database="postgres").render_as_string(
        hide_password=False
    )
    mig_db = f"test_b6_mig0038_{uuid4().hex[:8]}"
    mig_url = make_url(test_database_url).set(database=mig_db).render_as_string(
        hide_password=False
    )

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{mig_db}"'))
        try:
            await _verify_migration_0038(mig_url)
        finally:
            async with admin_engine.connect() as conn:
                await conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) "
                        "FROM pg_stat_activity WHERE datname = :db AND pid <> pg_backend_pid()"
                    ),
                    {"db": mig_db},
                )
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{mig_db}"'))
    finally:
        await admin_engine.dispose()
