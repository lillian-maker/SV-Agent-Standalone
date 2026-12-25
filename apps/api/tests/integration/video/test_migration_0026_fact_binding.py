from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"
TARGET_REVISION = "0026_video_project_fact_binding"
PREV_REVISION = "0025_identity_bearer_governance"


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
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )


async def _create_temp_db(base_url: str) -> tuple[str, str, str]:
    admin_url = base_url.rsplit("/", 1)[0] + "/postgres"
    db_name = f"rem_mig_m27_{uuid4().hex[:8]}"
    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        await admin_engine.dispose()
    tmp_url = base_url.rsplit("/", 1)[0] + f"/{db_name}"
    return admin_url, db_name, tmp_url


async def _drop_temp_db(admin_url: str, db_name: str) -> None:
    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": db_name},
            )
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
    finally:
        await admin_engine.dispose()


async def _seed_tenant_product_fact(
    conn: AsyncConnection, *, tenant_id: UUID
) -> tuple[UUID, UUID, UUID]:
    now = datetime.now(UTC)
    source_id = uuid4()
    snapshot_id = uuid4()
    fact_id = uuid4()
    await conn.execute(
        text(
            "INSERT INTO tenants (id, kind, name, status, created_at, updated_at) "
            "VALUES (:id, 'personal', 'Migration Tenant', 'active', :now, :now)"
        ),
        {"id": tenant_id, "now": now},
    )
    await conn.execute(
        text(
            "INSERT INTO product_sources "
            "(id, tenant_id, source_type, retrieved_at, content_digest, raw_payload, parse_status) "
            "VALUES (:id, :tid, 'manual', :now, :digest, '{}'::jsonb, 'parsed')"
        ),
        {"id": source_id, "tid": tenant_id, "now": now, "digest": "a" * 64},
    )
    await conn.execute(
        text(
            "INSERT INTO product_snapshots "
            "(id, source_id, title, category_path, images, canonical_digest, created_at) "
            "VALUES (:id, :sid, 'Demo', '[]'::jsonb, '[]'::jsonb, :digest, :now)"
        ),
        {"id": snapshot_id, "sid": source_id, "digest": "b" * 64, "now": now},
    )
    await conn.execute(
        text(
            "INSERT INTO product_facts "
            "(id, snapshot_id, claim_type, claim, value, evidence_kind, evidence_locator, "
            " evidence_excerpt, confidence, status, updated_at) "
            "VALUES (:id, :snap, 'feature', 'Fast heating', '{}'::jsonb, 'user_assertion', "
            " 'manual-form', 'Spec sheet', :conf, 'confirmed', :now)"
        ),
        {"id": fact_id, "snap": snapshot_id, "conf": Decimal("1.0"), "now": now},
    )
    return source_id, snapshot_id, fact_id


async def test_migration_0026_roundtrip_defaults_trigger_constraints_and_restrict_fk(
    test_database_url: str,
) -> None:
    admin_url, db_name, tmp_url = await _create_temp_db(test_database_url)
    engine = create_async_engine(tmp_url)
    try:
        _run_alembic(tmp_url, "upgrade", PREV_REVISION)

        tenant_id = uuid4()
        legacy_project_id = uuid4()
        bound_id = uuid4()
        now = datetime.now(UTC)

        async with engine.begin() as conn:
            source_id, snapshot_id, fact_id = await _seed_tenant_product_fact(
                conn, tenant_id=tenant_id
            )
            await conn.execute(
                text(
                    "INSERT INTO video_projects "
                    "(id, tenant_id, scene_key, title, brief, status, steps, "
                    " current_step_index, revision, created_at, updated_at) "
                    "VALUES (:id, :tid, 'product_direct', 'Legacy', '{}'::jsonb, 'draft', "
                    " '[]'::jsonb, 0, 1, :now, :now)"
                ),
                {"id": legacy_project_id, "tid": tenant_id, "now": now},
            )

        _run_alembic(tmp_url, "upgrade", TARGET_REVISION)

        async with engine.begin() as conn:
            row = (
                (
                    await conn.execute(
                        text(
                            "SELECT product_id, fact_snapshot_id, fact_binding_mode, "
                            "selected_fact_ids, excluded_fact_ids "
                            "FROM video_projects WHERE id = :id"
                        ),
                        {"id": legacy_project_id},
                    )
                )
                .mappings()
                .one()
            )
            assert row["product_id"] is None
            assert row["fact_snapshot_id"] is None
            assert row["fact_binding_mode"] == "legacy_unbound"
            assert row["selected_fact_ids"] == []
            assert row["excluded_fact_ids"] == []

            trigger_enabled = await conn.scalar(
                text(
                    "SELECT tgenabled::text FROM pg_trigger "
                    "WHERE tgname = 'trg_video_projects_fact_binding_immutable'"
                )
            )
            assert trigger_enabled == "O"

            await conn.execute(
                text(
                    "INSERT INTO video_projects "
                    "(id, tenant_id, product_id, fact_snapshot_id, fact_binding_mode, "
                    " selected_fact_ids, excluded_fact_ids, scene_key, title, brief, "
                    " status, steps, current_step_index, revision, created_at, updated_at) "
                    "VALUES (:id, :tid, :pid, :sid, 'bound', CAST(:sel AS jsonb), '[]'::jsonb, "
                    " 'product_direct', 'Bound', '{}'::jsonb, 'draft', '[]'::jsonb, 0, 1, :now, :now)"
                ),
                {
                    "id": bound_id,
                    "tid": tenant_id,
                    "pid": source_id,
                    "sid": snapshot_id,
                    "sel": f'["{fact_id}"]',
                    "now": now,
                },
            )

        # Immutable trigger rejects updates to any of the 5 binding columns.
        for stmt, params in (
            (
                "UPDATE video_projects SET product_id = :val WHERE id = :id",
                {"val": None, "id": bound_id},
            ),
            (
                "UPDATE video_projects SET fact_snapshot_id = :val WHERE id = :id",
                {"val": None, "id": bound_id},
            ),
            (
                "UPDATE video_projects SET fact_binding_mode = 'exempt' WHERE id = :id",
                {"id": bound_id},
            ),
            (
                "UPDATE video_projects SET selected_fact_ids = '[]'::jsonb WHERE id = :id",
                {"id": bound_id},
            ),
            (
                "UPDATE video_projects SET excluded_fact_ids = CAST(:val AS jsonb) WHERE id = :id",
                {"val": f'["{fact_id}"]', "id": bound_id},
            ),
        ):
            with pytest.raises(DBAPIError, match="immutable"):
                async with engine.begin() as conn:
                    await conn.execute(text(stmt), params)

        # CHECK constraints reject inconsistent states.
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO video_projects "
                        "(id, tenant_id, product_id, fact_snapshot_id, fact_binding_mode, "
                        " selected_fact_ids, excluded_fact_ids, scene_key, title, brief, "
                        " status, steps, current_step_index, revision, created_at, updated_at) "
                        "VALUES (:id, :tid, :pid, :sid, 'bound', '[]'::jsonb, '[]'::jsonb, "
                        " 'product_direct', 'Bad', '{}'::jsonb, 'draft', '[]'::jsonb, 0, 1, :now, :now)"
                    ),
                    {
                        "id": uuid4(),
                        "tid": tenant_id,
                        "pid": source_id,
                        "sid": snapshot_id,
                        "now": now,
                    },
                )

        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO video_projects "
                        "(id, tenant_id, product_id, fact_snapshot_id, fact_binding_mode, "
                        " selected_fact_ids, excluded_fact_ids, scene_key, title, brief, "
                        " status, steps, current_step_index, revision, created_at, updated_at) "
                        "VALUES (:id, :tid, :pid, NULL, 'exempt', '[]'::jsonb, '[]'::jsonb, "
                        " 'fast_mode', 'BadExempt', '{}'::jsonb, 'draft', '[]'::jsonb, 0, 1, :now, :now)"
                    ),
                    {"id": uuid4(), "tid": tenant_id, "pid": source_id, "now": now},
                )

        # ON DELETE RESTRICT is enforced on both FKs; product_snapshots also has an append-only trigger.
        async with engine.begin() as conn:
            del_types = dict(
                (
                    await conn.execute(
                        text(
                            "SELECT conname, confdeltype::text FROM pg_constraint "
                            "WHERE conname IN ("
                            " 'fk_video_projects_product_id',"
                            " 'fk_video_projects_fact_snapshot_id'"
                            ")"
                        )
                    )
                ).all()
            )
            assert del_types == {
                "fk_video_projects_product_id": "r",
                "fk_video_projects_fact_snapshot_id": "r",
            }
        with pytest.raises(DBAPIError, match="append-only"):
            async with engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM product_snapshots WHERE id = :id"), {"id": snapshot_id}
                )
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM product_sources WHERE id = :id"), {"id": source_id}
                )

        # Downgrade removes trigger, function, and columns cleanly.
        _run_alembic(tmp_url, "downgrade", PREV_REVISION)
        async with engine.begin() as conn:
            trig_count = await conn.scalar(
                text(
                    "SELECT COUNT(*) FROM pg_trigger "
                    "WHERE tgname = 'trg_video_projects_fact_binding_immutable'"
                )
            )
            fn_count = await conn.scalar(
                text(
                    "SELECT COUNT(*) FROM pg_proc "
                    "WHERE proname = 'guard_video_projects_fact_binding_immutable'"
                )
            )
            assert trig_count == 0
            assert fn_count == 0

        # Re-upgrade restores everything cleanly.
        _run_alembic(tmp_url, "upgrade", TARGET_REVISION)
        async with engine.begin() as conn:
            trig_count = await conn.scalar(
                text(
                    "SELECT COUNT(*) FROM pg_trigger "
                    "WHERE tgname = 'trg_video_projects_fact_binding_immutable'"
                )
            )
            assert trig_count == 1
    finally:
        await engine.dispose()
        await _drop_temp_db(admin_url, db_name)
