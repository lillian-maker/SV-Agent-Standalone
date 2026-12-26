from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.ops.backfill_task_operating_scope import execute_scope_backfill

from app.adapters.db.sv_agent_models import SvRunRecord
from app.adapters.db.sv_agent_repository import SvAgentRepository
from app.domain.common.canonical import CanonicalJsonVersion, canonical_digest
from app.domain.sv_agent.entities import (
    GoalTrack,
    PerformanceWindow,
    RightsState,
    RunState,
    TargetPlatform,
    Task,
    TaskBrief,
    task_brief_digest_payload,
)
from app.domain.sv_agent.errors import InvalidOperatingScope
from app.domain.sv_agent.runtime_records import ActorKind, ActorStamp

ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"


def _run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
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
    return result


async def _create_temp_db(base_url: str) -> tuple[str, str, str]:
    admin_url = base_url.rsplit("/", 1)[0] + "/postgres"
    db_name = f"rem_mig_m26_{uuid4().hex[:8]}"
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


async def test_migration_0028_roundtrip_backfill_legacy_receipt_and_triggers(
    test_database_url: str,
) -> None:
    admin_url, db_name, tmp_url = await _create_temp_db(test_database_url)
    try:
        _run_alembic(tmp_url, "upgrade", "0027_motion_reference_presets")

        tenant_id = uuid4()
        t_mappable = uuid4()
        t_manual_other = uuid4()
        t_manual_span = uuid4()
        t_manual_uk = uuid4()
        run_inflight = uuid4()
        run_failed = uuid4()
        receipt_id = uuid4()
        event_id = uuid4()
        product_id = uuid4()
        snapshot_id = uuid4()
        now = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)

        # Build a legacy task whose brief carries whitespace so legacy_strip_v1 != strict_v2.
        legacy_brief = TaskBrief.create(
            goal_track=GoalTrack.PRODUCT_REPLICATION,
            decision_question="Legacy   question",
            subject="Legacy subject",
            platform=TargetPlatform.TIKTOK_SHOP,
            market="US",
            language="en-US",
            performance_window=PerformanceWindow(
                start=date(2026, 10, 1),
                end=date(2026, 10, 7),
                timezone="America/Los_Angeles",
            ),
            stop_condition="Stop.",
            initial_rights_state=RightsState.ANALYSIS_ONLY,
        )
        legacy_task = Task.new(legacy_brief, id=t_mappable, created_at=now)
        legacy_cmd_payload = {
            "command_type": "task.create.v1",
            "task_id": legacy_task.id,
            "task_revision": 1,
            "brief": task_brief_digest_payload(
                legacy_brief, version=CanonicalJsonVersion.LEGACY_STRIP_V1
            ),
        }
        legacy_input_digest = canonical_digest(
            legacy_cmd_payload, version=CanonicalJsonVersion.LEGACY_STRIP_V1
        )
        legacy_result_payload = {
            "task_id": str(legacy_task.id),
            "task_revision": 1,
            "event_sequence": 1,
        }
        legacy_result_digest = canonical_digest(
            legacy_result_payload, version=CanonicalJsonVersion.LEGACY_STRIP_V1
        )
        legacy_db_brief = TaskBrief(
            goal_track=GoalTrack.PRODUCT_REPLICATION,
            decision_question="Legacy   question",
            subject="Legacy subject",
            platform=TargetPlatform.TIKTOK,
            market="US",
            language="en-US",
            performance_window=PerformanceWindow(
                start=date(2026, 10, 1),
                end=date(2026, 10, 7),
                timezone="America/Los_Angeles",
            ),
            stop_condition="Stop.",
            initial_rights_state=RightsState.ANALYSIS_ONLY,
            operating_scope=None,
            scope_migration_status="needs_manual_scope",
        )
        legacy_brief_digest = canonical_digest(
            task_brief_digest_payload(legacy_db_brief, version=CanonicalJsonVersion.LEGACY_STRIP_V1),
            version=CanonicalJsonVersion.LEGACY_STRIP_V1,
        )

        engine = create_async_engine(tmp_url)
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO tenants (id, kind, name, status, billing_account_id) "
                        "VALUES (:id, 'personal', 'M26 Mig', 'active', :ba)"
                    ),
                    {"id": tenant_id, "ba": uuid4()},
                )
                for tid, platform, market, p_start, p_end, digest in (
                    (t_mappable, "tiktok", "US", date(2026, 10, 1), date(2026, 10, 7), legacy_brief_digest),
                    (t_manual_other, "other", "US", date(2026, 10, 1), date(2026, 10, 7), "b" * 64),
                    (t_manual_span, "tiktok", "US", date(2024, 1, 1), date(2026, 10, 1), "c" * 64),
                    (t_manual_uk, "tiktok", "EU", date(2026, 10, 1), date(2026, 10, 7), "d" * 64),
                ):
                    await conn.execute(
                        text(
                            "INSERT INTO sv_tasks (id, tenant_id, current_revision, summary, created_at, updated_at) "
                            "VALUES (:id, :tid, 1, '{}'::jsonb, :now, :now)"
                        ),
                        {"id": tid, "tid": tenant_id, "now": now},
                    )
                    await conn.execute(
                        text(
                            "INSERT INTO sv_task_revisions ("
                            "task_id, revision, goal_track, decision_question, subject, "
                            "platform, market, language, performance_start, performance_end, "
                            "performance_timezone, stop_condition, initial_rights_state, brief_digest, created_at"
                            ") VALUES ("
                            ":id, 1, 'product_replication', :dq, :subj, "
                            ":platform, :market, 'en-US', :ps, :pe, "
                            "'America/Los_Angeles', 'Stop.', 'analysis_only', :digest, :now"
                            ")"
                        ),
                        {
                            "id": tid,
                            "dq": "Legacy   question" if tid == t_mappable else "Q",
                            "subj": "Legacy subject" if tid == t_mappable else "S",
                            "platform": platform,
                            "market": market,
                            "ps": p_start,
                            "pe": p_end,
                            "digest": digest,
                            "now": now,
                        },
                    )
                # Pre-seeded legacy receipt for t_mappable (Constraint #3)
                await conn.execute(
                    text(
                        "INSERT INTO sv_command_receipts ("
                        "id, tenant_id, task_id, idempotency_scope, idempotency_key, "
                        "command_type, expected_task_revision, input_digest, "
                        "result_payload, result_digest, created_at"
                        ") VALUES ("
                        ":id, :tid, :task_id, 'sv.task.create.v1', 'legacy-create-key', "
                        "'task.create.v1', NULL, :in_d, CAST(:res AS jsonb), :res_d, :now"
                        ")"
                    ),
                    {
                        "id": receipt_id,
                        "tid": tenant_id,
                        "task_id": t_mappable,
                        "in_d": legacy_input_digest,
                        "res": json.dumps(legacy_result_payload),
                        "res_d": legacy_result_digest,
                        "now": now,
                    },
                )
                await conn.execute(
                    text(
                        "INSERT INTO sv_task_events ("
                        "id, event_sequence, event_type, task_id, task_revision, payload, "
                        "payload_digest, initiated_by_kind, initiated_by_ref, "
                        "executed_by_kind, executed_by_ref, causation_receipt_id, created_at"
                        ") VALUES ("
                        ":id, 1, 'task.created.v1', :task_id, 1, '{}'::jsonb, "
                        ":digest, 'human', 'usr-1', 'agent', 'sv-agent', :rcpt, :now"
                        ")"
                    ),
                    {
                        "id": event_id,
                        "task_id": t_mappable,
                        "digest": "e" * 64,
                        "rcpt": receipt_id,
                        "now": now,
                    },
                )
                # In-flight running run on a needs_manual_scope task (Constraint #4)
                await conn.execute(
                    text(
                        "INSERT INTO sv_runs ("
                        "id, task_id, task_revision, revision, state, "
                        "primary_mechanism, creative_dimension, created_at, updated_at"
                        ") VALUES ("
                        ":id, :tid, 1, 2, 'running', 'experience-pov', 'experience_pov', :now, :now"
                        ")"
                    ),
                    {"id": run_inflight, "tid": t_manual_other, "now": now},
                )
                # Failed terminal run for trigger immutability check (Constraint #5)
                await conn.execute(
                    text(
                        "INSERT INTO sv_runs ("
                        "id, task_id, task_revision, revision, state, "
                        "primary_mechanism, creative_dimension, created_at, updated_at"
                        ") VALUES ("
                        ":id, :tid, 1, 4, 'failed', 'experience-pov', 'experience_pov', :now, :now"
                        ")"
                    ),
                    {"id": run_failed, "tid": t_manual_other, "now": now},
                )
                # Product source & snapshot for PromotionValue check constraint verification
                await conn.execute(
                    text(
                        "INSERT INTO product_sources ("
                        "id, tenant_id, source_type, retrieved_at, content_digest, raw_payload, parse_status"
                        ") VALUES (:id, :tid, 'manual_input', :now, :digest, '{}'::jsonb, 'parsed')"
                    ),
                    {"id": product_id, "tid": tenant_id, "now": now, "digest": "a" * 64},
                )
                await conn.execute(
                    text(
                        "INSERT INTO product_snapshots ("
                        "id, source_id, title, category_path, images, canonical_digest, created_at"
                        ") VALUES (:id, :sid, 'Promo Product', '[]'::jsonb, '[]'::jsonb, :digest, :now)"
                    ),
                    {"id": snapshot_id, "sid": product_id, "digest": "b" * 64, "now": now},
                )
        finally:
            await engine.dispose()

        # Upgrade 0027 -> 0028 (must lose zero rows)
        _run_alembic(tmp_url, "upgrade", "0028_scope_canonical_signoff")

        engine = create_async_engine(tmp_url)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sessions() as session:
                # 1. Dry-run writes nothing
                dry = await execute_scope_backfill(session, dry_run=True)
                await session.rollback()
                assert dry.processed_count == 4
                assert dry.mapped_count == 1
                assert dry.needs_manual_count == 3
                assert dry.audit_run_id is None

            async with sessions() as session, session.begin():
                # 2. First execute maps 1, marks 3 manual, writes immutable audit row
                first = await execute_scope_backfill(session, dry_run=False)
                assert first.mapped_count == 1
                assert first.needs_manual_count == 3
                assert first.audit_run_id is not None

            async with sessions() as session, session.begin():
                # Second execute is idempotent for mapped rows
                second = await execute_scope_backfill(session, dry_run=False)
                assert second.mapped_count == 0
                assert second.skipped_count == 1

            async with sessions() as session:
                # Audit table immutability trigger
                with pytest.raises(DBAPIError):
                    await session.execute(
                        text("UPDATE scope_backfill_audit_runs SET mapped_count = 99")
                    )
                    await session.commit()
                await session.rollback()

                # 3. Constraint #3: Legacy receipt replays idempotently (NOT IdempotencyConflict)
                repo = SvAgentRepository(session, tenant_id=tenant_id)
                replayed = await repo.create_task(
                    legacy_task,
                    idempotency_key="legacy-create-key",
                    initiated_by=ActorStamp(kind=ActorKind.HUMAN, ref="usr-1"),
                    executed_by=ActorStamp(kind=ActorKind.AGENT, ref="sv-agent"),
                )
                assert replayed.replayed is True
                assert replayed.task.id == t_mappable

                # 4. Constraint #4: In-flight run on needs_manual_scope task continues unaffected,
                #    while initiating a new retry run is blocked.
                inflight_row = await session.get(SvRunRecord, run_inflight)
                assert inflight_row is not None
                assert inflight_row.state == RunState.RUNNING.value
                await session.execute(
                    text(
                        "UPDATE sv_runs SET revision = 3, updated_at = :ts WHERE id = :id"
                    ),
                    {"ts": datetime(2026, 10, 1, 11, 0, tzinfo=UTC), "id": run_inflight},
                )
                await session.commit()

                with pytest.raises(InvalidOperatingScope):
                    await repo.create_retry_run(
                        task_id=t_manual_other,
                        failed_run_id=run_failed,
                        idempotency_key="blocked-by-manual-scope",
                        initiated_by=ActorStamp(kind=ActorKind.HUMAN, ref="usr-1"),
                        executed_by=ActorStamp(kind=ActorKind.AGENT, ref="sv-agent"),
                    )
                await session.rollback()

                # 5. Constraint #5: Failed run row rejects even updated_at UPDATE
                with pytest.raises(DBAPIError):
                    await session.execute(
                        text("UPDATE sv_runs SET updated_at = :ts WHERE id = :id"),
                        {"ts": datetime(2026, 10, 1, 12, 0, tzinfo=UTC), "id": run_failed},
                    )
                    await session.commit()
                await session.rollback()

                # 6. PromotionValue PG check constraint unlocked & enforces zero-minor / forbidden
                good_de = {
                    "schema_version": "promotion-v1",
                    "kind": "amount_off",
                    "amount": "19.99",
                    "currency": "EUR",
                    "market": "DE",
                    "channel": "amazon",
                    "timezone": "Europe/Berlin",
                    "effective_from": "2026-08-14T00:00:00+00:00",
                    "effective_to": "2026-08-15T00:00:00+00:00",
                }
                await session.execute(
                    text(
                        "INSERT INTO product_facts ("
                        "id, snapshot_id, claim_type, claim, value, evidence_kind, "
                        "evidence_locator, evidence_excerpt, confidence, status, updated_at"
                        ") VALUES ("
                        ":id, :sid, 'promotion', 'EUR promo', CAST(:val AS jsonb), "
                        "'user_assertion', 'manual', 'excerpt', 1.0, 'confirmed', :now"
                        ")"
                    ),
                    {"id": uuid4(), "sid": snapshot_id, "val": json.dumps(good_de), "now": now},
                )
                await session.commit()

                for bad_val in (
                    {**good_de, "market": "UK"},
                    {**good_de, "channel": "other"},
                    {**good_de, "currency": "JPY", "amount": "100.5"},
                ):
                    with pytest.raises(DBAPIError):
                        await session.execute(
                            text(
                                "INSERT INTO product_facts ("
                                "id, snapshot_id, claim_type, claim, value, evidence_kind, "
                                "evidence_locator, evidence_excerpt, confidence, status, updated_at"
                                ") VALUES ("
                                ":id, :sid, 'promotion', 'Bad promo', CAST(:val AS jsonb), "
                                "'user_assertion', 'manual', 'excerpt', 1.0, 'confirmed', :now"
                                ")"
                            ),
                            {
                                "id": uuid4(),
                                "sid": snapshot_id,
                                "val": json.dumps(bad_val),
                                "now": now,
                            },
                        )
                        await session.commit()
                    await session.rollback()
        finally:
            await engine.dispose()

        # Roundtrip 0028 -> 0027 -> 0028
        _run_alembic(tmp_url, "downgrade", "0027_motion_reference_presets")
        _run_alembic(tmp_url, "upgrade", "0028_scope_canonical_signoff")
    finally:
        await _drop_temp_db(admin_url, db_name)
