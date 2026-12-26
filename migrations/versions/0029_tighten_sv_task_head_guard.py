"""Tighten rem_guard_sv_task_head active_run_id shortcut to reject any other column change.

Revision ID: 0029_tighten_sv_task_head_guard
Revises: 0028_scope_canonical_signoff
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0029_tighten_sv_task_head_guard"
down_revision: str | None = "0028_scope_canonical_signoff"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_TASK_HEAD_GUARD = """
CREATE OR REPLACE FUNCTION rem_guard_sv_task_head() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'sv task heads cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'sv task identity is immutable';
    END IF;
    IF NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'sv task updated_at cannot move backwards';
    END IF;
    IF NEW.current_revision = OLD.current_revision
       AND NEW.active_run_id IS DISTINCT FROM OLD.active_run_id
       AND (to_jsonb(NEW) - 'active_run_id' - 'updated_at')
           = (to_jsonb(OLD) - 'active_run_id' - 'updated_at') THEN
        RETURN NEW;
    END IF;
    IF NEW.current_revision <> OLD.current_revision + 1 THEN
        RAISE EXCEPTION 'sv task revision must advance by one';
    END IF;
    RETURN NEW;
END;
$$;
"""

_PREVIOUS_TASK_HEAD_GUARD = """
CREATE OR REPLACE FUNCTION rem_guard_sv_task_head() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'sv task heads cannot be deleted';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'sv task identity is immutable';
    END IF;
    IF NEW.updated_at < OLD.updated_at THEN
        RAISE EXCEPTION 'sv task updated_at cannot move backwards';
    END IF;
    IF NEW.current_revision = OLD.current_revision
       AND NEW.summary IS NOT DISTINCT FROM OLD.summary
       AND NEW.active_run_id IS DISTINCT FROM OLD.active_run_id THEN
        RETURN NEW;
    END IF;
    IF NEW.current_revision <> OLD.current_revision + 1 THEN
        RAISE EXCEPTION 'sv task revision must advance by one';
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.execute(_NEW_TASK_HEAD_GUARD)


def downgrade() -> None:
    op.execute(_PREVIOUS_TASK_HEAD_GUARD)
