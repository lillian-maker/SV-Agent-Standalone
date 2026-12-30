"""Migration 0040 round-trip test including existing SSE rows, append-only triggers & safe downgrade."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

REPO_ROOT = Path(__file__).resolve().parents[5]
API_DIR = REPO_ROOT / "apps" / "api"
PREV_REVISION = "0039_viral_replication_runtime"
HEAD_REVISION = "0040_batch_aspect_quotas"


def _run_alembic_raw(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "REM_DATABASE_URL": db_url}
    return subprocess.run(
        ["uv", "run", "--project", str(API_DIR), "alembic", "-c", str(API_DIR / "alembic.ini"), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _run_alembic(db_url: str, *args: str) -> None:
    proc = _run_alembic_raw(db_url, *args)
    assert proc.returncode == 0, f"alembic {args} failed:\n{proc.stdout}\n{proc.stderr}"


def _derive_db_url(base_url: str, db_name: str) -> str:
    prefix, _old = base_url.rsplit("/", 1)
    return f"{prefix}/{db_name}"


async def test_migration_0040_roundtrip_existing_sse_rows_and_append_only_triggers() -> None:
    base_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert base_url, "TEST_DATABASE_URL is required"
    mig_db = f"rem_test_b8_mig_{uuid4().hex[:8]}"
    admin_url = _derive_db_url(base_url, "postgres")
    mig_url = _derive_db_url(base_url, mig_db)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{mig_db}"'))

        _run_alembic(mig_url, "upgrade", PREV_REVISION)

        tid = uuid4()
        pid = uuid4()
        sse_id = uuid4()
        now = datetime.now(UTC)
        eng = create_async_engine(mig_url, poolclass=NullPool)
        try:
            async with eng.begin() as conn:
                await conn.execute(
                    text("INSERT INTO tenants (id, kind, name, status) VALUES (:id, 'organization', 'B8 Mig', 'active')"),
                    {"id": tid},
                )
                await conn.execute(
                    text(
                        "INSERT INTO video_projects (id, tenant_id, scene_key, title, brief, status, steps, "
                        "current_step_index, revision, fact_binding_mode, created_at, updated_at) "
                        "VALUES (:id, :tid, 'fast_mode', 'Existing', '{}'::jsonb, 'draft', '[]'::jsonb, "
                        "0, 1, 'exempt', :now, :now)"
                    ),
                    {"id": pid, "tid": tid, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO tenant_sse_connections (id, tenant_id, project_id, session_id, "
                        "client_ip_hash, connected_at, heartbeat_at, expires_at) "
                        "VALUES (:id, :tid, :pid, :sid, 'hash', :now, :now, :exp)"
                    ),
                    {"id": sse_id, "tid": tid, "pid": pid, "sid": uuid4(), "now": now, "exp": now + timedelta(minutes=5)},
                )
        finally:
            await eng.dispose()

        _run_alembic(mig_url, "upgrade", HEAD_REVISION)
        eng = create_async_engine(mig_url, poolclass=NullPool)
        try:
            async with eng.begin() as conn:
                row = (
                    await conn.execute(
                        text("SELECT project_id, batch_id FROM tenant_sse_connections WHERE id = :id"),
                        {"id": sse_id},
                    )
                ).one()
                assert row[0] == pid and row[1] is None

                prod_id = uuid4()
                snap_id = uuid4()
                batch_id = uuid4()
                await conn.execute(
                    text(
                        "INSERT INTO product_sources (id, tenant_id, source_type, retrieved_at, "
                        "content_digest, raw_payload, parse_status) "
                        "VALUES (:id, :tid, 'manual', :now, :dig, '{}'::jsonb, 'parsed')"
                    ),
                    {"id": prod_id, "tid": tid, "now": now, "dig": "a" * 64},
                )
                await conn.execute(
                    text(
                        "INSERT INTO product_snapshots (id, source_id, title, category_path, images, "
                        "canonical_digest, created_at) "
                        "VALUES (:id, :pid, 'B8 Prod', '[]'::jsonb, '[]'::jsonb, :dig, :now)"
                    ),
                    {"id": snap_id, "pid": prod_id, "dig": "b" * 64, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO video_batches (id, tenant_id, product_id, fact_snapshot_id, title, "
                        "target_duration_seconds, variant_count, sell_price_card_version, created_at, updated_at) "
                        "VALUES (:id, :tid, :prod, :snap, 'Batch', 15, 1, 'sell-provisional-v2', :now, :now)"
                    ),
                    {"id": batch_id, "tid": tid, "prod": prod_id, "snap": snap_id, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO video_batch_stream_events (batch_id, sequence, event_type, payload, occurred_at) "
                        "VALUES (:bid, 1, 'batch.created', '{}'::jsonb, :now)"
                    ),
                    {"bid": batch_id, "now": now},
                )
                pol_id = uuid4()
                await conn.execute(
                    text(
                        "INSERT INTO tenant_quota_policies (id, tenant_id, sequence, updated_by, created_at) "
                        "VALUES (:id, :tid, 1, 'ops', :now)"
                    ),
                    {"id": pol_id, "tid": tid, "now": now},
                )
                aud_id = uuid4()
                await conn.execute(
                    text(
                        "INSERT INTO tenant_quota_audit_events (id, tenant_id, policy_id, actor_id, "
                        "actor_channel, action, new_policy, created_at) "
                        "VALUES (:id, :tid, :pol, 'ops', 'desktop_bearer', 'set_quota', '{}'::jsonb, :now)"
                    ),
                    {"id": aud_id, "tid": tid, "pol": pol_id, "now": now},
                )

            for stmt in (
                "UPDATE video_batch_stream_events SET event_type = 'x' WHERE sequence = 1",
                "UPDATE tenant_quota_policies SET updated_by = 'x' WHERE sequence = 1",
                "DELETE FROM tenant_quota_audit_events",
            ):
                with pytest.raises(DBAPIError):
                    async with eng.begin() as conn:
                        await conn.execute(text(stmt))

            with pytest.raises(DBAPIError):
                async with eng.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO tenant_sse_connections (id, tenant_id, project_id, batch_id, session_id, "
                            "client_ip_hash, connected_at, heartbeat_at, expires_at) "
                            "VALUES (:id, :tid, NULL, NULL, :sid, 'h', :now, :now, :exp)"
                        ),
                        {"id": uuid4(), "tid": tid, "sid": uuid4(), "now": now, "exp": now + timedelta(minutes=1)},
                    )
        finally:
            await eng.dispose()

        # Round-trip downgrade 0040 -> 0039 -> 0040 when no aspect_reframe ledger rows exist,
        # then advance to head before `alembic check` (later revisions such as 0041 follow 0040).
        _run_alembic(mig_url, "downgrade", PREV_REVISION)
        _run_alembic(mig_url, "upgrade", HEAD_REVISION)
        _run_alembic(mig_url, "upgrade", "head")
        _run_alembic(mig_url, "check")
    finally:
        async with admin_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{mig_db}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{mig_db}" WITH (FORCE)'))
        await admin_engine.dispose()


async def test_migration_0040_downgrade_refuses_to_delete_aspect_reframe_ledger() -> None:
    """B8 item #16: downgrade MUST refuse to run (and keep rows intact) if aspect_reframe rows exist."""
    base_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert base_url, "TEST_DATABASE_URL is required"
    mig_db = f"rem_test_b8_mig_refuse_{uuid4().hex[:8]}"
    admin_url = _derive_db_url(base_url, "postgres")
    mig_url = _derive_db_url(base_url, mig_db)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{mig_db}"'))

        _run_alembic(mig_url, "upgrade", HEAD_REVISION)
        tid = uuid4()
        pid = uuid4()
        ledger_id = uuid4()
        now = datetime.now(UTC)
        eng = create_async_engine(mig_url, poolclass=NullPool)
        try:
            async with eng.begin() as conn:
                await conn.execute(
                    text("INSERT INTO tenants (id, kind, name, status) VALUES (:id, 'organization', 'B8 Keep Ledger', 'active')"),
                    {"id": tid},
                )
                await conn.execute(
                    text(
                        "INSERT INTO video_projects (id, tenant_id, scene_key, title, brief, status, steps, "
                        "current_step_index, revision, fact_binding_mode, created_at, updated_at) "
                        "VALUES (:id, :tid, 'fast_mode', 'Child', '{}'::jsonb, 'completed', '[]'::jsonb, "
                        "0, 1, 'exempt', :now, :now)"
                    ),
                    {"id": pid, "tid": tid, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO points_ledger_entries ("
                        "id, tenant_id, reservation_id, idempotency_key, entry_type, scope_type, "
                        "operation, provider, model, price_card_version, pricing_mode, "
                        "live_charge_applied, credits, estimated_cost_cny, cost_per_credit_cny, "
                        "units, outcome, project_id, reporting_mode, metadata, pricing_kind, created_at"
                        ") VALUES ("
                        ":id, :tid, :rid, :idem, 'reserve', 'video_project', "
                        "'aspect_reframe', 'local_ffmpeg', 'ffmpeg-crop-reframe-v1', 'sell-provisional-v2', 'synthetic', "
                        "false, 20, 0, 0, '{}'::jsonb, 'reserved', :pid, 'local', '{}'::jsonb, 'sell', :now"
                        ")"
                    ),
                    {
                        "id": ledger_id,
                        "tid": tid,
                        "rid": uuid4(),
                        "idem": f"keep-ledger:{ledger_id}",
                        "pid": pid,
                        "now": now,
                    },
                )
        finally:
            await eng.dispose()

        proc = _run_alembic_raw(mig_url, "downgrade", PREV_REVISION)
        assert proc.returncode != 0, "Expected downgrade to fail when aspect_reframe ledger row exists"
        assert "aspect_reframe" in (proc.stdout + proc.stderr)
        assert "Refusing to delete" in (proc.stdout + proc.stderr)

        eng = create_async_engine(mig_url, poolclass=NullPool)
        try:
            async with eng.connect() as conn:
                cnt = (
                    await conn.execute(
                        text("SELECT COUNT(*) FROM points_ledger_entries WHERE id = :id"),
                        {"id": ledger_id},
                    )
                ).scalar_one()
                assert cnt == 1
        finally:
            await eng.dispose()
    finally:
        async with admin_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{mig_db}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{mig_db}" WITH (FORCE)'))
        await admin_engine.dispose()
