"""Internal Prometheus /metrics endpoint protected by a dedicated scrape token."""

from __future__ import annotations

import asyncio
import hmac
import logging
from contextlib import suppress
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import OutboxEventRecord
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION
from app.adapters.db.video_project_models import (
    VideoProjectOutboxEventRecord,
    WorkerDeadLetterRecord,
)
from app.adapters.db.viral_replication_models import ViralReplicationOutboxEventRecord
from app.api.problems import problem_response
from app.application.paid_calls_guard import is_paid_calls_enabled
from app.observability import metrics as metrics_module
from app.observability.metrics import METRICS_REGISTRY, render_metrics
from app.settings import settings

LOGGER = logging.getLogger(__name__)
router = APIRouter(tags=["observability"])

METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
METRICS_TOKEN_HEADER = "X-Metrics-Token"
_PG_METRICS_TIMEOUT_SECONDS = 1.5


def _extract_scrape_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            candidate = parts[1].strip()
            return candidate or None
        return None
    header_token = request.headers.get(METRICS_TOKEN_HEADER.lower(), "").strip()
    return header_token or None


async def _refresh_pg_metrics(session: AsyncSession) -> tuple[int, dict[str, int]] | None:
    """Query cross-process outbox dead-letter gauge and worker_dead_letters failure counts."""
    sys_opt = {SYSTEM_QUERY_EXECUTION_OPTION: True}

    async def _query() -> tuple[int, dict[str, int]]:
        job_dead = int(
            await session.scalar(
                select(func.count(OutboxEventRecord.id))
                .where(OutboxEventRecord.delivery_state == "dead")
                .execution_options(**sys_opt)
            )
            or 0
        )
        vp_dead = int(
            await session.scalar(
                select(func.count(VideoProjectOutboxEventRecord.id))
                .where(VideoProjectOutboxEventRecord.delivery_state == "dead")
                .execution_options(**sys_opt)
            )
            or 0
        )
        vr_dead = int(
            await session.scalar(
                select(func.count(ViralReplicationOutboxEventRecord.id))
                .where(ViralReplicationOutboxEventRecord.delivery_state == "dead")
                .execution_options(**sys_opt)
            )
            or 0
        )
        dl_rows = (
            await session.execute(
                select(
                    WorkerDeadLetterRecord.task_name,
                    func.count(WorkerDeadLetterRecord.id),
                )
                .group_by(WorkerDeadLetterRecord.task_name)
                .execution_options(**sys_opt)
            )
        ).all()
        worker_failures = {str(task_name): int(count or 0) for task_name, count in dl_rows}
        return job_dead + vp_dead + vr_dead, worker_failures

    try:
        return await asyncio.wait_for(_query(), timeout=_PG_METRICS_TIMEOUT_SECONDS)
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        LOGGER.warning(
            "failed to refresh PostgreSQL operational metrics during scrape",
            extra={
                "event": "metrics_pg_refresh_failed",
                "error_type": type(exc).__name__,
            },
        )
        with suppress(SQLAlchemyError, OSError):
            await session.rollback()
        return None


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    expected_secret = settings.metrics_scrape_token
    expected = expected_secret.get_secret_value().strip() if expected_secret is not None else ""
    if not expected:
        return problem_response(
            request,
            status=403,
            code="ACCESS_GUARD_MISCONFIGURED",
            title="Metrics unavailable",
            detail="Metrics scrape token is not configured.",
        )

    presented = _extract_scrape_token(request)
    if not presented or not hmac.compare_digest(
        presented.encode("utf-8"), expected.encode("utf-8")
    ):
        return problem_response(
            request,
            status=401,
            code="ACCESS_TOKEN_INVALID",
            title="Authentication required",
            detail="Valid metrics scrape token is required.",
        )

    await is_paid_calls_enabled()

    heartbeat_age = await asyncio.to_thread(metrics_module.read_reconciler_heartbeat_age_sync)
    METRICS_REGISTRY.set_reconciler_last_heartbeat_age_seconds(heartbeat_age)

    redis_worker_counts = await asyncio.to_thread(
        metrics_module.read_worker_task_outcomes_redis_sync
    )
    pg_result = await _refresh_pg_metrics(session)
    if pg_result is not None:
        outbox_dead_total, pg_worker_failures = pg_result
        METRICS_REGISTRY.set_outbox_dead_letters_current(outbox_dead_total)
        # Only snapshot the worker Counter when BOTH sources succeeded this round;
        # otherwise retain previous values so transient blips never trigger false resets.
        if redis_worker_counts is not None:
            merged_worker_counts: dict[tuple[str, str], int] = dict(redis_worker_counts)
            for task_name, pg_count in pg_worker_failures.items():
                key = (task_name, "failure")
                merged_worker_counts[key] = merged_worker_counts.get(key, 0) + pg_count
            METRICS_REGISTRY.set_worker_tasks_snapshot(merged_worker_counts)

    return PlainTextResponse(
        content=render_metrics(),
        status_code=200,
        media_type=METRICS_CONTENT_TYPE,
        headers={"Cache-Control": "no-store"},
    )
