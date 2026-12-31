"""Integration tests for cross-process /metrics backed by PostgreSQL (V2-OBS-02)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.session import get_db_session
from app.api import metrics as api_metrics
from app.application import paid_calls_guard
from app.main import create_app
from app.observability import metrics as metrics_module
from app.settings import settings
from tests.integration.conftest import SYNTHETIC_TEST_TENANT_ID


def _metric_value(body: str, metric_line_prefix: str) -> str | None:
    for line in body.splitlines():
        if line.startswith(metric_line_prefix):
            return line.split(" ", 1)[1].strip()
    return None


async def test_metrics_reads_dead_letters_and_worker_failures_from_postgresql(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scrape_token = "w5fix1-pg-metrics-token"
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr(scrape_token))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(paid_calls_guard, "_read_redis_override_sync", lambda: None)
    monkeypatch.setattr(metrics_module, "read_reconciler_heartbeat_age_sync", lambda: 1.0)
    monkeypatch.setattr(metrics_module, "read_worker_task_outcomes_redis_sync", dict)

    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    now = datetime.now(UTC)
    job_id = uuid4()
    job_outbox_id = uuid4()
    proj_id = uuid4()
    proj_outbox_id = uuid4()
    upload_id = uuid4()
    vr_job_id = uuid4()
    vr_outbox_id = uuid4()
    task_name = "app.worker.tasks.w5fix1_cross_proc_fail"

    async with request_session_factory() as s:
        await s.execute(
            text(
                """
                INSERT INTO jobs (id, tenant_id, job_type, idempotency_key, state, input_digest, attempt_count, created_at)
                VALUES (:id, :tid, 'script_generation', :ik, 'failed', :dg, 1, :now)
                """
            ),
            {"id": job_id, "tid": SYNTHETIC_TEST_TENANT_ID, "ik": f"w5fix1-{job_id}", "dg": "a" * 64, "now": now},
        )
        await s.execute(
            text(
                """
                INSERT INTO outbox_events (
                    id, tenant_id, event_type, job_id, task_name, payload, payload_digest,
                    delivery_state, delivery_attempt_count, delivery_cycle_started_at,
                    manual_retry_count, available_at, dead_letter_code, dead_lettered_at, created_at
                ) VALUES (
                    :id, :tid, 'job.dispatch.v1', :jid, :tname, '{}'::jsonb, :dg,
                    'dead', 10, :now, 0, :now, 'OUTBOX_MAX_DELIVERY_ATTEMPTS', :now, :now
                )
                """
            ),
            {"id": job_outbox_id, "tid": SYNTHETIC_TEST_TENANT_ID, "jid": job_id, "tname": task_name, "dg": "b" * 64, "now": now},
        )
        await s.execute(
            text(
                """
                INSERT INTO video_projects (
                    id, tenant_id, fact_binding_mode, selected_fact_ids, excluded_fact_ids,
                    title, scene_key, status, target_duration_seconds, brief, steps,
                    revision, current_step_index, execution_attempt_no, latest_stream_event_seq,
                    assembly_stale, review_stale, created_at, updated_at
                ) VALUES (
                    :id, :tid, 'exempt', '[]'::jsonb, '[]'::jsonb,
                    'W5FIX1 Dead Letter Project', 'product_direct', 'draft', 15, '{}'::jsonb, '[]'::jsonb,
                    1, 0, 0, 0, false, false, :now, :now
                )
                """
            ),
            {"id": proj_id, "tid": SYNTHETIC_TEST_TENANT_ID, "now": now},
        )
        await s.execute(
            text(
                """
                INSERT INTO video_project_outbox_events (
                    id, tenant_id, event_type, project_id, step_key, project_revision,
                    dispatch_seq, task_name, payload, payload_digest,
                    delivery_state, delivery_attempt_count, delivery_cycle_started_at,
                    manual_retry_count, available_at, dead_letter_code, dead_lettered_at, created_at
                ) VALUES (
                    :id, :tid, 'video_project.step.dispatch.v1', :pid, 'strategy', 1,
                    0, :tname, '{}'::jsonb, :dg,
                    'dead', 10, :now, 0, :now, 'OUTBOX_MAX_DELIVERY_ATTEMPTS', :now, :now
                )
                """
            ),
            {"id": proj_outbox_id, "tid": SYNTHETIC_TEST_TENANT_ID, "pid": proj_id, "tname": task_name, "dg": "c" * 64, "now": now},
        )
        await s.execute(
            text(
                """
                INSERT INTO direct_uploads (
                    id, tenant_id, object_key, filename, declared_content_type,
                    declared_size_bytes, max_size_bytes, purpose, storage_backend,
                    signature_nonce, status, sha256, expires_at, created_at, updated_at
                ) VALUES (
                    :id, :tid, :okey, 'ref.mp4', 'video/mp4',
                    1024, 10240, 'reference_video', 'local',
                    :nonce, 'uploaded', :dg, :now, :now, :now
                )
                """
            ),
            {
                "id": upload_id,
                "tid": SYNTHETIC_TEST_TENANT_ID,
                "okey": f"uploads/w5fix1-{upload_id}.mp4",
                "nonce": f"nonce-{upload_id.hex}",
                "dg": "d" * 64,
                "now": now,
            },
        )
        await s.execute(
            text(
                """
                INSERT INTO viral_replication_jobs (
                    id, tenant_id, reference_upload_id, reference_sha256, status,
                    target_duration_seconds, aspect_ratio, language, sell_price_card_version,
                    idempotency_key, created_at, updated_at
                ) VALUES (
                    :id, :tid, :uid, :dg, 'failed',
                    15, '9:16', 'zh-CN', 'sell-provisional-v2',
                    :ik, :now, :now
                )
                """
            ),
            {"id": vr_job_id, "tid": SYNTHETIC_TEST_TENANT_ID, "uid": upload_id, "dg": "e" * 64, "ik": f"w5fix1-vr-{vr_job_id}", "now": now},
        )
        await s.execute(
            text(
                """
                INSERT INTO viral_replication_outbox_events (
                    id, tenant_id, job_id, event_type, task_name, delivery_state,
                    delivery_attempt_count, next_attempt_at, dead_letter_code, dead_lettered_at,
                    created_at, updated_at
                ) VALUES (
                    :id, :tid, :jid, 'viral_replication.decompose.v1', :tname, 'dead',
                    10, :now, 'OUTBOX_MAX_DELIVERY_ATTEMPTS', :now, :now, :now
                )
                """
            ),
            {"id": vr_outbox_id, "tid": SYNTHETIC_TEST_TENANT_ID, "jid": vr_job_id, "tname": task_name, "now": now},
        )
        await s.execute(
            text(
                """
                INSERT INTO worker_dead_letters (
                    id, tenant_id, task_name, entity_type, entity_id,
                    retries, error_code, error_detail, payload, dead_lettered_at
                ) VALUES (
                    :id, :tid, :tname, 'video_project', :pid,
                    3, 'WORKER_FAILED', 'synthetic failure', '{}'::jsonb, :now
                )
                """
            ),
            {"id": uuid4(), "tid": SYNTHETIC_TEST_TENANT_ID, "tname": task_name, "pid": proj_id, "now": now},
        )
        await s.commit()

    app = create_app()

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as req_s:
            yield req_s

    app.dependency_overrides[get_db_session] = override_session
    assert hasattr(api_metrics, "_refresh_pg_metrics")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.get("/metrics", headers={"Authorization": f"Bearer {scrape_token}"})
        assert r1.status_code == 200
        assert _metric_value(r1.text, "sv_agent_outbox_dead_letters_current ") == "3"
        assert (
            f'sv_agent_worker_tasks_total{{task_name="{task_name}",outcome="failure"}} 1'
            in r1.text
        )

        # Simulate manual dead-letter retry moving one row back to pending.
        async with request_session_factory() as s:
            await s.execute(
                text(
                    """
                    UPDATE video_project_outbox_events
                    SET delivery_state = 'pending',
                        delivery_attempt_count = 0,
                        delivery_cycle_started_at = :now,
                        manual_retry_count = 1,
                        last_manual_retry_at = :now,
                        dead_letter_code = NULL,
                        dead_lettered_at = NULL
                    WHERE id = :id
                    """
                ),
                {"id": proj_outbox_id, "now": datetime.now(UTC)},
            )
            await s.commit()

        r2 = await client.get("/metrics", headers={"Authorization": f"Bearer {scrape_token}"})
        assert r2.status_code == 200
        assert _metric_value(r2.text, "sv_agent_outbox_dead_letters_current ") == "2"
        # Repeated scrape does not double-count worker_dead_letters.
        assert (
            f'sv_agent_worker_tasks_total{{task_name="{task_name}",outcome="failure"}} 1'
            in r2.text
        )


async def test_metrics_degrades_gracefully_on_pg_operational_error(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scrape_token = "w5fix1-pg-err-token"
    task_name = "app.worker.tasks.w5fix1_pg_err_preserve"
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr(scrape_token))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(paid_calls_guard, "_read_redis_override_sync", lambda: None)
    monkeypatch.setattr(metrics_module, "read_reconciler_heartbeat_age_sync", lambda: 1.5)
    monkeypatch.setattr(metrics_module, "read_worker_task_outcomes_redis_sync", dict)

    # Seed 1 dead outbox row and 1 worker_dead_letters row to prime previous round values.
    now = datetime.now(UTC)
    proj_id = uuid4()
    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with request_session_factory() as s:
        await s.execute(
            text(
                """
                INSERT INTO video_projects (
                    id, tenant_id, fact_binding_mode, selected_fact_ids, excluded_fact_ids,
                    title, scene_key, status, target_duration_seconds, brief, steps,
                    revision, current_step_index, execution_attempt_no, latest_stream_event_seq,
                    assembly_stale, review_stale, created_at, updated_at
                ) VALUES (
                    :id, :tid, 'exempt', '[]'::jsonb, '[]'::jsonb,
                    'PG Err Prime', 'product_direct', 'draft', 15, '{}'::jsonb, '[]'::jsonb,
                    1, 0, 0, 0, false, false, :now, :now
                )
                """
            ),
            {"id": proj_id, "tid": SYNTHETIC_TEST_TENANT_ID, "now": now},
        )
        await s.execute(
            text(
                """
                INSERT INTO video_project_outbox_events (
                    id, tenant_id, event_type, project_id, step_key, project_revision,
                    dispatch_seq, task_name, payload, payload_digest,
                    delivery_state, delivery_attempt_count, delivery_cycle_started_at,
                    manual_retry_count, available_at, dead_letter_code, dead_lettered_at, created_at
                ) VALUES (
                    :id, :tid, 'video_project.step.dispatch.v1', :pid, 'strategy', 1,
                    0, :tname, '{}'::jsonb, :dg,
                    'dead', 10, :now, 0, :now, 'OUTBOX_MAX_DELIVERY_ATTEMPTS', :now, :now
                )
                """
            ),
            {"id": uuid4(), "tid": SYNTHETIC_TEST_TENANT_ID, "pid": proj_id, "tname": task_name, "dg": "f" * 64, "now": now},
        )
        await s.execute(
            text(
                """
                INSERT INTO worker_dead_letters (
                    id, tenant_id, task_name, entity_type, entity_id,
                    retries, error_code, error_detail, payload, dead_lettered_at
                ) VALUES (
                    :id, :tid, :tname, 'video_project', :pid,
                    3, 'WORKER_FAILED', 'prime failure', '{}'::jsonb, :now
                )
                """
            ),
            {"id": uuid4(), "tid": SYNTHETIC_TEST_TENANT_ID, "tname": task_name, "pid": proj_id, "now": now},
        )
        await s.commit()

    fail_flag = {"on": False}
    teardown_errors: list[Exception] = []

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as req_s:
            orig_scalar = req_s.scalar

            async def _maybe_fail(*args: object, **kwargs: object) -> object:
                if fail_flag["on"]:
                    raise OperationalError("SELECT 1", {}, Exception("pg down"))
                return await orig_scalar(*args, **kwargs)  # type: ignore[arg-type]

            if fail_flag["on"]:
                monkeypatch.setattr(req_s, "scalar", _maybe_fail)
            try:
                yield req_s
            finally:
                try:
                    await req_s.close()
                except Exception as exc:  # noqa: BLE001
                    teardown_errors.append(exc)

    app = create_app()
    app.dependency_overrides[get_db_session] = override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_ok = await client.get("/metrics", headers={"Authorization": f"Bearer {scrape_token}"})
        assert r_ok.status_code == 200
        assert _metric_value(r_ok.text, "sv_agent_outbox_dead_letters_current ") == "1"
        assert (
            f'sv_agent_worker_tasks_total{{task_name="{task_name}",outcome="failure"}} 1'
            in r_ok.text
        )

        fail_flag["on"] = True
        r_err = await client.get("/metrics", headers={"Authorization": f"Bearer {scrape_token}"})
        assert r_err.status_code == 200
        assert _metric_value(r_err.text, "sv_agent_paid_calls_enabled ") == "1"
        assert _metric_value(r_err.text, "sv_agent_outbox_dead_letters_current ") == "1"
        assert (
            f'sv_agent_worker_tasks_total{{task_name="{task_name}",outcome="failure"}} 1'
            in r_err.text
        )
    assert teardown_errors == []


async def test_metrics_degrades_gracefully_on_pg_query_timeout(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scrape_token = "w5fix1-pg-timeout-token"
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr(scrape_token))
    monkeypatch.setattr(settings, "paid_calls_enabled", True)
    monkeypatch.setattr(paid_calls_guard, "_read_redis_override_sync", lambda: None)
    monkeypatch.setattr(metrics_module, "read_reconciler_heartbeat_age_sync", lambda: 2.0)
    monkeypatch.setattr(metrics_module, "read_worker_task_outcomes_redis_sync", dict)

    now = datetime.now(UTC)
    proj_id = uuid4()
    request_session_factory = async_sessionmaker(
        bind=db_session.bind,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with request_session_factory() as s:
        await s.execute(
            text(
                """
                INSERT INTO video_projects (
                    id, tenant_id, fact_binding_mode, selected_fact_ids, excluded_fact_ids,
                    title, scene_key, status, target_duration_seconds, brief, steps,
                    revision, current_step_index, execution_attempt_no, latest_stream_event_seq,
                    assembly_stale, review_stale, created_at, updated_at
                ) VALUES (
                    :id, :tid, 'exempt', '[]'::jsonb, '[]'::jsonb,
                    'PG Timeout Prime', 'product_direct', 'draft', 15, '{}'::jsonb, '[]'::jsonb,
                    1, 0, 0, 0, false, false, :now, :now
                )
                """
            ),
            {"id": proj_id, "tid": SYNTHETIC_TEST_TENANT_ID, "now": now},
        )
        await s.execute(
            text(
                """
                INSERT INTO video_project_outbox_events (
                    id, tenant_id, event_type, project_id, step_key, project_revision,
                    dispatch_seq, task_name, payload, payload_digest,
                    delivery_state, delivery_attempt_count, delivery_cycle_started_at,
                    manual_retry_count, available_at, dead_letter_code, dead_lettered_at, created_at
                ) VALUES (
                    :id, :tid, 'video_project.step.dispatch.v1', :pid, 'strategy', 1,
                    0, 'app.worker.tasks.w5fix1_pg_timeout', '{}'::jsonb, :dg,
                    'dead', 10, :now, 0, :now, 'OUTBOX_MAX_DELIVERY_ATTEMPTS', :now, :now
                )
                """
            ),
            {"id": uuid4(), "tid": SYNTHETIC_TEST_TENANT_ID, "pid": proj_id, "dg": "e" * 64, "now": now},
        )
        await s.commit()

    slow_flag = {"on": False}
    teardown_errors: list[Exception] = []

    async def override_session() -> AsyncIterator[AsyncSession]:
        async with request_session_factory() as req_s:
            orig_scalar = req_s.scalar

            async def _slow_scalar(*args: object, **kwargs: object) -> object:
                if slow_flag["on"]:
                    await asyncio.sleep(0.3)
                return await orig_scalar(*args, **kwargs)  # type: ignore[arg-type]

            if slow_flag["on"]:
                monkeypatch.setattr(req_s, "scalar", _slow_scalar)
            try:
                yield req_s
            finally:
                try:
                    await req_s.close()
                except Exception as exc:  # noqa: BLE001
                    teardown_errors.append(exc)

    app = create_app()
    app.dependency_overrides[get_db_session] = override_session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_ok = await client.get("/metrics", headers={"Authorization": f"Bearer {scrape_token}"})
        assert r_ok.status_code == 200
        assert _metric_value(r_ok.text, "sv_agent_outbox_dead_letters_current ") == "1"

        monkeypatch.setattr(api_metrics, "_PG_METRICS_TIMEOUT_SECONDS", 0.05)
        slow_flag["on"] = True
        r_to = await client.get("/metrics", headers={"Authorization": f"Bearer {scrape_token}"})
        assert r_to.status_code == 200
        assert _metric_value(r_to.text, "sv_agent_paid_calls_enabled ") == "1"
        assert _metric_value(r_to.text, "sv_agent_outbox_dead_letters_current ") == "1"
    assert teardown_errors == []
