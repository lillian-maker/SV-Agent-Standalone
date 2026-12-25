from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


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


async def test_migration_0025_roundtrip_and_immutable_triggers(
    test_database_url: str,
) -> None:
    # Build an isolated disposable DB URL from TEST_DATABASE_URL on the same server.
    base, _dbname = test_database_url.rsplit("/", 1)
    admin_url = f"{base}/postgres"
    disposable_name = f"rem_test_m23_mig_{uuid4().hex[:8]}"
    disposable_url = f"{base}/{disposable_name}"

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{disposable_name}"'))
        try:
            _run_alembic(disposable_url, "upgrade", "0024_tenant_constraints_contract")
            _run_alembic(disposable_url, "upgrade", "head")
            _run_alembic(disposable_url, "downgrade", "0024_tenant_constraints_contract")
            _run_alembic(disposable_url, "upgrade", "head")

            engine = create_async_engine(disposable_url)
            try:
                async with engine.begin() as conn:
                    tomb_id = uuid4()
                    await conn.execute(
                        text(
                            """
                            INSERT INTO account_deletion_tombstones
                                (id, user_id, issuer, subject_hash)
                            VALUES (:id, 'usr-mig-test', 'https://auth.example.test', :h)
                            """
                        ),
                        {"id": tomb_id, "h": "a" * 64},
                    )
                    audit_id = uuid4()
                    await conn.execute(
                        text(
                            """
                            INSERT INTO identity_audit_events
                                (id, event_type, issuer, sub_hash, email_verified,
                                 ip_hash, device_hash, ua_hash, decision, reason)
                            VALUES (:id, 'desktop.identity.auto_provisioned',
                                    'https://auth.example.test', :h, true,
                                    :h, :h, :h, 'provisioned', 'test')
                            """
                        ),
                        {"id": audit_id, "h": "b" * 64},
                    )

                for stmt in (
                    f"UPDATE account_deletion_tombstones SET reason = 'account_deleted' WHERE id = '{tomb_id}'",
                    f"DELETE FROM account_deletion_tombstones WHERE id = '{tomb_id}'",
                    f"UPDATE identity_audit_events SET reason = 'tampered' WHERE id = '{audit_id}'",
                    f"DELETE FROM identity_audit_events WHERE id = '{audit_id}'",
                ):
                    with pytest.raises(DBAPIError, match="immutable"):
                        async with engine.begin() as conn:
                            await conn.execute(text(stmt))
            finally:
                await engine.dispose()
        finally:
            async with admin_engine.connect() as conn:
                await conn.execute(
                    text(
                        f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        f"WHERE datname = '{disposable_name}' AND pid <> pg_backend_pid()"
                    )
                )
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{disposable_name}"'))
    finally:
        await admin_engine.dispose()
