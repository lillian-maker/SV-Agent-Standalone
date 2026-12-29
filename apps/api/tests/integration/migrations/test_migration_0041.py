"""Migration 0041 round-trip test: constraints, append-only triggers, and expanded downgrade guard."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

REPO_ROOT = Path(__file__).resolve().parents[5]
API_DIR = REPO_ROOT / "apps" / "api"
PREV_REVISION = "0040_batch_aspect_quotas"
HEAD_REVISION = "0041_avatar_licensing_dubbing"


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


async def test_migration_0041_roundtrip_triggers_and_expanded_downgrade_guards() -> None:
    base_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("REM_DATABASE_URL")
    assert base_url, "TEST_DATABASE_URL is required"
    mig_db = f"rem_test_b9_mig_{uuid4().hex[:8]}"
    admin_url = _derive_db_url(base_url, "postgres")
    mig_url = _derive_db_url(base_url, mig_db)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{mig_db}"'))

        _run_alembic(mig_url, "upgrade", PREV_REVISION)
        _run_alembic(mig_url, "upgrade", HEAD_REVISION)

        # Clean DB round-trip succeeds when all 4 new tables & B9 ledger rows are empty.
        _run_alembic(mig_url, "downgrade", PREV_REVISION)
        _run_alembic(mig_url, "upgrade", HEAD_REVISION)

        now = datetime.now(UTC)
        tid = uuid4()
        plat_id = uuid4()
        audit_id = uuid4()
        eng = create_async_engine(mig_url, poolclass=NullPool)
        try:
            async with eng.begin() as conn:
                await conn.execute(
                    text("INSERT INTO tenants (id, kind, name, status) VALUES (:id, 'organization', 'B9 Mig', 'active')"),
                    {"id": tid},
                )
                await conn.execute(
                    text(
                        "INSERT INTO platform_licensed_talent_assets "
                        "(id, asset_code, subject_type, source_kind, provider_catalog_ref, display_label, "
                        "supported_locales, allowed_shot_kinds, allowed_uses, allowed_regions, excluded_regions, "
                        "rights_status, rights_effective_from, consent_policy_version, consent_method, "
                        "consent_subject_matches_footage, review_status, actor_age_verified_adult, "
                        "ai_disclosure_required, created_by, created_at, updated_at) "
                        "VALUES (:id, 'plat-av-1', 'avatar_likeness', 'platform_stock_licensed', 'ref-1', 'Host A', "
                        "'[\"zh-CN\",\"en-US\"]'::jsonb, '[\"avatar_talking_head\"]'::jsonb, '[\"commercial_ad\"]'::jsonb, "
                        "'[\"CN\",\"US\"]'::jsonb, '[]'::jsonb, 'authorized', :now, 'avatar-rights-v1', "
                        "'vendor_hosted_consent', true, 'approved', true, true, 'ops', :now, :now)"
                    ),
                    {"id": plat_id, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO talent_license_audit_events "
                        "(id, tenant_id, owner_scope, asset_id, action, outcome, actor_id, actor_channel, details, created_at) "
                        "VALUES (:id, :tid, 'platform', :aid, 'created', 'applied', 'ops', 'ops_cli', '{}'::jsonb, :now)"
                    ),
                    {"id": audit_id, "tid": tid, "aid": plat_id, "now": now},
                )

            # Append-only trigger rejects UPDATE and DELETE on audit table.
            for sql in (
                "UPDATE talent_license_audit_events SET action = 'tamper'",
                "DELETE FROM talent_license_audit_events",
            ):
                with pytest.raises(DBAPIError):
                    async with eng.begin() as conn:
                        await conn.execute(text(sql))

            # Downgrade MUST refuse when platform_licensed_talent_assets or audit table has rows.
            proc = _run_alembic_raw(mig_url, "downgrade", PREV_REVISION)
            assert proc.returncode != 0, "Expected downgrade to fail with non-empty B9 governance/audit rows"
            assert "refusing" in (proc.stdout + proc.stderr).lower() or "non-empty" in (proc.stdout + proc.stderr).lower() or "runtimeerror" in (proc.stdout + proc.stderr).lower()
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
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{mig_db}"'))
        await admin_engine.dispose()
