import argparse
import asyncio
import logging
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.db.tenant_guard import tenant_scope
from app.application.outbox import (
    publish_job_outbox,
    publish_video_project_outbox,
    reconcile_pending_outbox,
    reconcile_video_project_outbox,
    retry_dead_outbox,
    retry_dead_video_project_outbox,
)
from app.observability.logging import configure_logging
from app.observability.metrics import METRICS_REGISTRY
from app.settings import settings
from app.worker.tasks import dispatch_job, dispatch_video_project_step

LOGGER = logging.getLogger(__name__)
RECONCILE_INTERVAL_SECONDS = 5


async def run_once() -> None:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        job_result = await reconcile_pending_outbox(factory, dispatch_job)
        if job_result.dead_lettered:
            METRICS_REGISTRY.inc_outbox_dead_letters(job_result.dead_lettered)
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
        video_result = await reconcile_video_project_outbox(
            factory, dispatch_video_project_step
        )
        if video_result.dead_lettered:
            METRICS_REGISTRY.inc_outbox_dead_letters(video_result.dead_lettered)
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Outbox reconciler operator commands")
    commands = parser.add_subparsers(dest="command")
    retry = commands.add_parser("retry-dead-letter")
    target = retry.add_mutually_exclusive_group(required=True)
    target.add_argument("--job-id", type=UUID)
    target.add_argument("--project-id", type=UUID)
    retry.add_argument("--tenant-id", type=UUID, required=True)
    retry.add_argument("--confirm", choices=["DEAD_LETTER_RETRY"], required=True)
    return parser.parse_args()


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
    else:
        asyncio.run(run_forever())
