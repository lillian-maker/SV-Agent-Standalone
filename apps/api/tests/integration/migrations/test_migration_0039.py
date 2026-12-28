"""Migration 0039 round-trip test on an isolated disposable PostgreSQL DB (B7 / AD-10)."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
API_DIR = REPO_ROOT / "apps" / "api"
PREV_REVISION = "0038_mcp_real_runs_auth_audit"
TARGET_REVISION = "0039_viral_replication_runtime"


def _run_alembic(db_url: str, *args: str) -> None:
    env = {**os.environ, "REM_DATABASE_URL": db_url}
    proc = subprocess.run(
        ["python", "-m", "alembic", "-c", str(API_DIR / "alembic.ini"), *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"alembic {' '.join(args)} failed:\n{proc.stderr}\n{proc.stdout}"


@pytest.mark.asyncio
async def test_migration_0039_round_trip_preserves_verified_uploads_and_triggers() -> None:
    base_url = os.environ.get("TEST_DATABASE_URL")
    if not base_url:
        pytest.skip("TEST_DATABASE_URL is not set")

    parsed = make_url(base_url)
    mig_db_name = f"rem_test_b7_mig_{uuid4().hex[:8]}"
    admin_url = parsed.set(database="postgres")
    mig_url = parsed.set(database=mig_db_name).render_as_string(hide_password=False)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{mig_db_name}"'))

        # Step 1: migrate to 0038 and insert an existing verified direct_upload row.
        _run_alembic(mig_url, "upgrade", PREV_REVISION)
        tenant_id = uuid4()
        upload_id = uuid4()
        now = datetime.now(UTC)

        engine = create_async_engine(mig_url)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, name, kind, created_at, updated_at) "
                        "VALUES (:id, 'B7 Mig Tenant', 'personal', :now, :now)"
                    ),
                    {"id": tenant_id, "now": now},
                )
                img_upload_id = uuid4()
                await conn.execute(
                    text(
                        "INSERT INTO direct_uploads ("
                        "id, tenant_id, object_key, filename, declared_content_type, "
                        "declared_size_bytes, max_size_bytes, purpose, storage_backend, "
                        "signature_nonce, status, actual_size_bytes, verified_mime_type, "
                        "sha256, expires_at, verified_at, created_at, updated_at"
                        ") VALUES ("
                        ":id, :tid, :key, 'ref.mp4', 'video/mp4', 1024, 2048, "
                        "'reference_video', 'local', 'nonce1', 'verified', 1024, 'video/mp4', "
                        ":sha, :exp, :now, :now, :now)"
                    ),
                    {
                        "id": upload_id,
                        "tid": tenant_id,
                        "key": f"tenants/{tenant_id}/uploads/{upload_id}/ref.mp4",
                        "sha": "a" * 64,
                        "exp": now + timedelta(minutes=15),
                        "now": now,
                    },
                )
                await conn.execute(
                    text(
                        "INSERT INTO direct_uploads ("
                        "id, tenant_id, object_key, filename, declared_content_type, "
                        "declared_size_bytes, max_size_bytes, purpose, storage_backend, "
                        "signature_nonce, status, actual_size_bytes, verified_mime_type, "
                        "sha256, expires_at, verified_at, created_at, updated_at"
                        ") VALUES ("
                        ":id, :tid, :key, 'prod.png', 'image/png', 512, 2048, "
                        "'product_image', 'local', 'nonce2', 'verified', 512, 'image/png', "
                        ":sha, :exp, :now, :now, :now)"
                    ),
                    {
                        "id": img_upload_id,
                        "tid": tenant_id,
                        "key": f"tenants/{tenant_id}/uploads/{img_upload_id}/prod.png",
                        "sha": "d" * 64,
                        "exp": now + timedelta(minutes=15),
                        "now": now,
                    },
                )
        finally:
            await engine.dispose()

        # Step 2: upgrade to 0039 and verify old row intact + immutable triggers block mutations.
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)
        engine = create_async_engine(mig_url)
        try:
            async with engine.begin() as conn:
                status_row = await conn.scalar(
                    text("SELECT status FROM direct_uploads WHERE id = :id"),
                    {"id": upload_id},
                )
                assert status_row == "verified"
                ref_purge_after = await conn.scalar(
                    text("SELECT purge_after FROM direct_uploads WHERE id = :id"),
                    {"id": upload_id},
                )
                img_purge_after = await conn.scalar(
                    text("SELECT purge_after FROM direct_uploads WHERE id = :id"),
                    {"id": img_upload_id},
                )
                assert ref_purge_after is not None
                assert abs((ref_purge_after - (now + timedelta(days=7))).total_seconds()) < 1.0
                assert img_purge_after is None

                # Insert job, contract, and artifact rows.
                job_id = uuid4()
                contract_id = uuid4()
                artifact_id = uuid4()
                await conn.execute(
                    text(
                        "INSERT INTO viral_replication_jobs ("
                        "id, tenant_id, reference_upload_id, reference_sha256, status, "
                        "target_duration_seconds, aspect_ratio, language, sell_price_card_version, "
                        "idempotency_key, created_at, updated_at"
                        ") VALUES ("
                        ":id, :tid, :uid, :sha, 'contract_frozen', 15, '9:16', 'zh-CN', "
                        "'sell-provisional-v2', 'idem-1', :now, :now)"
                    ),
                    {"id": job_id, "tid": tenant_id, "uid": upload_id, "sha": "a" * 64, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO viral_replication_contracts ("
                        "id, job_id, primary_mechanism, selected_component, frozen_components, "
                        "execution_budget, rights_declaration, stop_conditions, selected_fact_ids, "
                        "excluded_fact_ids, unsupported_claims, content_digest, artifact_payload, "
                        "frozen_at"
                        ") VALUES ("
                        ":id, :jid, 'proof-demonstration', 'proof_device', '[]'::jsonb, "
                        "'{}'::jsonb, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, "
                        "'[]'::jsonb, :sha, '{}'::jsonb, :now)"
                    ),
                    {"id": contract_id, "jid": job_id, "sha": "b" * 64, "now": now},
                )
                await conn.execute(
                    text(
                        "INSERT INTO viral_replication_artifacts ("
                        "id, job_id, artifact_type, version, schema_version, content_digest, "
                        "payload, created_at"
                        ") VALUES ("
                        ":id, :jid, 'reference_bundle', 1, 'sv.reference-bundle.v1', :sha, "
                        "'{}'::jsonb, :now)"
                    ),
                    {"id": artifact_id, "jid": job_id, "sha": "c" * 64, "now": now},
                )

                # DB triggers must reject UPDATE and DELETE on frozen contracts & artifacts.
                with pytest.raises(DBAPIError):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "UPDATE viral_replication_contracts "
                                "SET selected_component = 'tampered' WHERE id = :id"
                            ),
                            {"id": contract_id},
                        )
                with pytest.raises(DBAPIError):
                    async with conn.begin_nested():
                        await conn.execute(
                            text("DELETE FROM viral_replication_contracts WHERE id = :id"),
                            {"id": contract_id},
                        )
                with pytest.raises(DBAPIError):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "UPDATE viral_replication_artifacts "
                                "SET payload = '{\"tampered\": true}'::jsonb WHERE id = :id"
                            ),
                            {"id": artifact_id},
                        )
                with pytest.raises(DBAPIError):
                    async with conn.begin_nested():
                        await conn.execute(
                            text("DELETE FROM viral_replication_artifacts WHERE id = :id"),
                            {"id": artifact_id},
                        )
        finally:
            await engine.dispose()

        # Step 3: downgrade to 0038 and upgrade back to 0039.
        _run_alembic(mig_url, "downgrade", PREV_REVISION)
        _run_alembic(mig_url, "upgrade", TARGET_REVISION)
    finally:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{mig_db_name}" WITH (FORCE)'))
        await admin_engine.dispose()
