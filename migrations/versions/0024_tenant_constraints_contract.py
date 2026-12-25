"""Contract tenant_id columns to NOT NULL + RESTRICT FK and scope uniqueness by tenant.

Revision ID: 0024_tenant_constraints_contract
Revises: 0023_tenant_backfill_legacy
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op

revision = "0024_tenant_constraints_contract"
down_revision = "0023_tenant_backfill_legacy"
branch_labels = None
depends_on = None

_DIRECT_TABLES: tuple[str, ...] = (
    "product_sources",
    "jobs",
    "outbox_events",
    "provider_credentials",
    "video_projects",
    "video_project_outbox_events",
    "worker_dead_letters",
    "video_generations",
    "sv_tasks",
    "sv_command_receipts",
)

_LINEAGE_COLS_NEW = [
    "task_id",
    "source_ref_type",
    "source_ref_id",
    "source_version",
    "target_ref_type",
    "target_ref_id",
    "target_version",
    "relation_type",
    "verification_digest",
]

_LINEAGE_COLS_OLD = _LINEAGE_COLS_NEW[1:]


def _install_upgraded_guards() -> None:
    op.execute(
        """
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
            IF NEW.current_revision <> OLD.current_revision + 1 THEN
                RAISE EXCEPTION 'sv task revision must advance by one';
            END IF;
            IF NEW.updated_at < OLD.updated_at THEN
                RAISE EXCEPTION 'sv task updated_at cannot move backwards';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_guard_outbox_event() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'outbox events cannot be deleted';
            END IF;
            IF OLD.id IS DISTINCT FROM NEW.id
               OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.event_type IS DISTINCT FROM NEW.event_type
               OR OLD.job_id IS DISTINCT FROM NEW.job_id
               OR OLD.task_name IS DISTINCT FROM NEW.task_name
               OR OLD.payload IS DISTINCT FROM NEW.payload
               OR OLD.payload_digest IS DISTINCT FROM NEW.payload_digest
               OR OLD.created_at IS DISTINCT FROM NEW.created_at THEN
                RAISE EXCEPTION 'outbox event intent is immutable';
            END IF;
            IF OLD.delivery_state = 'published' AND NEW.delivery_state <> 'published' THEN
                RAISE EXCEPTION 'published outbox events cannot be reopened';
            END IF;
            IF OLD.delivery_state = 'dead' AND NEW.delivery_state = 'pending' THEN
                IF NEW.manual_retry_count <> OLD.manual_retry_count + 1
                   OR NEW.delivery_attempt_count <> 0
                   OR NEW.delivery_cycle_started_at < OLD.delivery_cycle_started_at
                   OR NEW.last_manual_retry_at IS NULL THEN
                    RAISE EXCEPTION 'dead outbox event requires a new manual retry cycle';
                END IF;
            ELSIF OLD.delivery_state = 'dead' AND NEW.delivery_state <> 'dead' THEN
                RAISE EXCEPTION 'dead outbox events can only be manually requeued';
            ELSIF OLD.delivery_state <> 'dead'
                  AND (NEW.manual_retry_count <> OLD.manual_retry_count
                       OR NEW.delivery_cycle_started_at <> OLD.delivery_cycle_started_at
                       OR NEW.last_manual_retry_at IS DISTINCT FROM OLD.last_manual_retry_at) THEN
                RAISE EXCEPTION 'outbox retry cycle can change only after dead letter';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_guard_video_project_outbox_event() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'video project outbox events cannot be deleted';
            END IF;
            IF OLD.id IS DISTINCT FROM NEW.id
               OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.event_type IS DISTINCT FROM NEW.event_type
               OR OLD.project_id IS DISTINCT FROM NEW.project_id
               OR OLD.step_key IS DISTINCT FROM NEW.step_key
               OR OLD.project_revision IS DISTINCT FROM NEW.project_revision
               OR OLD.dispatch_seq IS DISTINCT FROM NEW.dispatch_seq
               OR OLD.task_name IS DISTINCT FROM NEW.task_name
               OR OLD.payload IS DISTINCT FROM NEW.payload
               OR OLD.payload_digest IS DISTINCT FROM NEW.payload_digest
               OR OLD.created_at IS DISTINCT FROM NEW.created_at THEN
                RAISE EXCEPTION 'video project outbox event intent is immutable';
            END IF;
            IF OLD.delivery_state = 'published' AND NEW.delivery_state <> 'published' THEN
                RAISE EXCEPTION 'published video project outbox events cannot be reopened';
            END IF;
            IF OLD.delivery_state = 'dead' AND NEW.delivery_state = 'pending' THEN
                IF NEW.manual_retry_count <> OLD.manual_retry_count + 1
                   OR NEW.delivery_attempt_count <> 0
                   OR NEW.delivery_cycle_started_at < OLD.delivery_cycle_started_at
                   OR NEW.last_manual_retry_at IS NULL THEN
                    RAISE EXCEPTION 'dead video project outbox event requires a new manual retry cycle';
                END IF;
            ELSIF OLD.delivery_state = 'dead' AND NEW.delivery_state <> 'dead' THEN
                RAISE EXCEPTION 'dead video project outbox events can only be manually requeued';
            ELSIF OLD.delivery_state <> 'dead'
                  AND (NEW.manual_retry_count <> OLD.manual_retry_count
                       OR NEW.delivery_cycle_started_at <> OLD.delivery_cycle_started_at
                       OR NEW.last_manual_retry_at IS DISTINCT FROM OLD.last_manual_retry_at) THEN
                RAISE EXCEPTION 'video project outbox retry cycle can change only after dead letter';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )


def _restore_previous_guards() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_guard_sv_task_head() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'sv task heads cannot be deleted';
            END IF;
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'sv task identity is immutable';
            END IF;
            IF NEW.current_revision <> OLD.current_revision + 1 THEN
                RAISE EXCEPTION 'sv task revision must advance by one';
            END IF;
            IF NEW.updated_at < OLD.updated_at THEN
                RAISE EXCEPTION 'sv task updated_at cannot move backwards';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_guard_outbox_event() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'outbox events cannot be deleted';
            END IF;
            IF OLD.id IS DISTINCT FROM NEW.id
               OR OLD.event_type IS DISTINCT FROM NEW.event_type
               OR OLD.job_id IS DISTINCT FROM NEW.job_id
               OR OLD.task_name IS DISTINCT FROM NEW.task_name
               OR OLD.payload IS DISTINCT FROM NEW.payload
               OR OLD.payload_digest IS DISTINCT FROM NEW.payload_digest
               OR OLD.created_at IS DISTINCT FROM NEW.created_at THEN
                RAISE EXCEPTION 'outbox event intent is immutable';
            END IF;
            IF OLD.delivery_state = 'published' AND NEW.delivery_state <> 'published' THEN
                RAISE EXCEPTION 'published outbox events cannot be reopened';
            END IF;
            IF OLD.delivery_state = 'dead' AND NEW.delivery_state = 'pending' THEN
                IF NEW.manual_retry_count <> OLD.manual_retry_count + 1
                   OR NEW.delivery_attempt_count <> 0
                   OR NEW.delivery_cycle_started_at < OLD.delivery_cycle_started_at
                   OR NEW.last_manual_retry_at IS NULL THEN
                    RAISE EXCEPTION 'dead outbox event requires a new manual retry cycle';
                END IF;
            ELSIF OLD.delivery_state = 'dead' AND NEW.delivery_state <> 'dead' THEN
                RAISE EXCEPTION 'dead outbox events can only be manually requeued';
            ELSIF OLD.delivery_state <> 'dead'
                  AND (NEW.manual_retry_count <> OLD.manual_retry_count
                       OR NEW.delivery_cycle_started_at <> OLD.delivery_cycle_started_at
                       OR NEW.last_manual_retry_at IS DISTINCT FROM OLD.last_manual_retry_at) THEN
                RAISE EXCEPTION 'outbox retry cycle can change only after dead letter';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_guard_video_project_outbox_event() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'video project outbox events cannot be deleted';
            END IF;
            IF OLD.id IS DISTINCT FROM NEW.id
               OR OLD.event_type IS DISTINCT FROM NEW.event_type
               OR OLD.project_id IS DISTINCT FROM NEW.project_id
               OR OLD.step_key IS DISTINCT FROM NEW.step_key
               OR OLD.project_revision IS DISTINCT FROM NEW.project_revision
               OR OLD.dispatch_seq IS DISTINCT FROM NEW.dispatch_seq
               OR OLD.task_name IS DISTINCT FROM NEW.task_name
               OR OLD.payload IS DISTINCT FROM NEW.payload
               OR OLD.payload_digest IS DISTINCT FROM NEW.payload_digest
               OR OLD.created_at IS DISTINCT FROM NEW.created_at THEN
                RAISE EXCEPTION 'video project outbox event intent is immutable';
            END IF;
            IF OLD.delivery_state = 'published' AND NEW.delivery_state <> 'published' THEN
                RAISE EXCEPTION 'published video project outbox events cannot be reopened';
            END IF;
            IF OLD.delivery_state = 'dead' AND NEW.delivery_state = 'pending' THEN
                IF NEW.manual_retry_count <> OLD.manual_retry_count + 1
                   OR NEW.delivery_attempt_count <> 0
                   OR NEW.delivery_cycle_started_at < OLD.delivery_cycle_started_at
                   OR NEW.last_manual_retry_at IS NULL THEN
                    RAISE EXCEPTION 'dead video project outbox event requires a new manual retry cycle';
                END IF;
            ELSIF OLD.delivery_state = 'dead' AND NEW.delivery_state <> 'dead' THEN
                RAISE EXCEPTION 'dead video project outbox events can only be manually requeued';
            ELSIF OLD.delivery_state <> 'dead'
                  AND (NEW.manual_retry_count <> OLD.manual_retry_count
                       OR NEW.delivery_cycle_started_at <> OLD.delivery_cycle_started_at
                       OR NEW.last_manual_retry_at IS DISTINCT FROM OLD.last_manual_retry_at) THEN
                RAISE EXCEPTION 'video project outbox retry cycle can change only after dead letter';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )


def upgrade() -> None:
    bind = op.get_bind()
    for table in _DIRECT_TABLES:
        null_count = int(
            bind.execute(
                sa.text(f"SELECT COUNT(*) FROM {table} WHERE tenant_id IS NULL")
            ).scalar_one()
        )
        if null_count > 0:
            raise RuntimeError(
                f"Cannot contract {table}.tenant_id to NOT NULL: "
                f"{null_count} row(s) still have NULL tenant_id. Run backfill first."
            )

    for table in _DIRECT_TABLES:
        op.alter_column(table, "tenant_id", nullable=False)
        op.create_foreign_key(
            f"fk_{table}_tenant_id",
            table,
            "tenants",
            ["tenant_id"],
            ["id"],
            ondelete="RESTRICT",
        )

    # 1. provider_credentials PK: (provider_key) -> (tenant_id, provider_key)
    op.drop_constraint("provider_credentials_pkey", "provider_credentials", type_="primary")
    op.create_primary_key(
        "pk_provider_credentials",
        "provider_credentials",
        ["tenant_id", "provider_key"],
    )

    # 2. product_sources partial unique URL index scoped by tenant_id
    op.drop_index("uq_product_sources_schema_org_url", table_name="product_sources")
    op.create_index(
        "uq_product_sources_tenant_schema_org_url",
        "product_sources",
        ["tenant_id", "source_url"],
        unique=True,
        postgresql_where=sa.text("source_type = 'schema_org_url' AND source_url IS NOT NULL"),
    )

    # 3. jobs idempotency key scoped by tenant_id
    op.drop_constraint("uq_job_idempotency", "jobs", type_="unique")
    op.create_unique_constraint(
        "uq_job_tenant_idempotency",
        "jobs",
        ["tenant_id", "job_type", "idempotency_key"],
    )

    # 4. video_generations idempotency key scoped by tenant_id
    op.drop_constraint(
        "uq_video_generations_idempotency",
        "video_generations",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_video_generations_tenant_idempotency",
        "video_generations",
        ["tenant_id", "idempotency_key"],
    )

    # 5. sv_command_receipts idempotency scope/key scoped by tenant_id
    op.drop_constraint(
        "uq_sv_command_receipts_scope_key",
        "sv_command_receipts",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_sv_command_receipts_tenant_scope_key",
        "sv_command_receipts",
        ["tenant_id", "idempotency_scope", "idempotency_key"],
    )

    # 6. sv_runtime_lineage_links uniqueness includes existing non-null task_id
    op.drop_constraint(
        "uq_sv_runtime_lineage_verified_link",
        "sv_runtime_lineage_links",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_sv_runtime_lineage_verified_link",
        "sv_runtime_lineage_links",
        _LINEAGE_COLS_NEW,
    )

    _install_upgraded_guards()


def downgrade() -> None:
    _restore_previous_guards()

    op.drop_constraint(
        "uq_sv_runtime_lineage_verified_link",
        "sv_runtime_lineage_links",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_sv_runtime_lineage_verified_link",
        "sv_runtime_lineage_links",
        _LINEAGE_COLS_OLD,
    )

    op.drop_constraint(
        "uq_sv_command_receipts_tenant_scope_key",
        "sv_command_receipts",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_sv_command_receipts_scope_key",
        "sv_command_receipts",
        ["idempotency_scope", "idempotency_key"],
    )

    op.drop_constraint(
        "uq_video_generations_tenant_idempotency",
        "video_generations",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_video_generations_idempotency",
        "video_generations",
        ["idempotency_key"],
    )

    op.drop_constraint("uq_job_tenant_idempotency", "jobs", type_="unique")
    op.create_unique_constraint(
        "uq_job_idempotency",
        "jobs",
        ["job_type", "idempotency_key"],
    )

    op.drop_index("uq_product_sources_tenant_schema_org_url", table_name="product_sources")
    op.create_index(
        "uq_product_sources_schema_org_url",
        "product_sources",
        ["source_url"],
        unique=True,
        postgresql_where=sa.text("source_type = 'schema_org_url' AND source_url IS NOT NULL"),
    )

    op.drop_constraint("pk_provider_credentials", "provider_credentials", type_="primary")
    op.create_primary_key(
        "provider_credentials_pkey",
        "provider_credentials",
        ["provider_key"],
    )

    for table in reversed(_DIRECT_TABLES):
        op.drop_constraint(f"fk_{table}_tenant_id", table, type_="foreignkey")
        op.alter_column(table, "tenant_id", nullable=True)
