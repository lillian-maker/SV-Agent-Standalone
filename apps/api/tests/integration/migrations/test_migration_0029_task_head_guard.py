from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"
PREV_REVISION = "0028_scope_canonical_signoff"
TARGET_REVISION = "0029_tighten_sv_task_head_guard"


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
    db_name = f"rem_mig_m26b_{uuid4().hex[:8]}"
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


async def _seed_task_with_runs(
    conn: object,
    *,
    tenant_id: UUID,
    task_id: UUID,
    run_ids: tuple[UUID, UUID],
    now: datetime,
) -> None:
    # Typing helper kept local to avoid importing AsyncConnection solely for annotation.
    from sqlalchemy.ext.asyncio import AsyncConnection

    assert isinstance(conn, AsyncConnection)
    await conn.execute(
        text(
            "INSERT INTO sv_tasks (id, tenant_id, current_revision, active_run_id, summary, "
            "created_at, updated_at) "
            'VALUES (:id, :tid, 1, NULL, CAST(\'{"k": "v1"}\' AS jsonb), :now, :now)'
        ),
        {"id": task_id, "tid": tenant_id, "now": now},
    )
    for rev, digest_char in ((1, "a"), (2, "b")):
        await conn.execute(
            text(
                "INSERT INTO sv_task_revisions ("
                "task_id, revision, goal_track, decision_question, subject, "
                "platform, market, language, performance_start, performance_end, "
                "performance_timezone, stop_condition, initial_rights_state, "
                "canonical_version, brief_digest, created_at"
                ") VALUES ("
                ":id, :rev, 'brand_voice_social_resonance', 'Q', 'S', "
                "'tiktok', 'US', 'en-US', :ps, :pe, 'America/Los_Angeles', "
                "'Stop.', 'analysis_only', 'legacy_strip_v1', :digest, :now"
                ")"
            ),
            {
                "id": task_id,
                "rev": rev,
                "ps": date(2026, 10, 1),
                "pe": date(2026, 10, 7),
                "digest": digest_char * 64,
                "now": now,
            },
        )
    for run_id in run_ids:
        await conn.execute(
            text(
                "INSERT INTO sv_runs ("
                "id, task_id, task_revision, revision, state, "
                "primary_mechanism, creative_dimension, created_at, updated_at"
                ") VALUES ("
                ":rid, :tid, 1, 1, 'draft', NULL, NULL, :now, :now"
                ")"
            ),
            {"rid": run_id, "tid": task_id, "now": now},
        )


async def test_migration_0029_tightens_sv_task_head_guard_and_roundtrips(
    test_database_url: str,
) -> None:
    admin_url, db_name, tmp_url = await _create_temp_db(test_database_url)
    try:
        _run_alembic(tmp_url, "upgrade", PREV_REVISION)

        tenant_id = uuid4()
        other_tenant_id = uuid4()
        task_bypass = uuid4()
        bypass_run_1, bypass_run_2 = uuid4(), uuid4()
        task_main = uuid4()
        run_1, run_2 = uuid4(), uuid4()
        now = datetime(2026, 12, 26, 10, 0, tzinfo=UTC)

        engine = create_async_engine(tmp_url)
        try:
            async with engine.begin() as conn:
                for tid, name in ((tenant_id, "M26b Primary"), (other_tenant_id, "M26b Other")):
                    await conn.execute(
                        text(
                            "INSERT INTO tenants (id, kind, name, status, billing_account_id) "
                            "VALUES (:id, 'personal', :name, 'active', :ba)"
                        ),
                        {"id": tid, "name": name, "ba": uuid4()},
                    )
                await conn.execute(
                    text(
                        "ALTER TABLE sv_tasks ADD COLUMN probe_status text NOT NULL DEFAULT 'open'"
                    )
                )
                await _seed_task_with_runs(
                    conn,
                    tenant_id=tenant_id,
                    task_id=task_bypass,
                    run_ids=(bypass_run_1, bypass_run_2),
                    now=now,
                )
                await _seed_task_with_runs(
                    conn,
                    tenant_id=tenant_id,
                    task_id=task_main,
                    run_ids=(run_1, run_2),
                    now=now,
                )
                # Under 0028, changing active_run_id plus an arbitrary extra column
                # without advancing current_revision slips past the shortcut.
                await conn.execute(
                    text(
                        "UPDATE sv_tasks SET active_run_id = :rid, probe_status = 'tampered', "
                        "updated_at = :ts WHERE id = :tid"
                    ),
                    {"rid": bypass_run_1, "ts": now + timedelta(seconds=5), "tid": task_bypass},
                )
                row = (
                    await conn.execute(
                        text(
                            "SELECT current_revision, active_run_id, probe_status "
                            "FROM sv_tasks WHERE id = :tid"
                        ),
                        {"tid": task_bypass},
                    )
                ).one()
                assert row.current_revision == 1
                assert row.active_run_id == bypass_run_1
                assert row.probe_status == "tampered"
        finally:
            await engine.dispose()

        # Upgrade to 0029 and verify tightened trigger behavior (including future columns).
        _run_alembic(tmp_url, "upgrade", TARGET_REVISION)

        engine = create_async_engine(tmp_url)
        try:
            async with engine.begin() as conn:
                t1 = now + timedelta(seconds=10)
                t2 = now + timedelta(seconds=20)
                t3 = now + timedelta(seconds=30)
                t4 = now + timedelta(seconds=40)

                # 1. Only active_run_id (+ updated_at) changed -> allowed (NULL -> run_1, run_1 -> run_2)
                await conn.execute(
                    text(
                        "UPDATE sv_tasks SET active_run_id = :rid, updated_at = :ts WHERE id = :tid"
                    ),
                    {"rid": run_1, "ts": t1, "tid": task_main},
                )
                await conn.execute(
                    text(
                        "UPDATE sv_tasks SET active_run_id = :rid, updated_at = :ts WHERE id = :tid"
                    ),
                    {"rid": run_2, "ts": t2, "tid": task_main},
                )
                row = (
                    await conn.execute(
                        text(
                            "SELECT current_revision, active_run_id, probe_status "
                            "FROM sv_tasks WHERE id = :tid"
                        ),
                        {"tid": task_main},
                    )
                ).one()
                assert row.current_revision == 1
                assert row.active_run_id == run_2
                assert row.probe_status == "open"

                # 2. active_run_id + summary without revision bump -> rejected
                with pytest.raises(DBAPIError, match="sv task revision must advance by one"):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "UPDATE sv_tasks SET active_run_id = :rid, "
                                'summary = CAST(\'{"k": "tampered"}\' AS jsonb), '
                                "updated_at = :ts WHERE id = :tid"
                            ),
                            {"rid": run_1, "ts": t3, "tid": task_main},
                        )

                # 3. active_run_id + extra column without revision bump -> rejected
                with pytest.raises(DBAPIError, match="sv task revision must advance by one"):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "UPDATE sv_tasks SET active_run_id = :rid, "
                                "probe_status = 'tampered', updated_at = :ts WHERE id = :tid"
                            ),
                            {"rid": run_1, "ts": t3, "tid": task_main},
                        )

                # 4. Only updated_at changed (active_run_id unchanged, revision unchanged) -> rejected
                with pytest.raises(DBAPIError, match="sv task revision must advance by one"):
                    async with conn.begin_nested():
                        await conn.execute(
                            text("UPDATE sv_tasks SET updated_at = :ts WHERE id = :tid"),
                            {"ts": t3, "tid": task_main},
                        )

                # 5. Identity immutability (even alongside active_run_id change) -> rejected
                for sql, params in (
                    (
                        (
                            "UPDATE sv_tasks SET id = :new_id, active_run_id = :rid, "
                            "updated_at = :ts WHERE id = :tid"
                        ),
                        {"new_id": uuid4(), "rid": run_1, "ts": t3, "tid": task_main},
                    ),
                    (
                        (
                            "UPDATE sv_tasks SET tenant_id = :other_tid, active_run_id = :rid, "
                            "updated_at = :ts WHERE id = :tid"
                        ),
                        {"other_tid": other_tenant_id, "rid": run_1, "ts": t3, "tid": task_main},
                    ),
                    (
                        (
                            "UPDATE sv_tasks SET created_at = :new_created, active_run_id = :rid, "
                            "updated_at = :ts WHERE id = :tid"
                        ),
                        {
                            "new_created": now - timedelta(minutes=1),
                            "rid": run_1,
                            "ts": t3,
                            "tid": task_main,
                        },
                    ),
                ):
                    with pytest.raises(DBAPIError, match="sv task identity is immutable"):
                        async with conn.begin_nested():
                            await conn.execute(text(sql), params)

                # 6. updated_at moving backwards (alongside active_run_id change) -> rejected
                with pytest.raises(DBAPIError, match="sv task updated_at cannot move backwards"):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "UPDATE sv_tasks SET active_run_id = :rid, updated_at = :ts "
                                "WHERE id = :tid"
                            ),
                            {"rid": run_1, "ts": t1, "tid": task_main},
                        )

                # 7. active_run_id + summary + extra column WITH revision + 1 -> allowed
                await conn.execute(
                    text(
                        "UPDATE sv_tasks SET current_revision = 2, active_run_id = :rid, "
                        'summary = CAST(\'{"k": "v2"}\' AS jsonb), '
                        "probe_status = 'updated', updated_at = :ts WHERE id = :tid"
                    ),
                    {"rid": run_1, "ts": t4, "tid": task_main},
                )
                row = (
                    await conn.execute(
                        text(
                            "SELECT current_revision, active_run_id, summary, probe_status "
                            "FROM sv_tasks WHERE id = :tid"
                        ),
                        {"tid": task_main},
                    )
                ).one()
                assert row.current_revision == 2
                assert row.active_run_id == run_1
                assert row.summary == {"k": "v2"}
                assert row.probe_status == "updated"

                # 8. Revision jump -> rejected
                with pytest.raises(DBAPIError, match="sv task revision must advance by one"):
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "UPDATE sv_tasks SET current_revision = 4, updated_at = :ts "
                                "WHERE id = :tid"
                            ),
                            {"ts": t4 + timedelta(seconds=10), "tid": task_main},
                        )

                # 9. DELETE -> rejected
                with pytest.raises(DBAPIError, match="sv task heads cannot be deleted"):
                    async with conn.begin_nested():
                        await conn.execute(
                            text("DELETE FROM sv_tasks WHERE id = :tid"),
                            {"tid": task_main},
                        )

            # Drop probe column in a fresh transaction after deferred FK triggers settle.
            async with engine.begin() as conn:
                await conn.execute(text("ALTER TABLE sv_tasks DROP COLUMN probe_status"))
        finally:
            await engine.dispose()

        # Roundtrip 0029 -> 0028 -> head and verify function definition at each step
        _run_alembic(tmp_url, "downgrade", PREV_REVISION)
        engine = create_async_engine(tmp_url)
        try:
            async with engine.connect() as conn:
                fn_def = await conn.scalar(
                    text("SELECT pg_get_functiondef('rem_guard_sv_task_head()'::regprocedure)")
                )
                assert isinstance(fn_def, str)
                assert "NEW.summary IS NOT DISTINCT FROM OLD.summary" in fn_def
                assert "to_jsonb" not in fn_def
        finally:
            await engine.dispose()

        _run_alembic(tmp_url, "upgrade", "head")
        engine = create_async_engine(tmp_url)
        try:
            async with engine.connect() as conn:
                fn_def = await conn.scalar(
                    text("SELECT pg_get_functiondef('rem_guard_sv_task_head()'::regprocedure)")
                )
                assert isinstance(fn_def, str)
                assert "to_jsonb(NEW)" in fn_def
                assert "NEW.summary IS NOT DISTINCT FROM OLD.summary" not in fn_def
        finally:
            await engine.dispose()
    finally:
        await _drop_temp_db(admin_url, db_name)
