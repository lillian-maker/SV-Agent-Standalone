"""Automated migration reversibility, single-head, and drift-zero check (M3-4 / TECH-008)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[5]
ALEMBIC_INI = REPO_ROOT / "apps" / "api" / "alembic.ini"
REVERSIBLE_FROM_REVISION = "0032_data_align_mcp_idempotency"

# Historical revisions 0001..0031 are forward-only in production.
# Every reason below matches the actual downgrade() implementation of that revision.
NON_REVERSIBLE_HISTORICAL_REVISIONS: dict[str, str] = {
    "0001_p0_core": (
        "downgrade() drops script_versions, script_generations, jobs, product_facts, "
        "product_snapshots, and product_sources."
    ),
    "0002_integrity_guards": (
        "downgrade() drops immutability triggers/functions on product_facts/script_versions/"
        "script_generations/product_snapshots, ck_product_facts_evidence_kind, and "
        "uq_product_sources_schema_org_url."
    ),
    "0003_fact_evidence_immutability": (
        "downgrade() executes _LOCKED_ONLY_FUNCTION, relaxing evidence immutability back to "
        "locked-only facts."
    ),
    "0004_generation_fact_selection": (
        "downgrade() drops column script_generations.excluded_fact_ids."
    ),
    "0005_storyboard_approval_preview": (
        "downgrade() drops immutability triggers, sequence storyboard_approval_event_sequence, "
        "and tables storyboard_approval_events and storyboard_versions."
    ),
    "0006_reliable_execution_ledger": (
        "downgrade() drops immutability/guard triggers, rem_guard_outbox_event(), "
        "job_event_sequence, and tables import_attempts, job_events, and outbox_events."
    ),
    "0007_import_attempt_sequence": (
        "downgrade() drops import_attempts.attempt_sequence and sequence "
        "import_attempt_sequence, reverting ix_import_attempts_job to (job_id, id)."
    ),
    "0008_outbox_dead_letter": (
        "downgrade() UPDATEs dead outbox_events rows back to pending with "
        "delivery_attempt_count = 0 (silently resurrecting dead letters) and drops "
        "dead-letter columns and check constraints."
    ),
    "0009_fact_bound_edit": (
        "downgrade() drops ck_script_versions_fact_rebind_provenance, "
        "uq_script_versions_parent_operation, and 5 provenance columns on script_versions."
    ),
    "0010_fact_rebind_guard": (
        "downgrade() replaces ck_script_versions_fact_rebind_provenance with the earlier "
        "check lacking explicit IS NOT NULL clauses on provenance columns."
    ),
    "0011_audience_promotion": (
        "downgrade() restores _PREVIOUS_STRICT_FUNCTION and drops "
        "ck_product_facts_promotion_value, rem_promotion_value_is_valid(jsonb), "
        "uq_product_facts_snapshot_operation_key, ck_product_facts_operation_metadata, "
        "and product_facts.operation_key/operation_input_digest."
    ),
    "0012_sv_agent_persistence": (
        "downgrade() drops sv_* immutable/head-guard triggers and functions, sequence "
        "sv_runtime_event_sequence, and all sv_* tables."
    ),
    "0013_provider_credentials": (
        "downgrade() drops table provider_credentials."
    ),
    "0014_video_generations": (
        "downgrade() drops video_generation_events_append_only trigger/function and tables "
        "video_generation_events and video_generations."
    ),
    "0015_video_generation_inputs": (
        "downgrade() drops column video_generations.inputs."
    ),
    "0016_video_projects": (
        "downgrade() drops video_project_events_append_only trigger/function and tables "
        "video_project_events and video_projects."
    ),
    "0017_tencent_mps_provider": (
        "downgrade() narrows ck_provider_credentials_key back to _PREVIOUS_PROVIDER_KEYS, "
        "failing if tencent_mps credential rows exist."
    ),
    "0018_tencent_vod_aigc_provider": (
        "downgrade() narrows ck_provider_credentials_key back to _PREVIOUS_PROVIDER_KEYS, "
        "failing if tencent_vod_aigc credential rows exist."
    ),
    "0019_video_project_assets": (
        "downgrade() drops video_project_assets_append_only trigger/function and table "
        "video_project_assets."
    ),
    "0020_paid_submit_safety": (
        "downgrade() drops paid-submit indexes, video_project_reconciliations_append_only "
        "trigger/function, tables video_project_reconciliations and "
        "video_project_submit_attempts, and execution lease columns on video_projects."
    ),
    "0021_video_project_outbox": (
        "downgrade() drops trg_wdl_immutable/trg_vpoe_guard triggers and functions and "
        "tables worker_dead_letters and video_project_outbox_events."
    ),
    "0022_tenant_foundation_expand": (
        "downgrade() drops tenant_id columns/indexes across direct tenant tables and drops "
        "tenant_memberships, org_units, and tenants."
    ),
    "0023_tenant_backfill_legacy": (
        "downgrade() is a no-op (pass) preserving backfilled tenant ownership; reverting "
        "past it requires dropping tenant columns in 0022."
    ),
    "0024_tenant_constraints_contract": (
        "downgrade() restores previous non-tenant guards and replaces tenant-scoped unique "
        "constraints with legacy non-tenant unique constraints that collide across tenants."
    ),
    "0025_identity_bearer_governance": (
        "downgrade() drops immutable triggers/functions and tables identity_audit_events, "
        "account_deletion_tombstones, desktop_token_revocations, external_identities, "
        "and identity_users."
    ),
    "0026_video_project_fact_binding": (
        "downgrade() drops trg_video_projects_fact_binding_immutable, fact-binding checks/"
        "FKs/index, and 5 fact-binding columns on video_projects."
    ),
    "0027_motion_reference_presets": (
        "downgrade() drops ix_motion_reference_presets_tenant_active and table "
        "motion_reference_presets."
    ),
    "0028_scope_canonical_signoff": (
        "downgrade() restores _PREVIOUS_PROMOTION_VALUE_FUNCTION and prior head guards, "
        "drops sv_runs.supersedes_run_id, narrows sv_task_revisions checks and drops "
        "operating_scope* and canonical_version columns, and drops "
        "scope_backfill_audit_runs and governance_signoff_records."
    ),
    "0029_tighten_sv_task_head_guard": (
        "downgrade() executes _PREVIOUS_TASK_HEAD_GUARD, relaxing the sv_tasks "
        "active_run_id head guard."
    ),
    "0030_points_ledger_and_pricing": (
        "downgrade() narrows ck_vpr_* and ck_vpsa_* checks (removing text/confirm_charged/"
        "reconciled_charged), drops uq_vpsa_active_text and "
        "trg_points_ledger_entries_append_only, and drops points_ledger_entries and "
        "tenant_points_accounts."
    ),
    "0031_media_asset_library": (
        "downgrade() drops trg_media_asset_events_immutable, "
        "trg_media_assets_immutable_fields, their functions, and tables "
        "media_asset_events, asset_renditions, and media_assets."
    ),
}


def _run_alembic(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "REM_DATABASE_URL": db_url}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"alembic {args} failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    return result


async def test_single_head_reversibility_compose_path_and_zero_drift(
    test_database_url: str,
) -> None:
    cfg = Config(str(ALEMBIC_INI))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1, f"Expected single Alembic head, got {heads}"

    # Collect linear chain oldest -> newest.
    revisions_oldest_first = [rev.revision for rev in reversed(list(script.walk_revisions()))]
    assert REVERSIBLE_FROM_REVISION in revisions_oldest_first
    split_idx = revisions_oldest_first.index(REVERSIBLE_FROM_REVISION)
    historical = revisions_oldest_first[:split_idx]
    reversible = revisions_oldest_first[split_idx:]
    assert len(reversible) >= 1

    # Explicit inventory must cover every historical revision with non-empty reason.
    assert set(NON_REVERSIBLE_HISTORICAL_REVISIONS.keys()) == set(historical)
    for rev_id, reason in NON_REVERSIBLE_HISTORICAL_REVISIONS.items():
        assert isinstance(reason, str) and reason.strip(), f"Empty reason for {rev_id}"

    base, _dbname = test_database_url.rsplit("/", 1)
    admin_url = f"{base}/postgres"
    disposable_name = f"rem_test_m34_rev_{uuid4().hex[:8]}"
    disposable_url = f"{base}/{disposable_name}"

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{disposable_name}"'))
        try:
            # 1. Dynamic roundtrip for 0032..head.
            prev_rev = historical[-1]
            _run_alembic(disposable_url, "upgrade", prev_rev)
            for rev in reversible:
                _run_alembic(disposable_url, "upgrade", rev)
                _run_alembic(disposable_url, "downgrade", prev_rev)
                _run_alembic(disposable_url, "upgrade", rev)
                prev_rev = rev

            # 2. Verify zero invalid indexes and zero ORM/DB drift at head.
            engine = create_async_engine(disposable_url)
            try:
                async with engine.connect() as conn:
                    invalid_count = (
                        await conn.execute(
                            text("SELECT count(*) FROM pg_index WHERE NOT indisvalid")
                        )
                    ).scalar_one()
                    assert invalid_count == 0
            finally:
                await engine.dispose()

            check_res = _run_alembic(disposable_url, "check")
            assert "No new upgrade operations detected." in (
                check_res.stdout + check_res.stderr
            )
        finally:
            async with admin_engine.connect() as conn:
                await conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = :db AND pid <> pg_backend_pid()"
                    ),
                    {"db": disposable_name},
                )
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{disposable_name}"'))

        # 3. Verify fresh base -> head (matches compose / auto-migrate path with CONCURRENTLY).
        fresh_name = f"rem_test_m34_fresh_{uuid4().hex[:8]}"
        fresh_url = f"{base}/{fresh_name}"
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{fresh_name}"'))
        try:
            _run_alembic(fresh_url, "upgrade", "head")
            fresh_check = _run_alembic(fresh_url, "check")
            assert "No new upgrade operations detected." in (
                fresh_check.stdout + fresh_check.stderr
            )
        finally:
            async with admin_engine.connect() as conn:
                await conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = :db AND pid <> pg_backend_pid()"
                    ),
                    {"db": fresh_name},
                )
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{fresh_name}"'))
    finally:
        await admin_engine.dispose()
