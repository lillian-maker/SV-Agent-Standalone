import argparse
import asyncio
import json
import logging
from pathlib import Path
from uuid import UUID

from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.mcp.reconciler import reconcile_expired_mcp_appeals
from app.adapters.storage.object_store import DualWriteObjectStore, build_object_store
from app.application.direct_uploads import (
    reconcile_expired_direct_uploads,
    reconcile_expired_reference_videos,
)
from app.application.outbox import (
    publish_job_outbox,
    publish_video_project_outbox,
    reconcile_pending_outbox,
    reconcile_video_project_outbox,
    reconcile_viral_replication_outbox,
    retry_dead_outbox,
    retry_dead_video_project_outbox,
)
from app.application.points_reconciliation import PointsLedgerReconciliationService
from app.observability.logging import configure_logging
from app.observability.metrics import METRICS_REGISTRY, write_reconciler_heartbeat_sync
from app.settings import settings
from app.worker.tasks import (
    dispatch_job,
    dispatch_video_project_step,
    dispatch_viral_replication_task,
)

LOGGER = logging.getLogger(__name__)
RECONCILE_INTERVAL_SECONDS = 5


def _build_reconciler_object_store(output_root: Path) -> DualWriteObjectStore:
    return build_object_store(
        output_root,
        bucket=settings.cos_bucket,
        region=settings.cos_region,
        secret_id=(
            settings.cos_secret_id.get_secret_value()
            if settings.cos_secret_id is not None
            else ""
        ),
        secret_key=(
            settings.cos_secret_key.get_secret_value()
            if settings.cos_secret_key is not None
            else ""
        ),
        prefix=settings.cos_prefix,
        legacy_read_prefixes=settings.parsed_cos_legacy_read_prefixes(),
        default_presign_ttl_seconds=settings.cos_presign_ttl_seconds,
        endpoint_url=settings.cos_endpoint_url,
    )


async def run_once() -> None:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        job_result = await reconcile_pending_outbox(factory, dispatch_job)
        if job_result.claimed or job_result.dead_lettered:
            LOGGER.info(
                "reconciled outbox claimed=%s published=%s failed=%s dead_lettered=%s",
                job_result.claimed,
                job_result.published,
                job_result.failed,
                job_result.dead_lettered,
                extra={
                    "event": "outbox_reconciled",
                    "claimed": job_result.claimed,
                    "published": job_result.published,
                    "failed": job_result.failed,
                    "dead_lettered": job_result.dead_lettered,
                },
            )
        # Round 2 M-4 / I-3 / B-2 & Round 3 R3-1: isolate each batch reconciler phase so a
        # failure never stalls subsequent video/viral/upload/reference reconciliations.
        from app.application.video_batches import (
            reconcile_queued_batch_promotions,
            reconcile_stalled_auto_assemblies,
            reconcile_timed_out_shared_artifacts,
        )

        stalled_assemblies = 0
        try:
            stalled_assemblies = await reconcile_stalled_auto_assemblies(
                factory,
                timeout_seconds=max(settings.video_project_execution_lease_seconds, 600),
            )
        except Exception:
            METRICS_REGISTRY.inc_reconciler_phase_failure(
                phase="stalled_auto_assemblies"
            )
            LOGGER.exception(
                "reconciler phase failed phase=stalled_auto_assemblies",
                extra={
                    "event": "reconciler_phase_failed",
                    "phase": "stalled_auto_assemblies",
                },
            )

        timed_out_shared = 0
        try:
            timed_out_shared = await reconcile_timed_out_shared_artifacts(
                factory,
                timeout_seconds=settings.shared_artifact_wait_timeout_seconds,
            )
        except Exception:
            METRICS_REGISTRY.inc_reconciler_phase_failure(
                phase="timed_out_shared_artifacts"
            )
            LOGGER.exception(
                "reconciler phase failed phase=timed_out_shared_artifacts",
                extra={
                    "event": "reconciler_phase_failed",
                    "phase": "timed_out_shared_artifacts",
                },
            )

        promoted_batch_shots = 0
        try:
            promoted_batch_shots = await reconcile_queued_batch_promotions(factory)
        except Exception:
            METRICS_REGISTRY.inc_reconciler_phase_failure(
                phase="queued_batch_promotions"
            )
            LOGGER.exception(
                "reconciler phase failed phase=queued_batch_promotions",
                extra={
                    "event": "reconciler_phase_failed",
                    "phase": "queued_batch_promotions",
                },
            )

        if stalled_assemblies or timed_out_shared or promoted_batch_shots:
            LOGGER.info(
                "reconciled batches stalled_assemblies=%s timed_out_shared=%s promoted_shots=%s",
                stalled_assemblies,
                timed_out_shared,
                promoted_batch_shots,
                extra={
                    "event": "batches_reconciled",
                    "stalled_assemblies": stalled_assemblies,
                    "timed_out_shared": timed_out_shared,
                    "promoted_shots": promoted_batch_shots,
                },
            )
        video_result = await reconcile_video_project_outbox(
            factory, dispatch_video_project_step
        )
        if video_result.claimed or video_result.dead_lettered:
            LOGGER.info(
                "reconciled video_project_outbox claimed=%s published=%s "
                "failed=%s dead_lettered=%s",
                video_result.claimed,
                video_result.published,
                video_result.failed,
                video_result.dead_lettered,
                extra={
                    "event": "video_project_outbox_reconciled",
                    "claimed": video_result.claimed,
                    "published": video_result.published,
                    "failed": video_result.failed,
                    "dead_lettered": video_result.dead_lettered,
                },
            )
        output_root = Path(settings.video_project_output_dir).resolve()
        object_store = _build_reconciler_object_store(output_root)
        upload_cleanup = await reconcile_expired_direct_uploads(
            factory,
            output_root=output_root,
            object_store=object_store,
        )
        if upload_cleanup.expired_count or upload_cleanup.deleted_files:
            LOGGER.info(
                "cleaned expired direct uploads scanned=%s expired=%s deleted=%s",
                upload_cleanup.scanned,
                upload_cleanup.expired_count,
                upload_cleanup.deleted_files,
                extra={
                    "event": "direct_uploads_cleaned",
                    "scanned": upload_cleanup.scanned,
                    "expired": upload_cleanup.expired_count,
                    "deleted": upload_cleanup.deleted_files,
                },
            )
        mcp_auto_accepted = await reconcile_expired_mcp_appeals(factory)
        if mcp_auto_accepted:
            LOGGER.info(
                "reconciled expired mcp appeals auto_accepted=%s",
                mcp_auto_accepted,
                extra={
                    "event": "mcp_appeals_auto_accepted",
                    "auto_accepted": mcp_auto_accepted,
                },
            )
        vr_result = await reconcile_viral_replication_outbox(
            factory, dispatch_viral_replication_task
        )
        if vr_result.claimed or vr_result.dead_lettered:
            LOGGER.info(
                "reconciled viral_replication_outbox claimed=%s published=%s failed=%s dead_lettered=%s",
                vr_result.claimed,
                vr_result.published,
                vr_result.failed,
                vr_result.dead_lettered,
                extra={
                    "event": "viral_replication_outbox_reconciled",
                    "claimed": vr_result.claimed,
                    "published": vr_result.published,
                    "failed": vr_result.failed,
                    "dead_lettered": vr_result.dead_lettered,
                },
            )
        ref_purge = await reconcile_expired_reference_videos(
            factory,
            output_root=output_root,
            object_store=object_store,
        )
        if (
            ref_purge.purged_count
            or ref_purge.deferred_count
            or ref_purge.timed_out_jobs
            or ref_purge.failed_deletes
        ):
            LOGGER.info(
                "purged expired reference videos scanned=%s purged=%s deferred=%s timed_out=%s deleted=%s failed=%s",
                ref_purge.scanned,
                ref_purge.purged_count,
                ref_purge.deferred_count,
                ref_purge.timed_out_jobs,
                ref_purge.deleted_files,
                ref_purge.failed_deletes,
                extra={
                    "event": "reference_videos_purged",
                    "scanned": ref_purge.scanned,
                    "purged": ref_purge.purged_count,
                    "deferred": ref_purge.deferred_count,
                    "timed_out_jobs": ref_purge.timed_out_jobs,
                    "deleted": ref_purge.deleted_files,
                    "failed_deletes": ref_purge.failed_deletes,
                },
            )
        try:
            from app.application.talent_rights import reconcile_expiring_talent_assets

            expired_talents = await reconcile_expiring_talent_assets(factory)
            if expired_talents:
                LOGGER.info(
                    "expired talent assets reconciled count=%s",
                    expired_talents,
                    extra={
                        "event": "talent_assets_expired",
                        "expired_count": expired_talents,
                    },
                )
        except Exception:
            LOGGER.exception("talent license expiry reconciliation failed")
        try:
            from app.application.points_reconciliation import (
                reconcile_timed_out_standalone_reservations,
            )

            standalone_res = await reconcile_timed_out_standalone_reservations(
                factory,
                timeout_seconds=settings.standalone_reservation_timeout_seconds,
            )
            if standalone_res.released_count:
                LOGGER.info(
                    "reconciled timed-out standalone reservations scanned=%s released=%s "
                    "already_terminal=%s estimated_cost_cny=%s",
                    standalone_res.scanned,
                    standalone_res.released_count,
                    standalone_res.already_terminal_count,
                    standalone_res.estimated_cost_cny_total,
                    extra={
                        "event": "standalone_reservations_timed_out",
                        "scanned": standalone_res.scanned,
                        "released": standalone_res.released_count,
                        "already_terminal": standalone_res.already_terminal_count,
                        "estimated_cost_cny": str(standalone_res.estimated_cost_cny_total),
                    },
                )
        except Exception:
            METRICS_REGISTRY.inc_reconciler_phase_failure(
                phase="standalone_reservations_timeout"
            )
            LOGGER.exception(
                "reconciler phase failed phase=standalone_reservations_timeout",
                extra={
                    "event": "reconciler_phase_failed",
                    "phase": "standalone_reservations_timeout",
                },
            )
        try:
            await asyncio.to_thread(write_reconciler_heartbeat_sync)
        except (RedisError, OSError, TimeoutError):
            LOGGER.warning(
                "failed to write reconciler heartbeat to Redis",
                extra={"event": "reconciler_heartbeat_write_failed"},
            )
    finally:
        await engine.dispose()


async def run_forever() -> None:
    while True:
        try:
            await run_once()
        except Exception:
            LOGGER.exception("outbox reconciliation pass failed")
        await asyncio.sleep(RECONCILE_INTERVAL_SECONDS)


async def retry_dead_letter(job_id: UUID, *, tenant_id: UUID) -> None:
    """Run only through a deployment operator channel; no HTTP endpoint exists."""

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with tenant_scope(tenant_id):
            async with factory() as session:
                job = await retry_dead_outbox(session, job_id=job_id)
            async with factory() as session:
                result = await publish_job_outbox(session, dispatch_job, job_id=job.id)
        LOGGER.info(
            "manual dead-letter retry scheduled job_id=%s tenant_id=%s "
            "claimed=%s published=%s failed=%s",
            job.id,
            tenant_id,
            result.claimed,
            result.published,
            result.failed,
        )
    finally:
        await engine.dispose()


async def retry_dead_letter_video_project(project_id: UUID, *, tenant_id: UUID) -> None:
    """Run only through a deployment operator channel; no HTTP endpoint exists."""

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with tenant_scope(tenant_id):
            async with factory() as session:
                outbox_id = await retry_dead_video_project_outbox(
                    session, project_id=project_id
                )
            async with factory() as session:
                result = await publish_video_project_outbox(
                    session, dispatch_video_project_step, outbox_id=outbox_id
                )
        LOGGER.info(
            "manual video project dead-letter retry scheduled project_id=%s tenant_id=%s "
            "outbox_id=%s claimed=%s published=%s failed=%s",
            project_id,
            tenant_id,
            outbox_id,
            result.claimed,
            result.published,
            result.failed,
        )
    finally:
        await engine.dispose()


async def reconcile_points_ledger(
    *,
    tenant_id: UUID,
    report_date: str | None = None,
    as_json: bool = False,
) -> int:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with tenant_scope(tenant_id):
            async with factory() as session:
                report = await PointsLedgerReconciliationService(session).run(
                    report_date=report_date
                )
        payload = {
            "tenant_id": str(report.tenant_id),
            "report_date": report.report_date,
            "ok": report.ok,
            "total_entries_checked": report.total_entries_checked,
            "total_reservations_checked": report.total_reservations_checked,
            "discrepancies": [
                {
                    "kind": item.kind,
                    "reservation_id": str(item.reservation_id) if item.reservation_id else None,
                    "project_id": str(item.project_id) if item.project_id else None,
                    "job_id": str(item.job_id) if item.job_id else None,
                    "step_key": item.step_key,
                    "operation": item.operation,
                    "detail": item.detail,
                    "metadata": item.metadata,
                }
                for item in report.discrepancies
            ],
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            LOGGER.info(
                "points ledger reconciliation tenant_id=%s date=%s ok=%s discrepancies=%s",
                report.tenant_id,
                report.report_date,
                report.ok,
                len(report.discrepancies),
            )
        return 0 if report.ok else 1
    finally:
        await engine.dispose()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Outbox reconciler operator commands")
    commands = parser.add_subparsers(dest="command")
    retry = commands.add_parser("retry-dead-letter")
    target = retry.add_mutually_exclusive_group(required=True)
    target.add_argument("--job-id", type=UUID)
    target.add_argument("--project-id", type=UUID)
    retry.add_argument("--tenant-id", type=UUID, required=True)
    retry.add_argument("--confirm", choices=["DEAD_LETTER_RETRY"], required=True)

    reconcile_pts = commands.add_parser("reconcile-points-ledger")
    reconcile_pts.add_argument("--tenant-id", type=UUID, required=True)
    reconcile_pts.add_argument("--date", dest="report_date", default=None)
    reconcile_pts.add_argument("--json", dest="as_json", action="store_true")

    cleanup_uploads = commands.add_parser("cleanup-expired-uploads")
    cleanup_uploads.add_argument("--batch-size", type=int, default=100)

    purge_refs = commands.add_parser("purge-expired-reference-videos")
    purge_refs.add_argument("--batch-size", type=int, default=100)

    resolve_vr = commands.add_parser("resolve-viral-replication-reconciling")
    resolve_vr.add_argument("--tenant-id", type=UUID, required=True)
    resolve_vr.add_argument("--job-id", type=UUID, required=True)
    resolve_vr.add_argument(
        "--decision",
        choices=["confirm_charged", "confirm_not_charged"],
        required=True,
    )
    resolve_vr.add_argument("--operator", required=True)
    resolve_vr.add_argument("--note", required=True)
    resolve_vr.add_argument("--json", dest="as_json", action="store_true")

    resolve_waiver = commands.add_parser("resolve-frozen-waiver")
    resolve_waiver.add_argument("--tenant-id", type=UUID, required=True)
    resolve_waiver.add_argument("--waiver-id", type=UUID, required=True)
    resolve_waiver.add_argument("--decision", choices=["waive", "charge"], required=True)
    resolve_waiver.add_argument("--operator", required=True)
    resolve_waiver.add_argument("--note", required=True)
    resolve_waiver.add_argument("--json", dest="as_json", action="store_true")

    resolve_appeal = commands.add_parser("resolve-mcp-appeal")
    resolve_appeal.add_argument("--tenant-id", type=UUID, required=True)
    resolve_appeal.add_argument("--appeal-id", required=True)
    resolve_appeal.add_argument("--decision", choices=["uphold", "reject"], required=True)
    resolve_appeal.add_argument("--operator", required=True)
    resolve_appeal.add_argument("--note", required=True)
    resolve_appeal.add_argument("--json", dest="as_json", action="store_true")

    waive_appeal = commands.add_parser("waive-on-appeal-upheld")
    waive_appeal.add_argument("--tenant-id", type=UUID, required=True)
    waive_appeal.add_argument("--project-id", type=UUID, required=True)
    waive_appeal.add_argument("--reservation-id", type=UUID, default=None)
    waive_appeal.add_argument("--appeal-id", default=None)
    waive_appeal.add_argument("--operator", required=True)
    waive_appeal.add_argument("--note", required=True)
    waive_appeal.add_argument("--json", dest="as_json", action="store_true")

    set_quota = commands.add_parser("set-tenant-quota")
    set_quota.add_argument("--tenant-id", type=UUID, required=True)
    set_quota.add_argument("--timezone", dest="quota_timezone", default=None)
    set_quota.add_argument("--daily-credits", type=int, default=None)
    set_quota.add_argument("--monthly-credits", type=int, default=None)
    set_quota.add_argument("--single-run-credits", type=int, default=None)
    set_quota.add_argument("--batch-credits", type=int, default=None)
    set_quota.add_argument("--max-variants-per-batch", type=int, default=None)
    set_quota.add_argument("--max-concurrent-projects", type=int, default=None)
    set_quota.add_argument("--max-concurrent-shots", type=int, default=None)
    set_quota.add_argument("--operator", required=True)
    set_quota.add_argument("--reason", default="")
    set_quota.add_argument("--json", dest="as_json", action="store_true")

    up_plat = commands.add_parser("upsert-platform-talent")
    up_plat.add_argument("--asset-code", required=True)
    up_plat.add_argument("--subject-type", choices=["avatar_likeness", "voice"], required=True)
    up_plat.add_argument(
        "--source-kind",
        choices=["platform_stock_licensed", "vendor_consented_actor"],
        default="platform_stock_licensed",
    )
    up_plat.add_argument("--provider-catalog-ref", required=True)
    up_plat.add_argument("--display-label", required=True)
    up_plat.add_argument("--locales", default="zh-CN,en-US")
    up_plat.add_argument("--shot-kinds", default="avatar_talking_head,product_holding_live")
    up_plat.add_argument("--allowed-regions", default="CN,US")
    up_plat.add_argument("--excluded-regions", default="")
    up_plat.add_argument("--rights-status", default="unverified")
    up_plat.add_argument("--review-status", choices=["pending", "approved", "rejected"], default="pending")
    up_plat.add_argument(
        "--consent-method",
        choices=["subject_live_recording", "vendor_hosted_consent", "written_and_oral"],
        default="vendor_hosted_consent",
    )
    up_plat.add_argument("--consent-proof-ref", default=None)
    up_plat.add_argument("--adult-verified", action="store_true")
    up_plat.add_argument("--operator", required=True)
    up_plat.add_argument("--json", dest="as_json", action="store_true")

    up_ten = commands.add_parser("upsert-tenant-talent")
    up_ten.add_argument("--tenant-id", type=UUID, required=True)
    up_ten.add_argument("--asset-code", required=True)
    up_ten.add_argument("--subject-type", choices=["avatar_likeness", "voice"], required=True)
    up_ten.add_argument("--provider-catalog-ref", required=True)
    up_ten.add_argument("--display-label", required=True)
    up_ten.add_argument("--locales", default="zh-CN,en-US")
    up_ten.add_argument("--shot-kinds", default="avatar_talking_head")
    up_ten.add_argument("--allowed-regions", default="CN,US")
    up_ten.add_argument("--excluded-regions", default="")
    up_ten.add_argument("--rights-status", default="unverified")
    up_ten.add_argument("--review-status", choices=["pending", "approved", "rejected"], default="pending")
    up_ten.add_argument(
        "--consent-method",
        choices=["subject_live_recording", "vendor_hosted_consent", "written_and_oral"],
        default="subject_live_recording",
    )
    up_ten.add_argument("--consent-proof-ref", default=None)
    up_ten.add_argument("--adult-verified", action="store_true")
    up_ten.add_argument("--operator", required=True)
    up_ten.add_argument("--json", dest="as_json", action="store_true")

    rev_tal = commands.add_parser("review-talent-asset")
    rev_tal.add_argument("--owner-scope", choices=["platform", "tenant"], required=True)
    rev_tal.add_argument("--asset-id", type=UUID, required=True)
    rev_tal.add_argument("--tenant-id", type=UUID, default=None)
    rev_tal.add_argument("--review-status", choices=["pending", "approved", "rejected"], default=None)
    rev_tal.add_argument("--rights-status", default=None)
    rev_tal.add_argument("--operator", required=True)
    rev_tal.add_argument("--reason", default="")
    rev_tal.add_argument("--json", dest="as_json", action="store_true")

    rvk_tal = commands.add_parser("revoke-talent-asset")
    rvk_tal.add_argument("--owner-scope", choices=["platform", "tenant"], required=True)
    rvk_tal.add_argument("--asset-id", type=UUID, required=True)
    rvk_tal.add_argument("--tenant-id", type=UUID, default=None)
    rvk_tal.add_argument("--operator", required=True)
    rvk_tal.add_argument("--reason", default="")
    rvk_tal.add_argument("--json", dest="as_json", action="store_true")
    return parser.parse_args()


async def resolve_frozen_waiver_cli(
    *,
    tenant_id: UUID,
    waiver_id: UUID,
    decision: str,
    operator: str,
    note: str,
    as_json: bool = False,
) -> int:
    """Operator CLI resolving one 'frozen_daily_cap' waiver row (append-only)."""
    from app.application.points_ledger import (
        FrozenWaiverConflictError,
        FrozenWaiverNotFoundError,
        FrozenWaiverStateError,
        PointsLedgerService,
    )

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with tenant_scope(tenant_id):
            async with factory() as session, session.begin():
                try:
                    result = await PointsLedgerService(
                        session, tenant_id=tenant_id
                    ).resolve_frozen_waiver(
                        waiver_id,
                        decision=decision,  # type: ignore[arg-type]
                        operator=operator,
                        note=note,
                    )
                except (
                    FrozenWaiverNotFoundError,
                    FrozenWaiverStateError,
                    FrozenWaiverConflictError,
                    ValueError,
                ) as exc:
                    err_payload = {
                        "ok": False,
                        "code": getattr(exc, "code", "INVALID_REQUEST"),
                        "detail": str(exc),
                    }
                    if as_json:
                        print(json.dumps(err_payload, ensure_ascii=False, indent=2))
                    else:
                        LOGGER.error("resolve-frozen-waiver failed: %s", exc)
                    return 1
        payload = {
            "ok": True,
            "replayed": result.replayed,
            "decision": result.decision,
            "waiver_id": str(result.waiver.id),
            "original_reservation_id": str(result.waiver.original_reservation_id),
            "waiver_status": result.waiver.waiver_status,
            "waiver_reason_code": result.waiver.waiver_reason_code,
            "credits": int(result.waiver.credits),
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            LOGGER.info(
                "resolved frozen waiver id=%s tenant=%s decision=%s status=%s replayed=%s",
                result.waiver.id,
                tenant_id,
                result.decision,
                result.waiver.waiver_status,
                result.replayed,
            )
        return 0
    finally:
        await engine.dispose()


async def resolve_mcp_appeal_cli(
    *,
    tenant_id: UUID,
    appeal_id: str,
    decision: str,
    operator: str,
    note: str,
    as_json: bool = False,
) -> int:
    """Operator CLI resolving one MCP appeal (uphold triggers WAIVER_APPEAL_UPHELD)."""
    from app.adapters.mcp.reconciler import (
        AppealResolutionError,
        AppealResolutionService,
    )

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with tenant_scope(tenant_id):
            async with factory() as session, session.begin():
                try:
                    result = await AppealResolutionService(session, settings).resolve_appeal(
                        appeal_id=appeal_id,
                        decision=decision,  # type: ignore[arg-type]
                        operator=operator,
                        notes=note,
                        expected_tenant_id=tenant_id,
                    )
                except (AppealResolutionError, ValueError) as exc:
                    err_payload = {
                        "ok": False,
                        "code": getattr(exc, "code", "INVALID_REQUEST"),
                        "detail": str(exc),
                    }
                    if as_json:
                        print(json.dumps(err_payload, ensure_ascii=False, indent=2))
                    else:
                        LOGGER.error("resolve-mcp-appeal failed: %s", exc)
                    return 1
        payload = {
            "ok": True,
            "appeal_id": result.appeal_id,
            "run_id": result.run_id,
            "status": result.status,
            "run_status": result.run_status,
            "reason_code": result.reason_code,
            "resolved_by": result.resolved_by,
            "idempotent_replay": result.idempotent_replay,
            "waived_entries": result.waived_entries,
            "waived_credits": result.waived_credits,
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            LOGGER.info(
                "resolved mcp appeal id=%s tenant=%s decision=%s status=%s replayed=%s",
                result.appeal_id,
                tenant_id,
                decision,
                result.status,
                result.idempotent_replay,
            )
        return 0
    finally:
        await engine.dispose()


async def waive_on_appeal_upheld_cli(
    *,
    tenant_id: UUID,
    project_id: UUID,
    operator: str,
    note: str,
    reservation_id: UUID | None = None,
    appeal_id: str | None = None,
    as_json: bool = False,
) -> int:
    """Operator CLI directly appending WAIVER_APPEAL_UPHELD rows for a project/reservation."""
    from app.application.points_ledger import PointsLedgerService

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with tenant_scope(tenant_id):
            async with factory() as session, session.begin():
                try:
                    waivers = await PointsLedgerService(
                        session, tenant_id=tenant_id
                    ).waive_on_appeal_upheld(
                        project_id,
                        reservation_id=reservation_id,
                        operator=operator,
                        note=note,
                        appeal_id=appeal_id,
                    )
                except ValueError as exc:
                    err_payload = {
                        "ok": False,
                        "code": "INVALID_REQUEST",
                        "detail": str(exc),
                    }
                    if as_json:
                        print(json.dumps(err_payload, ensure_ascii=False, indent=2))
                    else:
                        LOGGER.error("waive-on-appeal-upheld failed: %s", exc)
                    return 1
        payload = {
            "ok": True,
            "tenant_id": str(tenant_id),
            "project_id": str(project_id),
            "waived_entries": len(waivers),
            "waiver_ids": [str(w.id) for w in waivers],
            "waived_credits": sum(int(w.credits) for w in waivers),
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            LOGGER.info(
                "waived on appeal upheld project_id=%s tenant=%s entries=%s",
                project_id,
                tenant_id,
                len(waivers),
            )
        return 0
    finally:
        await engine.dispose()


async def set_tenant_quota_cli(
    *,
    tenant_id: UUID,
    quota_timezone: str | None,
    daily_credits: int | None,
    monthly_credits: int | None,
    single_run_credits: int | None,
    batch_credits: int | None,
    max_variants_per_batch: int | None,
    max_concurrent_projects: int | None,
    max_concurrent_shots: int | None,
    operator: str,
    reason: str,
    as_json: bool = False,
) -> int:
    """Operator CLI appending a tenant quota policy override + audit event."""
    from app.application.tenant_quotas import TenantQuotaService
    from app.ports.tenant_quota import TenantQuotaOverrideCommand

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        cmd = TenantQuotaOverrideCommand(
            quota_timezone=quota_timezone,
            daily_credit_limit=daily_credits,
            monthly_credit_limit=monthly_credits,
            single_run_credit_limit=single_run_credits,
            batch_credit_limit=batch_credits,
            max_variants_per_batch=max_variants_per_batch,
            max_concurrent_projects=max_concurrent_projects,
            max_concurrent_shots=max_concurrent_shots,
            reason=reason,
        )
        with tenant_scope(tenant_id):
            async with factory() as session, session.begin():
                try:
                    effective, audit = await TenantQuotaService(
                        session, tenant_id=tenant_id
                    ).set_tenant_quota_override(
                        cmd,
                        actor_id=operator,
                        actor_channel="ops_cli",
                    )
                except ValueError as exc:
                    err = {"ok": False, "code": "INVALID_REQUEST", "detail": str(exc)}
                    if as_json:
                        print(json.dumps(err, ensure_ascii=False, indent=2))
                    else:
                        LOGGER.error("set-tenant-quota failed: %s", exc)
                    return 1
        payload = {
            "ok": True,
            "tenant_id": str(tenant_id),
            "policy_id": str(effective.policy_id),
            "policy_sequence": effective.policy_sequence,
            "audit_event_id": str(audit.id),
            "timezone": effective.quota_timezone,
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            LOGGER.info(
                "tenant quota override applied tenant=%s seq=%s operator=%s",
                tenant_id,
                effective.policy_sequence,
                operator,
            )
        return 0
    finally:
        await engine.dispose()


async def cleanup_expired_uploads_cli(*, batch_size: int = 100) -> int:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        result = await reconcile_expired_direct_uploads(factory, batch_size=batch_size)
        LOGGER.info(
            "manual expired upload cleanup scanned=%s expired=%s deleted=%s",
            result.scanned,
            result.expired_count,
            result.deleted_files,
        )
        return 0
    finally:
        await engine.dispose()


async def purge_expired_reference_videos_cli(*, batch_size: int = 100) -> int:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    output_root = Path(settings.video_project_output_dir).resolve()
    object_store = _build_reconciler_object_store(output_root)
    try:
        result = await reconcile_expired_reference_videos(
            factory,
            output_root=output_root,
            object_store=object_store,
            batch_size=batch_size,
        )
        LOGGER.info(
            "manual reference video purge scanned=%s purged=%s deferred=%s timed_out=%s deleted=%s failed=%s",
            result.scanned,
            result.purged_count,
            result.deferred_count,
            result.timed_out_jobs,
            result.deleted_files,
            result.failed_deletes,
        )
        return 0 if result.failed_deletes == 0 else 1
    finally:
        await engine.dispose()


async def resolve_viral_replication_reconciling_cli(
    *,
    tenant_id: UUID,
    job_id: UUID,
    decision: str,
    operator: str,
    note: str,
    as_json: bool = False,
) -> int:
    from typing import Literal, cast

    from app.application.viral_replication import (
        ViralReplicationError,
        ViralReplicationService,
    )

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with tenant_scope(tenant_id):
            async with factory() as session, session.begin():
                try:
                    res = await ViralReplicationService(
                        session, tenant_id=tenant_id
                    ).reconcile_reconciling_job(
                        job_id=job_id,
                        decision=cast(
                            Literal["confirm_charged", "confirm_not_charged"], decision
                        ),
                        operator=operator,
                        note=note,
                    )
                except ViralReplicationError as exc:
                    payload = {"ok": False, "code": exc.code, "detail": exc.detail}
                    if as_json:
                        print(json.dumps(payload, ensure_ascii=False, indent=2))
                    else:
                        LOGGER.error("resolve-viral-replication-reconciling failed: %s", exc.code)
                    return 1
        payload = {
            "ok": True,
            "job_id": str(res.job_id),
            "status": res.status,
            "decision": res.decision,
            "reservation_id": str(res.reservation_id) if res.reservation_id else None,
            "stage": res.stage,
            "error_code": res.error_code,
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            LOGGER.info(
                "resolved viral replication reconciling job_id=%s decision=%s code=%s",
                res.job_id,
                res.decision,
                res.error_code,
            )
        return 0
    finally:
        await engine.dispose()


async def _talent_governance_cli(args: argparse.Namespace) -> int:
    from app.application.talent_rights import (
        review_or_revoke_talent_asset,
        upsert_platform_talent_asset,
        upsert_tenant_talent_asset,
    )
    from app.domain.video.avatar_rights import TalentLicenseError

    def _csv(raw: str) -> list[str]:
        return [item.strip() for item in (raw or "").split(",") if item.strip()]

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        try:
            if args.command == "upsert-platform-talent":
                async with factory() as session, session.begin():
                    view = await upsert_platform_talent_asset(
                        session,
                        asset_code=args.asset_code,
                        subject_type=args.subject_type,
                        source_kind=args.source_kind,
                        provider_catalog_ref=args.provider_catalog_ref,
                        display_label=args.display_label,
                        supported_locales=_csv(args.locales),
                        allowed_shot_kinds=_csv(args.shot_kinds),
                        allowed_regions=_csv(args.allowed_regions),
                        excluded_regions=_csv(args.excluded_regions),
                        rights_status=args.rights_status,
                        review_status=args.review_status,
                        consent_method=args.consent_method,
                        consent_proof_ref=args.consent_proof_ref,
                        actor_age_verified_adult=bool(args.adult_verified),
                        actor_id=args.operator,
                        actor_channel="ops_cli",
                    )
            elif args.command == "upsert-tenant-talent":
                with tenant_scope(args.tenant_id):
                    async with factory() as session, session.begin():
                        view = await upsert_tenant_talent_asset(
                            session,
                            tenant_id=args.tenant_id,
                            asset_code=args.asset_code,
                            subject_type=args.subject_type,
                            provider_catalog_ref=args.provider_catalog_ref,
                            display_label=args.display_label,
                            supported_locales=_csv(args.locales),
                            allowed_shot_kinds=_csv(args.shot_kinds),
                            allowed_regions=_csv(args.allowed_regions),
                            excluded_regions=_csv(args.excluded_regions),
                            rights_status=args.rights_status,
                            review_status=args.review_status,
                            consent_method=args.consent_method,
                            consent_proof_ref=args.consent_proof_ref,
                            actor_age_verified_adult=bool(args.adult_verified),
                            actor_id=args.operator,
                            actor_channel="ops_cli",
                        )
            elif args.command == "review-talent-asset":
                async with factory() as session, session.begin():
                    view = await review_or_revoke_talent_asset(
                        session,
                        owner_scope=args.owner_scope,
                        asset_id=args.asset_id,
                        tenant_id=args.tenant_id,
                        review_status=args.review_status,
                        rights_status=args.rights_status,
                        actor_id=args.operator,
                        actor_channel="ops_cli",
                        reason=args.reason,
                    )
            else:
                async with factory() as session, session.begin():
                    view = await review_or_revoke_talent_asset(
                        session,
                        owner_scope=args.owner_scope,
                        asset_id=args.asset_id,
                        tenant_id=args.tenant_id,
                        rights_status="revoked",
                        actor_id=args.operator,
                        actor_channel="ops_cli",
                        reason=args.reason,
                    )
        except (TalentLicenseError, ValueError) as exc:
            err = {"ok": False, "code": getattr(exc, "code", "INVALID_REQUEST"), "detail": str(exc)}
            if args.as_json:
                print(json.dumps(err, ensure_ascii=False, indent=2))
            else:
                LOGGER.error("%s failed: %s", args.command, exc)
            return 1
        payload = {"ok": True, **view.to_seller_public_dict()}
        if args.as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            LOGGER.info("%s succeeded id=%s code=%s", args.command, view.id, view.asset_code)
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    configure_logging(component="reconciler")
    args = parse_args()
    if args.command == "retry-dead-letter":
        if args.job_id is not None:
            asyncio.run(retry_dead_letter(args.job_id, tenant_id=args.tenant_id))
        else:
            asyncio.run(
                retry_dead_letter_video_project(args.project_id, tenant_id=args.tenant_id)
            )
    elif args.command == "reconcile-points-ledger":
        raise SystemExit(
            asyncio.run(
                reconcile_points_ledger(
                    tenant_id=args.tenant_id,
                    report_date=args.report_date,
                    as_json=args.as_json,
                )
            )
        )
    elif args.command == "cleanup-expired-uploads":
        raise SystemExit(
            asyncio.run(cleanup_expired_uploads_cli(batch_size=args.batch_size))
        )
    elif args.command == "purge-expired-reference-videos":
        raise SystemExit(
            asyncio.run(purge_expired_reference_videos_cli(batch_size=args.batch_size))
        )
    elif args.command == "resolve-viral-replication-reconciling":
        raise SystemExit(
            asyncio.run(
                resolve_viral_replication_reconciling_cli(
                    tenant_id=args.tenant_id,
                    job_id=args.job_id,
                    decision=args.decision,
                    operator=args.operator,
                    note=args.note,
                    as_json=args.as_json,
                )
            )
        )
    elif args.command == "resolve-frozen-waiver":
        raise SystemExit(
            asyncio.run(
                resolve_frozen_waiver_cli(
                    tenant_id=args.tenant_id,
                    waiver_id=args.waiver_id,
                    decision=args.decision,
                    operator=args.operator,
                    note=args.note,
                    as_json=args.as_json,
                )
            )
        )
    elif args.command == "resolve-mcp-appeal":
        raise SystemExit(
            asyncio.run(
                resolve_mcp_appeal_cli(
                    tenant_id=args.tenant_id,
                    appeal_id=args.appeal_id,
                    decision=args.decision,
                    operator=args.operator,
                    note=args.note,
                    as_json=args.as_json,
                )
            )
        )
    elif args.command == "waive-on-appeal-upheld":
        raise SystemExit(
            asyncio.run(
                waive_on_appeal_upheld_cli(
                    tenant_id=args.tenant_id,
                    project_id=args.project_id,
                    reservation_id=args.reservation_id,
                    appeal_id=args.appeal_id,
                    operator=args.operator,
                    note=args.note,
                    as_json=args.as_json,
                )
            )
        )
    elif args.command == "set-tenant-quota":
        raise SystemExit(
            asyncio.run(
                set_tenant_quota_cli(
                    tenant_id=args.tenant_id,
                    quota_timezone=args.quota_timezone,
                    daily_credits=args.daily_credits,
                    monthly_credits=args.monthly_credits,
                    single_run_credits=args.single_run_credits,
                    batch_credits=args.batch_credits,
                    max_variants_per_batch=args.max_variants_per_batch,
                    max_concurrent_projects=args.max_concurrent_projects,
                    max_concurrent_shots=args.max_concurrent_shots,
                    operator=args.operator,
                    reason=args.reason,
                    as_json=args.as_json,
                )
            )
        )
    elif args.command in {"upsert-platform-talent", "upsert-tenant-talent", "review-talent-asset", "revoke-talent-asset"}:
        raise SystemExit(asyncio.run(_talent_governance_cli(args)))
    else:
        asyncio.run(run_forever())
