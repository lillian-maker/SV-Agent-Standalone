"""TDD integration test for migration 0037_credits_sell_card_managed round-trip & triggers."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
API_ROOT = REPO_ROOT / "apps" / "api"
PREV_REVISION = "0036_delivery_envelopes_ctx"
TARGET_REVISION = "0037_credits_sell_card_managed"
THROW_AWAY_DB = "rem_test_b4_mig"


def _asyncpg_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _run_alembic(db_url: str, *args: str) -> None:
    env = {**os.environ, "REM_DATABASE_URL": db_url, "DATABASE_URL": db_url}
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(API_ROOT / "alembic.ini"), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"alembic {' '.join(args)} failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
        )


@pytest.mark.asyncio
async def test_migration_0037_roundtrip_triggers_and_schema() -> None:
    raw_url = os.environ["TEST_DATABASE_URL"]
    base_url = raw_url.rsplit("/", 1)[0]
    mig_url = f"{base_url}/{THROW_AWAY_DB}"
    admin_dsn = _asyncpg_dsn(f"{base_url}/postgres")

    admin_conn = await asyncpg.connect(admin_dsn)
    try:
        await admin_conn.execute(f"DROP DATABASE IF EXISTS {THROW_AWAY_DB} WITH (FORCE)")
        await admin_conn.execute(f"CREATE DATABASE {THROW_AWAY_DB}")
    finally:
        await admin_conn.close()

    try:
        _run_alembic(mig_url, "upgrade", PREV_REVISION)
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)

        engine = create_async_engine(mig_url)
        try:
            async with engine.begin() as conn:
                # Verify revision head
                rev = await conn.scalar(text("SELECT version_num FROM alembic_version"))
                assert rev == TARGET_REVISION

                # Verify platform_managed_credentials has NO tenant_id and NO key_last4 columns
                cols = set(
                    (
                        await conn.scalars(
                            text(
                                "SELECT column_name FROM information_schema.columns "
                                "WHERE table_name = 'platform_managed_credentials'"
                            )
                        )
                    ).all()
                )
                assert "provider_key" in cols
                assert "encrypted_api_key" in cols
                assert "tenant_id" not in cols
                assert "key_last4" not in cols

                # Verify credit_waiver_entries append-only trigger blocks UPDATE and DELETE
                tenant_id = uuid4()
                waiver_id = uuid4()
                res_id = uuid4()
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, kind, name, status) "
                        "VALUES (:id, 'personal', 'mig0037', 'active')"
                    ),
                    {"id": tenant_id},
                )
                await conn.execute(
                    text(
                        "INSERT INTO credit_waiver_entries "
                        "(id, tenant_id, original_reservation_id, credits, price_card_version, "
                        "waiver_status, waiver_reason_code) "
                        "VALUES (:id, :tid, :rid, 100, 'sell-provisional-v1', 'waived', "
                        "'WAIVER_TECH_REVIEW_FAILED')"
                    ),
                    {"id": waiver_id, "tid": tenant_id, "rid": res_id},
                )
                # Verify append-only transition to 'reinstated' is accepted on same reservation
                await conn.execute(
                    text(
                        "INSERT INTO credit_waiver_entries "
                        "(id, tenant_id, original_reservation_id, credits, price_card_version, "
                        "waiver_status, waiver_reason_code) "
                        "VALUES (:id, :tid, :rid, 100, 'sell-provisional-v1', 'reinstated', "
                        "'WAIVER_REINSTATED_ON_REUSE')"
                    ),
                    {"id": uuid4(), "tid": tenant_id, "rid": res_id},
                )
            with pytest.raises(DBAPIError, match="append-only"):
                async with engine.begin() as conn:
                    await conn.execute(
                        text("UPDATE credit_waiver_entries SET credits = 0 WHERE id = :id"),
                        {"id": waiver_id},
                    )
            with pytest.raises(DBAPIError, match="append-only"):
                async with engine.begin() as conn:
                    await conn.execute(
                        text("DELETE FROM credit_waiver_entries WHERE id = :id"),
                        {"id": waiver_id},
                    )
        finally:
            await engine.dispose()

        # Full downgrade -> upgrade round-trip on the isolated throwaway DB
        _run_alembic(mig_url, "downgrade", PREV_REVISION)
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)
    finally:
        cleanup_conn = await asyncpg.connect(admin_dsn)
        try:
            await cleanup_conn.execute(f"DROP DATABASE IF EXISTS {THROW_AWAY_DB} WITH (FORCE)")
        finally:
            await cleanup_conn.close()
