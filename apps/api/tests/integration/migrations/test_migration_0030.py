"""Integration tests for migration 0030 round-trip, triggers, checks, and legacy upgrade."""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.domain.video.projects import FactBindingMode, VideoProject
from app.domain.video.scenes import SceneKey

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


async def test_migration_0030_roundtrip_triggers_and_legacy_project_upgrade(
    test_database_url: str,
) -> None:
    base, _dbname = test_database_url.rsplit("/", 1)
    admin_url = f"{base}/postgres"
    disposable_name = f"rem_test_m31_mig_{uuid4().hex[:8]}"
    disposable_url = f"{base}/{disposable_name}"

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{disposable_name}"'))
        try:
            # 1. Start at 0029 and seed a legacy tenant + video project (pre-ledger).
            _run_alembic(disposable_url, "upgrade", "0029_tighten_sv_task_head_guard")
            tenant_id = uuid4()
            project_id = uuid4()
            engine = create_async_engine(disposable_url)
            try:
                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO tenants (id, kind, name, status) "
                            "VALUES (:id, 'personal', 'Legacy Tenant', 'active')"
                        ),
                        {"id": tenant_id},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO video_projects ("
                            "id, tenant_id, scene_key, title, brief, status, steps, "
                            "current_step_index, revision, fact_binding_mode, "
                            "selected_fact_ids, excluded_fact_ids, created_at, updated_at"
                            ") VALUES ("
                            ":pid, :tid, 'fast_mode', 'Legacy Project', '{}'::jsonb, 'draft', "
                            "'[]'::jsonb, 0, 1, 'exempt', '[]'::jsonb, '[]'::jsonb, :now, :now"
                            ")"
                        ),
                        {"pid": project_id, "tid": tenant_id, "now": datetime.now(UTC)},
                    )
            finally:
                await engine.dispose()

            # 2. Upgrade to 0030, downgrade back to 0029, re-upgrade to 0030 (full round-trip).
            _run_alembic(disposable_url, "upgrade", "head")
            _run_alembic(disposable_url, "downgrade", "0029_tighten_sv_task_head_guard")
            _run_alembic(disposable_url, "upgrade", "head")

            # 3. Verify legacy project opens cleanly and reports legacy_unpriced.
            engine = create_async_engine(disposable_url)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            try:
                with tenant_scope(tenant_id):
                    async with factory() as session:
                        loaded = await VideoProjectRepository(session).get(project_id)
                        assert loaded is not None
                        assert loaded.title == "Legacy Project"
                        summary = await PointsLedgerRepository(session).get_project_summary(
                            project_id
                        )
                        assert summary.is_legacy_unpriced is True
                        assert summary.pricing_mode == "legacy_unpriced"
                        assert summary.entry_count == 0

                # 4. Verify append-only trigger & synthetic no-live-charge CHECK constraint.
                entry_id = uuid4()
                res_id = uuid4()
                async with engine.begin() as conn:
                    with pytest.raises(DBAPIError):
                        await conn.execute(
                            text(
                                "INSERT INTO points_ledger_entries ("
                                "id, tenant_id, reservation_id, idempotency_key, entry_type, "
                                "scope_type, project_id, operation, provider, model, "
                                "price_card_version, pricing_mode, live_charge_applied, credits, "
                                "estimated_cost_cny, cost_per_credit_cny, outcome"
                                ") VALUES ("
                                ":id, :tid, :rid, 'idem-bad', 'reserve', 'video_project', :pid, "
                                "'video', 'fake', 'pixverse-video-c1', 'synthetic-2026-12-v1', "
                                "'synthetic', true, 10, 0.20, 0.02, 'reserved'"
                                ")"
                            ),
                            {"id": uuid4(), "tid": tenant_id, "rid": uuid4(), "pid": project_id},
                        )

                async with engine.begin() as conn:
                    await conn.execute(
                        text(
                            "INSERT INTO points_ledger_entries ("
                            "id, tenant_id, reservation_id, idempotency_key, entry_type, "
                            "scope_type, project_id, operation, provider, model, "
                            "price_card_version, pricing_mode, live_charge_applied, credits, "
                            "estimated_cost_cny, cost_per_credit_cny, outcome"
                            ") VALUES ("
                            ":id, :tid, :rid, 'idem-ok', 'reserve', 'video_project', :pid, "
                            "'video', 'fake', 'pixverse-video-c1', 'synthetic-2026-12-v1', "
                            "'synthetic', false, 10, 0.20, 0.02, 'reserved'"
                            ")"
                        ),
                        {"id": entry_id, "tid": tenant_id, "rid": res_id, "pid": project_id},
                    )

                with pytest.raises(DBAPIError):
                    async with engine.begin() as conn:
                        await conn.execute(
                            text("UPDATE points_ledger_entries SET credits = 1 WHERE id = :id"),
                            {"id": entry_id},
                        )

                with pytest.raises(DBAPIError):
                    async with engine.begin() as conn:
                        await conn.execute(
                            text("DELETE FROM points_ledger_entries WHERE id = :id"),
                            {"id": entry_id},
                        )

                # Confirm the synthetic reserve row is intact.
                async with engine.connect() as conn:
                    credits = await conn.scalar(
                        text("SELECT credits FROM points_ledger_entries WHERE id = :id"),
                        {"id": entry_id},
                    )
                    assert credits == 10
            finally:
                await engine.dispose()
        finally:
            async with admin_engine.connect() as conn:
                await conn.execute(
                    text(
                        f'SELECT pg_terminate_backend(pid) FROM pg_stat_activity '
                        f"WHERE datname = '{disposable_name}' AND pid <> pg_backend_pid()"
                    )
                )
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{disposable_name}"'))
    finally:
        await admin_engine.dispose()
    # Silence unused imports if ruff checks strictly.
    assert FactBindingMode.EXEMPT.value == "exempt"
    assert VideoProject is not None
    assert SceneKey.FAST_MODE.value == "fast_mode"
