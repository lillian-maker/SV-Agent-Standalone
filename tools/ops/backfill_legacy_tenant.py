"""Explicit legacy single-tenant backfill core and operator CLI.

This module is the ONLY operational path (alongside migration
``0023_tenant_backfill_legacy``) allowed to reference the fixed fallback
legacy tenant UUID ``00000000-0000-4000-8000-000000000001``. Request and worker
runtime code under ``apps/api/app/`` MUST NEVER import or reference it.

Trigger-locking basis:
    Per PostgreSQL 17 Documentation, SQL Commands "ALTER TABLE" and
    Chapter 13.3 "Explicit Locking" (Table 13.2), ``ALTER TABLE ... DISABLE
    TRIGGER`` and ``ENABLE TRIGGER`` acquire a ``SHARE ROW EXCLUSIVE`` table
    lock held until the end of the enclosing transaction. Concurrent DML
    (``INSERT``/``UPDATE``/``DELETE``) blocks until commit/rollback, so no
    other session can observe a disabled trigger. If the transaction fails or
    rolls back mid-flight, PostgreSQL rolls back the transactional catalog
    update to ``pg_trigger.tgenabled``, leaving triggers enabled.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

LOGGER = logging.getLogger(__name__)

# Allowed ONLY in backfill and migration 0023 paths. Never import from apps/api/app/.
LEGACY_TENANT_FALLBACK_ID = UUID("00000000-0000-4000-8000-000000000001")
LEGACY_TENANT_NAME = "Legacy Single-Tenant Workspace"
LEGACY_TENANT_KIND = "organization"
LEGACY_TENANT_STATUS = "active"

TenantIdSource = Literal["explicit_config", "fixed_fallback"]

ROOT_TENANT_TABLES: tuple[str, ...] = (
    "product_sources",
    "jobs",
    "provider_credentials",
    "video_projects",
    "video_generations",
    "sv_tasks",
)

CHILD_JOIN_TENANT_TABLES: tuple[str, ...] = (
    "outbox_events",
    "video_project_outbox_events",
    "sv_command_receipts",
    "worker_dead_letters",
)

ALL_DIRECT_TENANT_TABLES: tuple[str, ...] = ROOT_TENANT_TABLES + CHILD_JOIN_TENANT_TABLES

# Tables whose BEFORE UPDATE/DELETE trigger blocks backfilling tenant_id.
_TRIGGER_GUARDED_BACKFILL_TABLES: dict[str, str] = {
    "sv_tasks": "trg_sv_tasks_guard",
    "sv_command_receipts": "trg_sv_command_receipts_immutable",
    "worker_dead_letters": "trg_wdl_immutable",
}

_PK_ORDER_BY_TABLE: dict[str, str] = {
    "product_sources": "id",
    "jobs": "id",
    "provider_credentials": "provider_key",
    "video_projects": "id",
    "video_generations": "id",
    "sv_tasks": "id",
    "outbox_events": "id",
    "video_project_outbox_events": "id",
    "sv_command_receipts": "id",
    "worker_dead_letters": "id",
}


@dataclass(frozen=True, slots=True)
class BackfillTableSnapshot:
    table: str
    total_rows: int
    null_tenant_rows: int
    content_digest: str


def resolve_legacy_tenant_id(
    explicit_id: str | UUID | None = None,
) -> tuple[UUID, TenantIdSource]:
    """Resolve the target legacy tenant UUID and record whether it was explicit."""
    raw: str | UUID | None = explicit_id
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        env_raw = os.environ.get("REM_LEGACY_TENANT_ID", "").strip()
        raw = env_raw or None
    if raw is not None:
        parsed = raw if isinstance(raw, UUID) else UUID(str(raw).strip())
        return parsed, "explicit_config"
    LOGGER.warning(
        "REM_LEGACY_TENANT_ID is not set; using fixed fallback legacy tenant UUID %s. "
        "Production runbooks MUST set REM_LEGACY_TENANT_ID explicitly.",
        LEGACY_TENANT_FALLBACK_ID,
    )
    return LEGACY_TENANT_FALLBACK_ID, "fixed_fallback"


def _table_non_tenant_digest(conn: Connection, table: str) -> tuple[int, int, str]:
    order_col = _PK_ORDER_BY_TABLE[table]
    row = conn.execute(
        text(
            f"""
            SELECT
                COUNT(*)::bigint AS total_rows,
                COUNT(*) FILTER (WHERE tenant_id IS NULL)::bigint AS null_rows
            FROM {table}
            """
        )
    ).one()
    total_rows = int(row[0])
    null_rows = int(row[1])
    hasher = hashlib.sha256()
    if total_rows > 0:
        rows = conn.execute(
            text(
                f"""
                SELECT (to_jsonb(t) - 'tenant_id')::text
                FROM {table} AS t
                ORDER BY {order_col}
                """
            )
        )
        for (payload_text,) in rows:
            hasher.update(payload_text.encode("utf-8"))
            hasher.update(b"\n")
    return total_rows, null_rows, hasher.hexdigest()


def _count_orphan_dead_letters(conn: Connection) -> int:
    count = conn.execute(
        text(
            """
            SELECT COUNT(*)::bigint
            FROM worker_dead_letters AS w
            WHERE w.tenant_id IS NULL
              AND (
                (w.entity_type = 'job' AND NOT EXISTS (
                    SELECT 1 FROM jobs AS j WHERE j.id = w.entity_id
                ))
                OR
                (w.entity_type = 'video_project' AND NOT EXISTS (
                    SELECT 1 FROM video_projects AS vp WHERE vp.id = w.entity_id
                ))
                OR w.entity_type NOT IN ('job', 'video_project')
              )
            """
        )
    ).scalar_one()
    return int(count)


def inspect_backfill_state(
    conn: Connection,
    *,
    explicit_tenant_id: str | UUID | None = None,
) -> dict[str, Any]:
    """Read-only dry-run report showing counts, orphans, digests, and UUID source."""
    legacy_tenant_id, source = resolve_legacy_tenant_id(explicit_tenant_id)
    tables: list[dict[str, Any]] = []
    total_null_rows = 0
    for table in ALL_DIRECT_TENANT_TABLES:
        total_rows, null_rows, digest = _table_non_tenant_digest(conn, table)
        total_null_rows += null_rows
        tables.append(
            {
                "table": table,
                "total_rows": total_rows,
                "null_tenant_rows": null_rows,
                "non_tenant_sha256": digest,
            }
        )
    orphan_dead_letters = _count_orphan_dead_letters(conn)
    return {
        "mode": "dry_run",
        "legacy_tenant_id": str(legacy_tenant_id),
        "tenant_id_source": source,
        "total_null_rows": total_null_rows,
        "orphan_worker_dead_letters": orphan_dead_letters,
        "will_create_legacy_tenant": total_null_rows > 0,
        "tables": tables,
    }


def _update_with_optional_trigger_guard(
    conn: Connection,
    *,
    table: str,
    null_rows: int,
    update_sql: str,
    params: dict[str, Any],
) -> int:
    if null_rows == 0:
        return 0
    trigger_name = _TRIGGER_GUARDED_BACKFILL_TABLES.get(table)
    if trigger_name is not None:
        # PostgreSQL 17: ALTER TABLE ... DISABLE/ENABLE TRIGGER holds
        # SHARE ROW EXCLUSIVE lock for the remainder of the current transaction,
        # preventing concurrent DML from seeing the disabled state and reverting
        # pg_trigger.tgenabled automatically on ROLLBACK.
        conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger_name}"))
        try:
            result = conn.execute(text(update_sql), params)
        finally:
            conn.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger_name}"))
    else:
        result = conn.execute(text(update_sql), params)
    return int(result.rowcount or 0)


def execute_backfill(
    conn: Connection,
    *,
    explicit_tenant_id: str | UUID | None = None,
) -> dict[str, Any]:
    """Idempotently backfill NULL tenant_id rows inside the caller's transaction.

    On an empty database (0 NULL rows across all 10 tables), no legacy tenant
    row is created.
    """
    before: dict[str, tuple[int, int, str]] = {}
    total_null_rows = 0
    for table in ALL_DIRECT_TENANT_TABLES:
        total_rows, null_rows, digest = _table_non_tenant_digest(conn, table)
        before[table] = (total_rows, null_rows, digest)
        total_null_rows += null_rows

    if total_null_rows == 0:
        return {
            "mode": "execute",
            "backfilled": False,
            "total_null_rows": 0,
            "updated_rows": {table: 0 for table in ALL_DIRECT_TENANT_TABLES},
            "orphan_worker_dead_letters": 0,
            "tenant_id_source": None,
            "legacy_tenant_id": None,
        }

    legacy_tenant_id, source = resolve_legacy_tenant_id(explicit_tenant_id)
    conn.execute(
        text(
            """
            INSERT INTO tenants (id, kind, name, status)
            VALUES (:tid, :kind, :name, :status)
            ON CONFLICT (id) DO NOTHING
            """
        ),
        {
            "tid": str(legacy_tenant_id),
            "kind": LEGACY_TENANT_KIND,
            "name": LEGACY_TENANT_NAME,
            "status": LEGACY_TENANT_STATUS,
        },
    )

    updated_rows: dict[str, int] = {}
    for table in ROOT_TENANT_TABLES:
        updated_rows[table] = _update_with_optional_trigger_guard(
            conn,
            table=table,
            null_rows=before[table][1],
            update_sql=f"UPDATE {table} SET tenant_id = :tid WHERE tenant_id IS NULL",
            params={"tid": str(legacy_tenant_id)},
        )

    updated_rows["outbox_events"] = _update_with_optional_trigger_guard(
        conn,
        table="outbox_events",
        null_rows=before["outbox_events"][1],
        update_sql="""
            UPDATE outbox_events AS oe
            SET tenant_id = j.tenant_id
            FROM jobs AS j
            WHERE oe.tenant_id IS NULL
              AND j.id = oe.job_id
              AND j.tenant_id IS NOT NULL
        """,
        params={},
    )
    updated_rows["video_project_outbox_events"] = _update_with_optional_trigger_guard(
        conn,
        table="video_project_outbox_events",
        null_rows=before["video_project_outbox_events"][1],
        update_sql="""
            UPDATE video_project_outbox_events AS vpoe
            SET tenant_id = vp.tenant_id
            FROM video_projects AS vp
            WHERE vpoe.tenant_id IS NULL
              AND vp.id = vpoe.project_id
              AND vp.tenant_id IS NOT NULL
        """,
        params={},
    )
    updated_rows["sv_command_receipts"] = _update_with_optional_trigger_guard(
        conn,
        table="sv_command_receipts",
        null_rows=before["sv_command_receipts"][1],
        update_sql="""
            UPDATE sv_command_receipts AS scr
            SET tenant_id = t.tenant_id
            FROM sv_tasks AS t
            WHERE scr.tenant_id IS NULL
              AND t.id = scr.task_id
              AND t.tenant_id IS NOT NULL
        """,
        params={},
    )

    orphan_count = _count_orphan_dead_letters(conn)
    if before["worker_dead_letters"][1] > 0:
        conn.execute(text("ALTER TABLE worker_dead_letters DISABLE TRIGGER trg_wdl_immutable"))
        try:
            job_dl = conn.execute(
                text(
                    """
                    UPDATE worker_dead_letters AS w
                    SET tenant_id = j.tenant_id
                    FROM jobs AS j
                    WHERE w.tenant_id IS NULL
                      AND w.entity_type = 'job'
                      AND j.id = w.entity_id
                      AND j.tenant_id IS NOT NULL
                    """
                )
            )
            proj_dl = conn.execute(
                text(
                    """
                    UPDATE worker_dead_letters AS w
                    SET tenant_id = vp.tenant_id
                    FROM video_projects AS vp
                    WHERE w.tenant_id IS NULL
                      AND w.entity_type = 'video_project'
                      AND vp.id = w.entity_id
                      AND vp.tenant_id IS NOT NULL
                    """
                )
            )
            orphan_dl = conn.execute(
                text(
                    """
                    UPDATE worker_dead_letters
                    SET tenant_id = :tid
                    WHERE tenant_id IS NULL
                    """
                ),
                {"tid": str(legacy_tenant_id)},
            )
            updated_rows["worker_dead_letters"] = int(
                (job_dl.rowcount or 0) + (proj_dl.rowcount or 0) + (orphan_dl.rowcount or 0)
            )
            if (orphan_dl.rowcount or 0) > 0:
                LOGGER.warning(
                    "Assigned %s orphan worker_dead_letters row(s) to legacy tenant %s",
                    orphan_dl.rowcount,
                    legacy_tenant_id,
                )
        finally:
            conn.execute(text("ALTER TABLE worker_dead_letters ENABLE TRIGGER trg_wdl_immutable"))
    else:
        updated_rows["worker_dead_letters"] = 0

    for table in ALL_DIRECT_TENANT_TABLES:
        after_total, after_null, after_digest = _table_non_tenant_digest(conn, table)
        before_total, _before_null, before_digest = before[table]
        if after_null != 0:
            raise RuntimeError(f"Backfill verification failed: {table} still has {after_null} NULL rows")
        if after_total != before_total or after_digest != before_digest:
            raise RuntimeError(
                f"Backfill integrity mismatch on {table}: "
                f"rows {before_total}->{after_total}, digest {before_digest}->{after_digest}"
            )

    return {
        "mode": "execute",
        "backfilled": True,
        "legacy_tenant_id": str(legacy_tenant_id),
        "tenant_id_source": source,
        "total_null_rows": total_null_rows,
        "updated_rows": updated_rows,
        "orphan_worker_dead_letters": orphan_count,
    }


async def _run_cli(args: argparse.Namespace) -> dict[str, Any]:
    database_url = args.database_url or os.environ.get("REM_DATABASE_URL", "").strip()
    if not database_url:
        raise SystemExit("REM_DATABASE_URL or --database-url is required.")
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        if args.dry_run:
            async with engine.connect() as conn:
                return await conn.run_sync(
                    lambda sync_conn: inspect_backfill_state(
                        sync_conn, explicit_tenant_id=args.tenant_id
                    )
                )
        async with engine.begin() as conn:
            return await conn.run_sync(
                lambda sync_conn: execute_backfill(
                    sync_conn, explicit_tenant_id=args.tenant_id
                )
            )
    finally:
        await engine.dispose()


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(
        description="Inspect or execute legacy single-tenant tenant_id backfill."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    parser.add_argument("--tenant-id", default=None)
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args()
    report = asyncio.run(_run_cli(args))
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
