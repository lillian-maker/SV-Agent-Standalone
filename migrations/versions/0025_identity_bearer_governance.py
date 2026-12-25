"""Add Desktop Bearer identity, revocation, permanent tombstone, and audit tables."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0025_identity_bearer_governance"
down_revision = "0024_tenant_constraints_contract"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "identity_users",
        sa.Column("id", sa.String(length=128), nullable=False),
        sa.Column("email_hash", sa.String(length=64), nullable=True),
        sa.Column("phone_e164_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "octet_length(btrim(id)) BETWEEN 1 AND 128",
            name="ck_identity_users_id_size",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'disabled', 'deleted')",
            name="ck_identity_users_status",
        ),
        sa.CheckConstraint(
            "email_hash IS NULL OR octet_length(email_hash) = 64",
            name="ck_identity_users_email_hash_len",
        ),
        sa.CheckConstraint(
            "phone_e164_hash IS NULL OR octet_length(phone_e164_hash) = 64",
            name="ck_identity_users_phone_hash_len",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_identity_users_email_hash",
        "identity_users",
        ["email_hash"],
        unique=False,
        postgresql_where=sa.text("email_hash IS NOT NULL"),
    )

    op.create_table(
        "external_identities",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("issuer", sa.String(length=512), nullable=False),
        sa.Column("subject", sa.String(length=128), nullable=False),
        sa.Column("subject_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column(
            "linked_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "octet_length(btrim(issuer)) >= 8",
            name="ck_external_identities_issuer_len",
        ),
        sa.CheckConstraint(
            "octet_length(btrim(subject)) BETWEEN 1 AND 128",
            name="ck_external_identities_subject_len",
        ),
        sa.CheckConstraint(
            "octet_length(subject_hash) = 64",
            name="ck_external_identities_subject_hash_len",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["identity_users.id"],
            name="fk_external_identities_user_id",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "issuer",
            "subject",
            name="uq_external_identities_issuer_subject",
        ),
    )
    op.create_index(
        "ix_external_identities_user_id",
        "external_identities",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_external_identities_issuer_subject_hash",
        "external_identities",
        ["issuer", "subject_hash"],
        unique=False,
    )

    op.create_table(
        "desktop_token_revocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope_type", sa.String(length=16), nullable=False),
        sa.Column("jti", sa.String(length=255), nullable=True),
        sa.Column("user_id", sa.String(length=128), nullable=True),
        sa.Column("issuer", sa.String(length=512), nullable=True),
        sa.Column("subject_hash", sa.String(length=64), nullable=True),
        sa.Column("revoked_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "scope_type IN ('jti', 'user', 'subject')",
            name="ck_dtr_scope_type",
        ),
        sa.CheckConstraint(
            "(scope_type = 'jti' AND jti IS NOT NULL AND octet_length(btrim(jti)) >= 1) OR "
            "(scope_type = 'user' AND user_id IS NOT NULL AND octet_length(btrim(user_id)) >= 1) OR "
            "(scope_type = 'subject' AND issuer IS NOT NULL AND subject_hash IS NOT NULL "
            "AND octet_length(subject_hash) = 64)",
            name="ck_dtr_scope_target",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_dtr_jti",
        "desktop_token_revocations",
        ["jti"],
        unique=False,
        postgresql_where=sa.text("jti IS NOT NULL"),
    )
    op.create_index(
        "ix_dtr_user_id",
        "desktop_token_revocations",
        ["user_id"],
        unique=False,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index(
        "ix_dtr_issuer_subject_hash",
        "desktop_token_revocations",
        ["issuer", "subject_hash"],
        unique=False,
        postgresql_where=sa.text("issuer IS NOT NULL AND subject_hash IS NOT NULL"),
    )

    op.create_table(
        "account_deletion_tombstones",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("issuer", sa.String(length=512), nullable=False),
        sa.Column("subject_hash", sa.String(length=64), nullable=False),
        sa.Column("email_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "reason",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'account_deleted'"),
        ),
        sa.Column(
            "permanent",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "ignores_iat",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "revoke_before_identity_delete",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "revoked_tokens_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("reason = 'account_deleted'", name="ck_adt_reason"),
        sa.CheckConstraint("permanent = true", name="ck_adt_permanent"),
        sa.CheckConstraint("ignores_iat = true", name="ck_adt_ignores_iat"),
        sa.CheckConstraint(
            "revoke_before_identity_delete = true",
            name="ck_adt_revoke_before_delete",
        ),
        sa.CheckConstraint("revoked_tokens_count >= 0", name="ck_adt_revoked_count"),
        sa.CheckConstraint("octet_length(subject_hash) = 64", name="ck_adt_subject_hash_len"),
        sa.CheckConstraint(
            "email_hash IS NULL OR octet_length(email_hash) = 64",
            name="ck_adt_email_hash_len",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_account_deletion_tombstones_user_id"),
    )
    op.create_index(
        "ix_adt_issuer_subject_hash",
        "account_deletion_tombstones",
        ["issuer", "subject_hash"],
        unique=False,
    )
    op.create_index(
        "ix_adt_email_hash",
        "account_deletion_tombstones",
        ["email_hash"],
        unique=False,
        postgresql_where=sa.text("email_hash IS NOT NULL"),
    )

    op.create_table(
        "identity_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("issuer", sa.String(length=512), nullable=False),
        sa.Column("sub_hash", sa.String(length=64), nullable=False),
        sa.Column("email_verified", sa.Boolean(), nullable=False),
        sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ip_hash", sa.String(length=64), nullable=False),
        sa.Column("device_hash", sa.String(length=64), nullable=False),
        sa.Column("ua_hash", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("octet_length(sub_hash) = 64", name="ck_iae_sub_hash_len"),
        sa.CheckConstraint("octet_length(ip_hash) = 64", name="ck_iae_ip_hash_len"),
        sa.CheckConstraint("octet_length(device_hash) = 64", name="ck_iae_device_hash_len"),
        sa.CheckConstraint("octet_length(ua_hash) = 64", name="ck_iae_ua_hash_len"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_iae_event_type_occurred",
        "identity_audit_events",
        ["event_type", "occurred_at"],
        unique=False,
    )
    op.create_index(
        "ix_iae_sub_hash_occurred",
        "identity_audit_events",
        ["sub_hash", "occurred_at"],
        unique=False,
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_forbid_account_deletion_tombstone_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'account_deletion_tombstones is permanent and immutable';
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_account_deletion_tombstones_immutable
        BEFORE UPDATE OR DELETE ON account_deletion_tombstones
        FOR EACH ROW
        EXECUTE FUNCTION rem_forbid_account_deletion_tombstone_mutation();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION rem_forbid_identity_audit_event_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'identity_audit_events is append-only and immutable';
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_identity_audit_events_immutable
        BEFORE UPDATE OR DELETE ON identity_audit_events
        FOR EACH ROW
        EXECUTE FUNCTION rem_forbid_identity_audit_event_mutation();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_identity_audit_events_immutable ON identity_audit_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS rem_forbid_identity_audit_event_mutation();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_account_deletion_tombstones_immutable "
        "ON account_deletion_tombstones;"
    )
    op.execute("DROP FUNCTION IF EXISTS rem_forbid_account_deletion_tombstone_mutation();")

    op.drop_index("ix_iae_sub_hash_occurred", table_name="identity_audit_events")
    op.drop_index("ix_iae_event_type_occurred", table_name="identity_audit_events")
    op.drop_table("identity_audit_events")

    op.drop_index("ix_adt_email_hash", table_name="account_deletion_tombstones")
    op.drop_index("ix_adt_issuer_subject_hash", table_name="account_deletion_tombstones")
    op.drop_table("account_deletion_tombstones")

    op.drop_index("ix_dtr_issuer_subject_hash", table_name="desktop_token_revocations")
    op.drop_index("ix_dtr_user_id", table_name="desktop_token_revocations")
    op.drop_index("ix_dtr_jti", table_name="desktop_token_revocations")
    op.drop_table("desktop_token_revocations")

    op.drop_index(
        "ix_external_identities_issuer_subject_hash",
        table_name="external_identities",
    )
    op.drop_index("ix_external_identities_user_id", table_name="external_identities")
    op.drop_table("external_identities")

    op.drop_index("ix_identity_users_email_hash", table_name="identity_users")
    op.drop_table("identity_users")
