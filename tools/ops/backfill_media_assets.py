"""Standalone idempotent backfill CLI for the M3-2 Media Asset Library.

Usage:
    python -m tools.ops.backfill_media_assets --dry-run
    python -m tools.ops.backfill_media_assets --execute [--tenant-id <uuid>]

Never runs inside Alembic migrations. Reads only database metadata and controlled
local/object storage paths (never touches repository outputs/). Missing historical
artifacts are registered with storage_status='missing_artifact' without fabricating
hashes or files and remain blocked from download and reuse.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID

from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION, tenant_scope
from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    VideoProjectRecord,
)
from app.adapters.db.video_project_repository import _entity
from app.adapters.storage.object_store import build_object_store
from app.application.media_assets import MediaAssetService
from app.domain.video.media_assets import MediaAssetEventType
from app.domain.video.projects import VideoStepStatus
from app.ports.object_store import ObjectStore
from app.settings import settings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


@dataclass
class BackfillReport:
    dry_run: bool
    projects_scanned: int = 0
    steps_scanned: int = 0
    assets_created: int = 0
    assets_skipped_existing: int = 0
    missing_artifacts: int = 0
    reviews_synced: int = 0


async def backfill_media_assets(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    output_root: Path,
    object_store: ObjectStore | None = None,
    tenant_id: UUID | None = None,
    dry_run: bool = True,
) -> BackfillReport:
    report = BackfillReport(dry_run=dry_run)
    stmt = select(VideoProjectRecord.id, VideoProjectRecord.tenant_id).order_by(
        VideoProjectRecord.created_at.asc(),
        VideoProjectRecord.id.asc(),
    )
    if tenant_id is not None:
        stmt = stmt.where(VideoProjectRecord.tenant_id == tenant_id)
    async with session_factory() as session:
        rows = list(
            (
                await session.execute(
                    stmt.execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
            ).all()
        )

    for project_id, owner_tenant_id in rows:
        report.projects_scanned += 1
        with tenant_scope(owner_tenant_id):
            async with session_factory() as session:
                tx = await session.begin()
                try:
                    record = await session.scalar(
                        select(VideoProjectRecord).where(
                            VideoProjectRecord.id == project_id,
                            VideoProjectRecord.tenant_id == owner_tenant_id,
                        )
                    )
                    if record is None:
                        await tx.rollback()
                        continue
                    project = _entity(record)
                    service = MediaAssetService(
                        session,
                        output_root=output_root,
                        object_store=object_store,
                        tenant_id=owner_tenant_id,
                    )
                    for step in project.steps:
                        if step.status is not VideoStepStatus.COMPLETED or not isinstance(
                            step.output, dict
                        ):
                            continue
                        report.steps_scanned += 1
                        stats = await service.register_from_step_output(
                            project,
                            step,
                            step.output,
                            event_type=MediaAssetEventType.BACKFILLED,
                            allow_missing_artifact=True,
                        )
                        report.assets_created += stats.created
                        report.assets_skipped_existing += stats.skipped_existing
                        report.missing_artifacts += stats.missing_artifacts

                        gate_decision = step.output.get("gate_decision")
                        if step.gate_after is not None and isinstance(gate_decision, str):
                            report.reviews_synced += await service.sync_project_gate_decision(
                                project.id,
                                gate_key=step.gate_after.value,
                                decision=gate_decision,
                                actor_id="backfill",
                            )

                    review_event = await session.scalar(
                        select(VideoProjectEventRecord)
                        .where(
                            VideoProjectEventRecord.project_id == project.id,
                            VideoProjectEventRecord.event_type == "video.project.human_reviewed",
                        )
                        .order_by(VideoProjectEventRecord.sequence.desc())
                        .limit(1)
                    )
                    if review_event is not None and isinstance(review_event.payload, dict):
                        decision = review_event.payload.get("decision")
                        tech = review_event.payload.get("technical_verdict")
                        reviewer = review_event.payload.get("reviewer")
                        if isinstance(decision, str) and isinstance(tech, str):
                            report.reviews_synced += await service.sync_project_human_review(
                                project.id,
                                technical_verdict=tech,
                                human_review_decision=decision,
                                reviewer=str(reviewer or "backfill"),
                                reviewed_at=review_event.created_at,
                            )
                    if dry_run:
                        await tx.rollback()
                    else:
                        await tx.commit()
                except Exception:
                    if tx.is_active:
                        await tx.rollback()
                    raise
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Backfill historical video project outputs into media_assets."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Scan and report without committing any database writes (default).",
    )
    mode.add_argument(
        "--execute",
        action="store_true",
        help="Commit backfilled media_assets rows idempotently.",
    )
    parser.add_argument(
        "--tenant-id",
        type=UUID,
        default=None,
        help="Optional tenant UUID filter.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Override video project output directory.",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Override REM_DATABASE_URL.",
    )
    return parser


async def _run_cli(args: argparse.Namespace) -> BackfillReport:
    db_url = args.database_url or settings.database_url
    output_root = (args.output_dir or Path(settings.video_project_output_dir)).resolve()
    store = build_object_store(
        output_root,
        bucket=settings.cos_bucket,
        region=settings.cos_region,
        secret_id=(
            settings.cos_secret_id.get_secret_value() if settings.cos_secret_id is not None else ""
        ),
        secret_key=(
            settings.cos_secret_key.get_secret_value()
            if settings.cos_secret_key is not None
            else ""
        ),
        prefix=settings.cos_prefix,
        legacy_read_prefixes=settings.parsed_cos_legacy_read_prefixes(),
        default_presign_ttl_seconds=settings.cos_presign_ttl_seconds,
    )
    engine = create_async_engine(db_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        return await backfill_media_assets(
            factory,
            output_root=output_root,
            object_store=store,
            tenant_id=args.tenant_id,
            dry_run=not args.execute,
        )
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    report = asyncio.run(_run_cli(args))
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
