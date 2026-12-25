"""Idempotently backfill NULL tenant_id rows using the approved backfill core.

Revision ID: 0023_tenant_backfill_legacy
Revises: 0022_tenant_foundation_expand
Create Date: 2026-12-26

This migration delegates directly to ``tools.ops.backfill_legacy_tenant.execute_backfill``
so production CLI execution and CI/rehearsal migrations execute the exact same
transactional, idempotent logic.

Empty databases (0 NULL rows across all 10 tables) insert no legacy tenant row.

Trigger-locking basis:
    Per PostgreSQL 17 Documentation, SQL Commands "ALTER TABLE" and
    Chapter 13.3 "Explicit Locking" (Table 13.2), ``ALTER TABLE ... DISABLE
    TRIGGER`` / ``ENABLE TRIGGER`` holds a ``SHARE ROW EXCLUSIVE`` table lock
    for the enclosing transaction, so concurrent DML cannot observe a disabled
    trigger and any rollback automatically restores ``pg_trigger.tgenabled``.
"""

import sys
from pathlib import Path

from alembic import op

revision = "0023_tenant_backfill_legacy"
down_revision = "0022_tenant_foundation_expand"
branch_labels = None
depends_on = None


def upgrade() -> None:
    repo_root = str(Path(__file__).resolve().parents[2])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from tools.ops.backfill_legacy_tenant import execute_backfill

    execute_backfill(op.get_bind())


def downgrade() -> None:
    # Intentionally non-destructive: backfilled tenant ownership is preserved
    # during disposable downgrade checks; reverting 0022 drops the tenant_id
    # columns and governance tables.
    pass
