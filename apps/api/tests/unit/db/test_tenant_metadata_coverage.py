from __future__ import annotations

from sqlalchemy import UniqueConstraint

from app.adapters.db import (  # noqa: F401
    delivery_envelope_models,
    governance_models,
    identity_models,
    mcp_idempotency_models,
    media_asset_models,
    models,
    motion_reference_models,
    platform_credential_models,
    points_ledger_models,
    provider_credential_models,
    studio_models,
    sv_agent_models,
    tenant_models,
    video_generation_models,
    video_project_models,
    video_shot_models,
    viral_replication_models,
    web_session_models,
)
from app.adapters.db.base import Base
from app.adapters.db.tenant_guard import DIRECT_TENANT_BUSINESS_TABLES
from app.adapters.mcp import models as mcp_models  # noqa: F401

GOVERNANCE_TABLES: frozenset[str] = frozenset(
    {
        "tenants",
        "org_units",
        "tenant_memberships",
        # Global identity governance tables (M2-3 / D-69 / D-72 / D-88.3);
        # scoped by user_id / (issuer, subject) rather than a single tenant_id.
        "identity_users",
        "external_identities",
        "desktop_token_revocations",
        "account_deletion_tombstones",
        "identity_audit_events",
        "scope_backfill_audit_runs",
        # Server-side web BFF sessions & launch ticket replay ledger (B1 / ADR 0018).
        "web_sessions",
        "web_launch_ticket_redemptions",
        # Global platform-managed model credentials (B4 / AD-6; no tenant_id, no key_last4).
        "platform_managed_credentials",
        # Append-only MCP invocation audit journal (B6 / D-72 / D-86 #9); nullable tenant_id
        # allows auditing rejected unauthenticated calls before tenant resolution.
        "mcp_audit_events",
        # B9 / ADR 0029 global platform-licensed avatar/voice catalog & append-only audit trail.
        "platform_licensed_talent_assets",
        "talent_license_audit_events",
    }
)

EXPECTED_INHERITED_TABLES: frozenset[str] = frozenset(
    {
        "asset_renditions",
        "import_attempts",
        "job_events",
        "media_asset_events",
        "product_facts",
        "product_snapshots",
        "script_generations",
        "script_versions",
        "storyboard_approval_events",
        "storyboard_versions",
        "sv_approval_requests",
        "sv_artifacts",
        "sv_decision_events",
        "sv_run_plans",
        "sv_runs",
        "sv_runtime_lineage_links",
        "sv_task_events",
        "sv_task_revisions",
        "sv_tool_job_links",
        "sv_tool_run_events",
        "sv_tool_runs",
        "video_generation_events",
        "video_project_assets",
        "video_project_budget_overrides",
        "video_project_events",
        "video_project_reconciliations",
        "video_project_shot_versions",
        "video_project_shots",
        "video_project_stream_events",
        "video_project_submit_attempts",
        "video_batch_stream_events",
        "viral_replication_artifacts",
        "viral_replication_contracts",
        "product_fact_translations",
    }
)


def _inherits_tenant_via_restrict_fks(table_name: str) -> bool:
    visited: set[str] = set()
    stack = [table_name]
    while stack:
        current = stack.pop()
        if current in visited:
            continue
        visited.add(current)
        if current in DIRECT_TENANT_BUSINESS_TABLES:
            return True
        table = Base.metadata.tables[current]
        for fk in table.foreign_keys:
            assert fk.ondelete == "RESTRICT", (
                f"{current}.{fk.parent.name} FK to {fk.column.table.name} "
                f"must use ON DELETE RESTRICT, got {fk.ondelete}"
            )
            parent_table = fk.column.table.name
            if parent_table in DIRECT_TENANT_BUSINESS_TABLES:
                return True
            if parent_table not in GOVERNANCE_TABLES:
                stack.append(parent_table)
    return False


def test_metadata_covers_all_53_orm_tables_with_tenant_ownership() -> None:
    all_tables = frozenset(Base.metadata.tables.keys())
    expected_all = GOVERNANCE_TABLES | DIRECT_TENANT_BUSINESS_TABLES | EXPECTED_INHERITED_TABLES
    assert len(GOVERNANCE_TABLES) == 15
    assert len(DIRECT_TENANT_BUSINESS_TABLES) == 35
    assert len(EXPECTED_INHERITED_TABLES) == 34
    # 84 ORM tables + alembic_version = 85 database tables.
    assert len(all_tables) == 84
    assert all_tables == expected_all


def test_direct_tenant_business_tables_have_non_null_restrict_fk() -> None:
    for table_name in sorted(DIRECT_TENANT_BUSINESS_TABLES):
        table = Base.metadata.tables[table_name]
        assert "tenant_id" in table.c, f"{table_name} missing tenant_id"
        col = table.c.tenant_id
        assert col.nullable is False, f"{table_name}.tenant_id must be NOT NULL"
        tenant_fks = [fk for fk in col.foreign_keys if fk.column.table.name == "tenants"]
        assert len(tenant_fks) == 1, f"{table_name}.tenant_id must FK to tenants.id"
        assert tenant_fks[0].column.name == "id"
        assert tenant_fks[0].ondelete == "RESTRICT"


def test_inherited_tables_reach_direct_tenant_table_via_restrict_fks() -> None:
    for table_name in sorted(EXPECTED_INHERITED_TABLES):
        assert _inherits_tenant_via_restrict_fks(table_name), (
            f"{table_name} has no RESTRICT FK chain to a direct tenant table"
        )


def test_tenant_scoped_primary_and_unique_constraints() -> None:
    provider_pk = [c.name for c in Base.metadata.tables["provider_credentials"].primary_key.columns]
    assert provider_pk == ["tenant_id", "provider_key"]

    unique_index_cols: dict[str, tuple[str, ...]] = {}
    unique_constraint_cols: dict[str, tuple[str, ...]] = {}
    for table in Base.metadata.tables.values():
        for idx in table.indexes:
            if idx.unique and idx.name:
                unique_index_cols[idx.name] = tuple(c.name for c in idx.columns)
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint) and constraint.name:
                unique_constraint_cols[constraint.name] = tuple(
                    c.name for c in constraint.columns
                )

    assert unique_index_cols["uq_tenants_billing_account_id"] == ("billing_account_id",)
    assert unique_index_cols["uq_product_sources_tenant_schema_org_url"] == (
        "tenant_id",
        "source_url",
    )
    assert unique_constraint_cols["uq_job_tenant_idempotency"] == (
        "tenant_id",
        "job_type",
        "idempotency_key",
    )
    assert unique_constraint_cols["uq_video_generations_tenant_idempotency"] == (
        "tenant_id",
        "idempotency_key",
    )
    assert unique_constraint_cols["uq_sv_command_receipts_tenant_scope_key"] == (
        "tenant_id",
        "idempotency_scope",
        "idempotency_key",
    )
    lineage_cols = (unique_index_cols | unique_constraint_cols)[
        "uq_sv_runtime_lineage_verified_link"
    ]
    assert lineage_cols[0] == "task_id"
