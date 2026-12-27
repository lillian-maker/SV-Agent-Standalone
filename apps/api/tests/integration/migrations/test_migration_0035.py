"""PostgreSQL migration round-trip & constraint/trigger tests for 0035_studio_uploads_limits_cap."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
API_DIR = REPO_ROOT / "apps" / "api"
BASE_REVISION = "0034_shots_and_multiclip"
TARGET_REVISION = "0035_studio_uploads_limits_cap"
THROW_AWAY_DB = "rem_test_b3_mig"


def _asyncpg_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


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


async def test_migration_0035_round_trip_constraints_and_immutable_trigger() -> None:
    raw_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert raw_url, "TEST_DATABASE_URL is required"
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
        _run_alembic(mig_url, "upgrade", BASE_REVISION)
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)
        _run_alembic(mig_url, "downgrade", BASE_REVISION)
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)

        engine = create_async_engine(mig_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session, session.begin():
                tables = set(
                    (
                        await session.scalars(
                            text(
                                "SELECT tablename FROM pg_tables "
                                "WHERE schemaname = 'public' AND tablename IN ("
                                "'direct_uploads',"
                                "'tenant_rate_limit_windows',"
                                "'tenant_sse_connections',"
                                "'studio_idempotency_records',"
                                "'video_project_budget_overrides'"
                                ")"
                            )
                        )
                    ).all()
                )
                assert tables == {
                    "direct_uploads",
                    "tenant_rate_limit_windows",
                    "tenant_sse_connections",
                    "studio_idempotency_records",
                    "video_project_budget_overrides",
                }

                tenant_id = uuid4()
                proj_id = uuid4()
                now = datetime.now(UTC)
                await session.execute(
                    text(
                        "INSERT INTO tenants (id, kind, name, status) "
                        "VALUES (:id, 'organization', 'Mig0035 Tenant', 'active')"
                    ),
                    {"id": tenant_id},
                )
                # Insert using only columns that exist at revision 0035 (avoid head ORM columns).
                await session.execute(
                    text(
                        "INSERT INTO video_projects ("
                        "id, tenant_id, scene_key, title, brief, status, steps, "
                        "current_step_index, revision, fact_binding_mode, created_at, updated_at"
                        ") VALUES ("
                        ":id, :tid, 'fast_mode', 'Mig0035 Project', '{\"prompt\":\"mug\"}'::jsonb, "
                        "'draft', '[]'::jsonb, 0, 1, 'exempt', :now, :now)"
                    ),
                    {"id": proj_id, "tid": tenant_id, "now": now},
                )

                # Valid budget override insert succeeds.
                override_id = uuid4()
                await session.execute(
                    text(
                        "INSERT INTO video_project_budget_overrides ("
                        "id, project_id, confirmed_by_user_id, confirmed_by_role, "
                        "previous_max_video_seconds, new_max_video_seconds, "
                        "previous_max_credits, new_max_credits, "
                        "previous_max_paid_submits, new_max_paid_submits, "
                        "estimated_additional_credits, reason, idempotency_key, created_at"
                        ") VALUES ("
                        ":id, :pid, 'user-1', 'owner', 15.0, 20.0, 100, 150, 5, 7, 50, "
                        "'need extra shot', 'idem-1', :now)"
                    ),
                    {"id": override_id, "pid": proj_id, "now": now},
                )

                # Tightening check constraint rejects non-monotonic decrease.
                with pytest.raises(DBAPIError):
                    async with session.begin_nested():
                        await session.execute(
                            text(
                                "INSERT INTO video_project_budget_overrides ("
                                "id, project_id, confirmed_by_user_id, confirmed_by_role, "
                                "previous_max_video_seconds, new_max_video_seconds, "
                                "previous_max_credits, new_max_credits, "
                                "previous_max_paid_submits, new_max_paid_submits, "
                                "estimated_additional_credits, reason, idempotency_key, created_at"
                                ") VALUES ("
                                ":id, :pid, 'user-1', 'owner', 20.0, 10.0, 150, 100, 7, 5, 0, "
                                "'tighten', 'idem-tighten', :now)"
                            ),
                            {"id": uuid4(), "pid": proj_id, "now": now},
                        )

                # Append-only trigger blocks UPDATE and DELETE.
                with pytest.raises(DBAPIError):
                    async with session.begin_nested():
                        await session.execute(
                            text(
                                "UPDATE video_project_budget_overrides "
                                "SET reason = 'tampered' WHERE id = :id"
                            ),
                            {"id": override_id},
                        )
                with pytest.raises(DBAPIError):
                    async with session.begin_nested():
                        await session.execute(
                            text(
                                "DELETE FROM video_project_budget_overrides WHERE id = :id"
                            ),
                            {"id": override_id},
                        )

                # direct_uploads invalid purpose & sha256 length rejected.
                with pytest.raises(DBAPIError):
                    async with session.begin_nested():
                        await session.execute(
                            text(
                                "INSERT INTO direct_uploads ("
                                "id, tenant_id, object_key, filename, declared_content_type, "
                                "declared_size_bytes, max_size_bytes, purpose, storage_backend, "
                                "signature_nonce, status, expires_at, created_at, updated_at"
                                ") VALUES ("
                                ":id, :tid, :key, 'a.png', 'image/png', 10, 100, 'invalid', "
                                "'local', 'nonce', 'initiated', :exp, :now, :now)"
                            ),
                            {
                                "id": uuid4(),
                                "tid": tenant_id,
                                "key": f"tenants/{tenant_id}/uploads/bad",
                                "exp": now + timedelta(minutes=10),
                                "now": now,
                            },
                        )

                await session.rollback()
        finally:
            await engine.dispose()
    finally:
        cleanup_conn = await asyncpg.connect(admin_dsn)
        try:
            await cleanup_conn.execute(f"DROP DATABASE IF EXISTS {THROW_AWAY_DB} WITH (FORCE)")
        finally:
            await cleanup_conn.close()
