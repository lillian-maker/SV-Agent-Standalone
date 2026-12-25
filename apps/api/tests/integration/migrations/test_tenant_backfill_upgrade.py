from __future__ import annotations

import logging
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.domain.common.canonical import canonical_digest

REPO_ROOT = Path(__file__).resolve().parents[5]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ops.backfill_legacy_tenant import (
    ALL_DIRECT_TENANT_TABLES,
    LEGACY_TENANT_FALLBACK_ID,
    execute_backfill,
    inspect_backfill_state,
)

ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"
EXPLICIT_LEGACY_ID = UUID("99999999-9999-4999-8999-999999999999")


def _run_alembic(db_url: str, *args: str, env_overrides: dict[str, str] | None = None) -> None:
    env = dict(os.environ)
    env["REM_DATABASE_URL"] = db_url
    env.pop("REM_LEGACY_TENANT_ID", None)
    if env_overrides:
        env.update(env_overrides)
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
    db_name = f"rem_mig_m22_{uuid4().hex[:8]}"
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


async def test_empty_db_roundtrip_fabricates_zero_tenants(test_database_url: str) -> None:
    admin_url, db_name, tmp_url = await _create_temp_db(test_database_url)
    try:
        _run_alembic(tmp_url, "upgrade", "0021_video_project_outbox")
        _run_alembic(tmp_url, "upgrade", "0024_tenant_constraints_contract")

        engine = create_async_engine(tmp_url)
        try:
            async with engine.connect() as conn:
                tenant_count = await conn.scalar(text("SELECT COUNT(*) FROM tenants"))
                assert tenant_count == 0
        finally:
            await engine.dispose()

        _run_alembic(tmp_url, "downgrade", "0021_video_project_outbox")
        _run_alembic(tmp_url, "upgrade", "0024_tenant_constraints_contract")
    finally:
        await _drop_temp_db(admin_url, db_name)


async def test_m1_history_backfill_dry_run_rollback_and_contract(
    test_database_url: str,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_url, db_name, tmp_url = await _create_temp_db(test_database_url)
    try:
        _run_alembic(tmp_url, "upgrade", "0021_video_project_outbox")

        now = datetime.now(UTC)
        source_id = uuid4()
        job_id = uuid4()
        outbox_id = uuid4()
        project_id = uuid4()
        vpoe_id = uuid4()
        vgen_id = uuid4()
        task_id = uuid4()
        receipt_id = uuid4()
        wdl_id = uuid4()
        orphan_wdl_id = uuid4()
        digest = canonical_digest({"mig": "m2-2"})

        tmp_engine = create_async_engine(tmp_url)
        try:
            async with tmp_engine.begin() as conn:
                await conn.execute(
                    text(
                        """
                        INSERT INTO product_sources
                        (id, source_type, retrieved_at, content_digest, raw_payload, parse_status)
                        VALUES (:id, 'manual', :now, :digest, '{}'::jsonb, 'succeeded')
                        """
                    ),
                    {"id": source_id, "now": now, "digest": digest},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO jobs
                        (id, job_type, idempotency_key, state, input_digest, attempt_count)
                        VALUES (:id, 'script_generation', 'leg-job-1', 'queued', :digest, 0)
                        """
                    ),
                    {"id": job_id, "digest": digest},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO outbox_events
                        (id, event_type, job_id, task_name, payload, payload_digest,
                         delivery_state, delivery_attempt_count, delivery_cycle_started_at,
                         available_at)
                        VALUES (:id, 'job.dispatch.v1', :jid, 'app.worker.tasks.generate_script',
                                '{}'::jsonb, :digest, 'pending', 0, :now, :now)
                        """
                    ),
                    {"id": outbox_id, "jid": job_id, "digest": digest, "now": now},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO provider_credentials
                        (provider_key, base_url, model, encrypted_api_key, key_last4,
                         enabled, revision, created_at, updated_at)
                        VALUES ('openai', 'https://api.openai.com/v1', 'gpt-4o-mini',
                                'enc-blob', '9999', true, 1, :now, :now)
                        """
                    ),
                    {"now": now},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO video_projects
                        (id, scene_key, title, brief, status, steps, current_step_index,
                         revision, created_at, updated_at)
                        VALUES (:id, 'fast_mode', 'Legacy Project', '{}'::jsonb, 'running',
                                '[]'::jsonb, 0, 1, :now, :now)
                        """
                    ),
                    {"id": project_id, "now": now},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO video_project_outbox_events
                        (id, event_type, project_id, step_key, project_revision, dispatch_seq,
                         task_name, payload, payload_digest, delivery_state,
                         delivery_attempt_count, delivery_cycle_started_at,
                         manual_retry_count, available_at, created_at)
                        VALUES (:id, 'video_project.step.dispatch.v1', :pid, 'scripts', 1, 0,
                                'app.worker.tasks.run_video_project_step', '{}'::jsonb, :digest,
                                'pending', 0, :now, 0, :now, :now)
                        """
                    ),
                    {"id": vpoe_id, "pid": project_id, "digest": digest, "now": now},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO video_generations
                        (id, idempotency_key, input_digest, scene_key, prompt, model,
                         fallback_model, duration_seconds, resolution, aspect_ratio, audio,
                         status, revision, created_at, updated_at)
                        VALUES (:id, 'leg-vg-1', :digest, 'fast_mode', 'prompt',
                                'minimax-video-h3', 'kling-video-v3', 4, '720p', '9:16',
                                false, 'queued', 1, :now, :now)
                        """
                    ),
                    {"id": vgen_id, "digest": digest, "now": now},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO sv_tasks
                        (id, current_revision, summary, created_at, updated_at)
                        VALUES (:id, 1, '{"subject":"legacy"}'::jsonb, :now, :now)
                        """
                    ),
                    {"id": task_id, "now": now},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO sv_task_revisions
                        (task_id, revision, goal_track, decision_question, subject,
                         platform, market, language, performance_start, performance_end,
                         performance_timezone, stop_condition, initial_rights_state,
                         brief_digest, created_at)
                        VALUES (:tid, 1, 'brand_voice_social_resonance', 'Legacy q?',
                                'legacy', 'tiktok', 'US', 'en-US',
                                DATE '2026-10-01', DATE '2026-10-21',
                                'America/Los_Angeles', 'Stop.', 'unknown', :digest, :now)
                        """
                    ),
                    {"tid": task_id, "digest": digest, "now": now},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO sv_command_receipts
                        (id, task_id, idempotency_scope, idempotency_key, command_type,
                         input_digest, result_payload, result_digest)
                        VALUES (:id, :tid, 'approval.decide.v1', 'leg-rcpt-1',
                                'approval.decide.v1', :digest, '{}'::jsonb, :digest)
                        """
                    ),
                    {"id": receipt_id, "tid": task_id, "digest": digest},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO worker_dead_letters
                        (id, task_name, entity_type, entity_id, retries, error_code,
                         error_detail, dead_lettered_at)
                        VALUES (:id, 'app.worker.tasks.run_video_project_step',
                                'video_project', :pid, 3, 'STEP_RETRY_EXHAUSTED', 'boom', :now)
                        """
                    ),
                    {"id": wdl_id, "pid": project_id, "now": now},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO worker_dead_letters
                        (id, task_name, entity_type, entity_id, retries, error_code,
                         error_detail, dead_lettered_at)
                        VALUES (:id, 'app.worker.tasks.run_video_project_step',
                                'video_project', :missing, 3, 'STEP_RETRY_EXHAUSTED',
                                'orphan', :now)
                        """
                    ),
                    {"id": orphan_wdl_id, "missing": uuid4(), "now": now},
                )
        finally:
            await tmp_engine.dispose()

        # Step 1: expand (0022)
        _run_alembic(tmp_url, "upgrade", "0022_tenant_foundation_expand")

        # Step 2: dry-run tests (fixed_fallback warning + explicit_config)
        monkeypatch.delenv("REM_LEGACY_TENANT_ID", raising=False)
        check_engine = create_async_engine(tmp_url)
        try:
            async with check_engine.connect() as conn:
                with caplog.at_level(logging.WARNING, logger="tools.ops.backfill_legacy_tenant"):
                    fallback_report = await conn.run_sync(inspect_backfill_state)
                assert fallback_report["tenant_id_source"] == "fixed_fallback"
                assert fallback_report["legacy_tenant_id"] == str(LEGACY_TENANT_FALLBACK_ID)
                assert fallback_report["orphan_worker_dead_letters"] == 1
                assert any(
                    str(LEGACY_TENANT_FALLBACK_ID) in rec.message
                    for rec in caplog.records
                    if rec.levelno >= logging.WARNING
                )

                explicit_report = await conn.run_sync(
                    lambda sconn: inspect_backfill_state(
                        sconn, explicit_tenant_id=EXPLICIT_LEGACY_ID
                    )
                )
                assert explicit_report["tenant_id_source"] == "explicit_config"
                assert explicit_report["legacy_tenant_id"] == str(EXPLICIT_LEGACY_ID)

            # Step 3: mid-flight failure after DISABLE TRIGGER leaves all 3 triggers enabled.
            guarded = (
                ("sv_tasks", "trg_sv_tasks_guard"),
                ("sv_command_receipts", "trg_sv_command_receipts_immutable"),
                ("worker_dead_letters", "trg_wdl_immutable"),
            )
            with pytest.raises(RuntimeError, match="simulated mid-flight failure"):
                async with check_engine.begin() as conn:
                    for table, trg in guarded:
                        await conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trg}"))
                    raise RuntimeError("simulated mid-flight failure")

            async with check_engine.connect() as conn:
                for table, trg in guarded:
                    enabled = (
                        await conn.execute(
                            text(
                                """
                                SELECT t.tgenabled::text
                                FROM pg_trigger t
                                JOIN pg_class c ON c.oid = t.tgrelid
                                WHERE c.relname = :tbl AND t.tgname = :trg
                                """
                            ),
                            {"tbl": table, "trg": trg},
                        )
                    ).scalar_one()
                    assert enabled == "O", (
                        f"Trigger {trg} on {table} was not enabled after rollback"
                    )

            # Verify illegal UPDATE is still blocked by each trigger after rollback.
            for sql in (
                f"UPDATE sv_tasks SET current_revision = 99 WHERE id = '{task_id}'",
                f"UPDATE sv_command_receipts SET command_type = 'x' WHERE id = '{receipt_id}'",
                f"UPDATE worker_dead_letters SET error_code = 'X' WHERE id = '{wdl_id}'",
            ):
                with pytest.raises(DBAPIError):
                    async with check_engine.begin() as conn:
                        await conn.execute(text(sql))

            # Step 4: idempotent backfill twice with explicit tenant ID
            async with check_engine.begin() as conn:
                first_run = await conn.run_sync(
                    lambda sconn: execute_backfill(sconn, explicit_tenant_id=EXPLICIT_LEGACY_ID)
                )
            assert first_run["backfilled"] is True
            assert first_run["tenant_id_source"] == "explicit_config"
            async with check_engine.begin() as conn:
                second_run = await conn.run_sync(
                    lambda sconn: execute_backfill(sconn, explicit_tenant_id=EXPLICIT_LEGACY_ID)
                )
            assert second_run["backfilled"] is False
            assert second_run["total_null_rows"] == 0
        finally:
            await check_engine.dispose()

        # Step 5: contract (0023 no-op + 0024 constraints)
        _run_alembic(
            tmp_url,
            "upgrade",
            "0024_tenant_constraints_contract",
            env_overrides={"REM_LEGACY_TENANT_ID": str(EXPLICIT_LEGACY_ID)},
        )

        # Verify post-contract invariants and triggers enabled.
        check_engine = create_async_engine(tmp_url)
        try:
            async with check_engine.connect() as conn:
                for table in ALL_DIRECT_TENANT_TABLES:
                    null_count = (
                        await conn.execute(
                            text(f"SELECT COUNT(*) FROM {table} WHERE tenant_id IS NULL")
                        )
                    ).scalar_one()
                    assert null_count == 0
                    non_matching = (
                        await conn.execute(
                            text(f"SELECT COUNT(*) FROM {table} WHERE tenant_id <> :tid"),
                            {"tid": str(EXPLICIT_LEGACY_ID)},
                        )
                    ).scalar_one()
                    assert non_matching == 0
                after_report = await conn.run_sync(
                    lambda sconn: inspect_backfill_state(
                        sconn, explicit_tenant_id=EXPLICIT_LEGACY_ID
                    )
                )
                before_by_table = {item["table"]: item for item in explicit_report["tables"]}
                for item in after_report["tables"]:
                    prev = before_by_table[item["table"]]
                    assert item["total_rows"] == prev["total_rows"]
                    assert item["non_tenant_sha256"] == prev["non_tenant_sha256"]
                for table, trg in (
                    ("sv_tasks", "trg_sv_tasks_guard"),
                    ("sv_command_receipts", "trg_sv_command_receipts_immutable"),
                    ("worker_dead_letters", "trg_wdl_immutable"),
                ):
                    enabled = (
                        await conn.execute(
                            text(
                                """
                                SELECT t.tgenabled::text
                                FROM pg_trigger t
                                JOIN pg_class c ON c.oid = t.tgrelid
                                WHERE c.relname = :tbl AND t.tgname = :trg
                                """
                            ),
                            {"tbl": table, "trg": trg},
                        )
                    ).scalar_one()
                    assert enabled == "O"
        finally:
            await check_engine.dispose()
    finally:
        await _drop_temp_db(admin_url, db_name)
