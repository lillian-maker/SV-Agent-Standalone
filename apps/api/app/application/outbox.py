import inspect
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.repositories import JobRepository, OutboxRepository
from app.adapters.db.tenant_guard import get_active_tenant_id, tenant_scope
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.domain.jobs.entities import JobType
from app.domain.video.projects import VideoProjectStatus, VideoStepStatus
from app.settings import settings

TaskDispatcher = Callable[..., Any]

VIDEO_PROJECT_TASK_NAME = "app.worker.tasks.run_video_project_step"
OUTBOX_DEAD_LETTER_CODES = frozenset(
    {"OUTBOX_MAX_DELIVERY_ATTEMPTS", "OUTBOX_MAX_DELIVERY_AGE"}
)

TASK_NAME_BY_JOB_TYPE = {
    JobType.PRODUCT_IMPORT: "app.worker.tasks.import_product",
    JobType.SCRIPT_GENERATION: "app.worker.tasks.generate_script",
}


def task_name_for(job_type: JobType) -> str:
    return TASK_NAME_BY_JOB_TYPE[job_type]


def _invoke_dispatcher(
    dispatcher: TaskDispatcher,
    task_name: str,
    entity_id: UUID,
    tenant_id: UUID,
    *,
    shot_version_id: UUID | None = None,
) -> None:
    """Invoke a dispatcher with explicit tenant_id (supports legacy 2-arg test stubs)."""
    try:
        params = list(inspect.signature(dispatcher).parameters.values())
    except (TypeError, ValueError):
        if shot_version_id is not None:
            dispatcher(task_name, entity_id, tenant_id, shot_version_id=shot_version_id)
        else:
            dispatcher(task_name, entity_id, tenant_id)
        return
    accepts_varargs = any(
        p.kind is inspect.Parameter.VAR_POSITIONAL for p in params
    )
    accepts_varkw = any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params
    )
    has_shot_kw = any(p.name == "shot_version_id" for p in params)
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if shot_version_id is not None and (accepts_varkw or has_shot_kw):
        dispatcher(task_name, entity_id, tenant_id, shot_version_id=shot_version_id)
    elif accepts_varargs or len(positional) >= 3:
        dispatcher(task_name, entity_id, tenant_id)
    else:
        dispatcher(task_name, entity_id)


@dataclass(frozen=True, slots=True)
class PublishResult:
    claimed: int = 0
    published: int = 0
    failed: int = 0
    dead_lettered: int = 0


def _backoff_seconds(*, attempt: int, base_seconds: int, max_seconds: int) -> int:
    return min(base_seconds * (2 ** max(attempt - 1, 0)), max_seconds)


@asynccontextmanager
async def _transaction(session: AsyncSession) -> AsyncIterator[None]:
    transaction = session.begin_nested() if session.in_transaction() else session.begin()
    async with transaction:
        yield


async def publish_pending_outbox(
    session: AsyncSession,
    dispatcher: TaskDispatcher,
    *,
    limit: int = 1,
    lease_seconds: int = 30,
    job_id: UUID | None = None,
    max_delivery_attempts: int | None = None,
    max_delivery_age_seconds: int | None = None,
    retry_base_seconds: int | None = None,
    retry_max_seconds: int | None = None,
    system_mode: bool | None = None,
) -> PublishResult:
    """Claim and publish due work without turning broker failure into Job failure."""

    use_system_mode = (
        system_mode
        if system_mode is not None
        else (session.info.get("tenant_id") is None and get_active_tenant_id() is None)
    )
    max_delivery_attempts = max_delivery_attempts or settings.outbox_max_delivery_attempts
    max_delivery_age_seconds = (
        settings.outbox_max_delivery_age_seconds
        if max_delivery_age_seconds is None
        else max_delivery_age_seconds
    )
    retry_base_seconds = (
        settings.outbox_retry_base_seconds if retry_base_seconds is None else retry_base_seconds
    )
    retry_max_seconds = (
        settings.outbox_retry_max_seconds if retry_max_seconds is None else retry_max_seconds
    )
    result = PublishResult()
    for _ in range(limit):
        async with _transaction(session):
            outbox = OutboxRepository(session, system_mode=use_system_mode)
            dead_letter = await outbox.dead_letter_due(
                max_delivery_attempts=max_delivery_attempts,
                max_delivery_age_seconds=max_delivery_age_seconds,
                job_id=job_id,
            )
            if dead_letter is not None:
                with tenant_scope(dead_letter.tenant_id):
                    job_repo = JobRepository(session, tenant_id=dead_letter.tenant_id)
                    job = await job_repo.get(dead_letter.job_id, for_update=True)
                    if job is None:
                        raise LookupError(f"outbox job {dead_letter.job_id} does not exist")
                    await job_repo.append_event(
                        job,
                        event_type="dispatch_dead_lettered",
                        error_code=dead_letter.dead_letter_code,
                        error_detail="Task broker delivery requires operator recovery.",
                    )
                event = None
            else:
                event = await outbox.claim_due(lease_seconds=lease_seconds, job_id=job_id)
                if event is not None:
                    with tenant_scope(event.tenant_id):
                        job_repo = JobRepository(session, tenant_id=event.tenant_id)
                        job = await job_repo.get(event.job_id, for_update=True)
                        if job is None:
                            raise LookupError(f"outbox job {event.job_id} does not exist")
                        await job_repo.append_event(
                            job,
                            event_type="dispatch_leased",
                            error_code=None,
                            error_detail=None,
                        )

        if dead_letter is not None:
            result = PublishResult(
                claimed=result.claimed,
                published=result.published,
                failed=result.failed,
                dead_lettered=result.dead_lettered + 1,
            )
            continue
        if event is None:
            return result

        result = PublishResult(
            claimed=result.claimed + 1,
            published=result.published,
            failed=result.failed,
            dead_lettered=result.dead_lettered,
        )
        assert event.lease_token is not None
        try:
            _invoke_dispatcher(dispatcher, event.task_name, event.job_id, event.tenant_id)
        except OSError:
            async with _transaction(session):
                with tenant_scope(event.tenant_id):
                    released = await OutboxRepository(
                        session, tenant_id=event.tenant_id
                    ).release(
                        event_id=event.id,
                        lease_token=event.lease_token,
                        error_code="BROKER_UNAVAILABLE",
                        error_detail="The task broker did not accept the dispatch.",
                        backoff_seconds=_backoff_seconds(
                            attempt=event.delivery_attempt_count,
                            base_seconds=retry_base_seconds,
                            max_seconds=retry_max_seconds,
                        ),
                    )
                    if released:
                        job_repo = JobRepository(session, tenant_id=event.tenant_id)
                        job = await job_repo.get(event.job_id, for_update=True)
                        if job is None:
                            raise LookupError(f"outbox job {event.job_id} does not exist")
                        await job_repo.append_event(
                            job,
                            event_type="dispatch_retry_scheduled",
                            error_code="BROKER_UNAVAILABLE",
                            error_detail="The task broker did not accept the dispatch.",
                        )
                        result = PublishResult(
                            claimed=result.claimed,
                            published=result.published,
                            failed=result.failed + 1,
                            dead_lettered=result.dead_lettered,
                        )
            continue

        async with _transaction(session):
            with tenant_scope(event.tenant_id):
                published = await OutboxRepository(
                    session, tenant_id=event.tenant_id
                ).mark_published(event_id=event.id, lease_token=event.lease_token)
                if published:
                    job_repo = JobRepository(session, tenant_id=event.tenant_id)
                    job = await job_repo.get(event.job_id, for_update=True)
                    if job is None:
                        raise LookupError(f"outbox job {event.job_id} does not exist")
                    await job_repo.append_event(
                        job,
                        event_type="dispatch_published",
                        error_code=None,
                        error_detail=None,
                    )
                    result = PublishResult(
                        claimed=result.claimed,
                        published=result.published + 1,
                        failed=result.failed,
                        dead_lettered=result.dead_lettered,
                    )
    return result


async def publish_job_outbox(
    session: AsyncSession,
    dispatcher: TaskDispatcher,
    *,
    job_id: UUID,
    lease_seconds: int = 30,
) -> PublishResult:
    """Nudge one newly created/replayed Job without stealing another Job's work."""

    return await publish_pending_outbox(
        session,
        dispatcher,
        limit=1,
        lease_seconds=lease_seconds,
        job_id=job_id,
    )


async def reconcile_pending_outbox(
    session_factory: async_sessionmaker[AsyncSession],
    dispatcher: TaskDispatcher,
    *,
    limit: int = 100,
    lease_seconds: int = 30,
) -> PublishResult:
    """Run a bounded cross-tenant reconciliation pass from the reconciler process."""

    result = PublishResult()
    for _ in range(limit):
        async with session_factory() as session:
            current = await publish_pending_outbox(
                session,
                dispatcher,
                limit=1,
                lease_seconds=lease_seconds,
                system_mode=True,
            )
        result = PublishResult(
            claimed=result.claimed + current.claimed,
            published=result.published + current.published,
            failed=result.failed + current.failed,
            dead_lettered=result.dead_lettered + current.dead_lettered,
        )
        if current.claimed == 0 and current.dead_lettered == 0:
            return result
    return result


async def retry_dead_outbox(session: AsyncSession, *, job_id: UUID) -> Any:
    """Requeue a dead broker delivery from a deployment-channel operator command."""

    async with _transaction(session):
        outbox = OutboxRepository(session)
        event = await outbox.retry_dead(job_id=job_id)
        if event is None:
            raise ValueError("job is not a dead queued delivery")
        job_repo = JobRepository(session, tenant_id=event.tenant_id)
        job = await job_repo.get(job_id, for_update=True)
        if job is None:
            raise LookupError(f"outbox job {job_id} does not exist")
        await job_repo.append_event(
            job,
            event_type="dispatch_manual_retry_scheduled",
            error_code=None,
            error_detail=None,
        )
        return job


async def publish_pending_video_project_outbox(
    session: AsyncSession,
    dispatcher: TaskDispatcher,
    *,
    limit: int = 1,
    lease_seconds: int = 30,
    outbox_id: UUID | None = None,
    max_delivery_attempts: int | None = None,
    max_delivery_age_seconds: int | None = None,
    retry_base_seconds: int | None = None,
    retry_max_seconds: int | None = None,
    system_mode: bool | None = None,
) -> PublishResult:
    """Claim and publish due video-project step dispatches."""

    use_system_mode = (
        system_mode
        if system_mode is not None
        else (session.info.get("tenant_id") is None and get_active_tenant_id() is None)
    )
    max_delivery_attempts = max_delivery_attempts or settings.outbox_max_delivery_attempts
    max_delivery_age_seconds = (
        settings.outbox_max_delivery_age_seconds
        if max_delivery_age_seconds is None
        else max_delivery_age_seconds
    )
    retry_base_seconds = (
        settings.outbox_retry_base_seconds if retry_base_seconds is None else retry_base_seconds
    )
    retry_max_seconds = (
        settings.outbox_retry_max_seconds if retry_max_seconds is None else retry_max_seconds
    )
    result = PublishResult()
    for _ in range(limit):
        async with _transaction(session):
            outbox = VideoProjectOutboxRepository(session, system_mode=use_system_mode)
            dead_letter = await outbox.dead_letter_due(
                max_delivery_attempts=max_delivery_attempts,
                max_delivery_age_seconds=max_delivery_age_seconds,
                outbox_id=outbox_id,
            )
            if dead_letter is not None:
                with tenant_scope(dead_letter.tenant_id):
                    if dead_letter.shot_version_id is not None:
                        from app.adapters.db.video_shot_repository import VideoShotRepository

                        shots_repo = VideoShotRepository(session, tenant_id=dead_letter.tenant_id)
                        code = dead_letter.dead_letter_code or "OUTBOX_MAX_DELIVERY_ATTEMPTS"
                        await shots_repo.update_shot_version(
                            dead_letter.shot_version_id,
                            values={"status": "failed", "error_code": code},
                        )
                        if dead_letter.shot_id is not None:
                            shot = await shots_repo.get_shot(
                                dead_letter.project_id,
                                dead_letter.shot_id,
                                include_archived=True,
                            )
                            if (
                                shot is not None
                                and shot.current_version_id == dead_letter.shot_version_id
                            ):
                                await shots_repo.update_shot(
                                    dead_letter.project_id,
                                    dead_letter.shot_id,
                                    values={"status": "failed"},
                                )
                    else:
                        projects = VideoProjectRepository(session, tenant_id=dead_letter.tenant_id)
                        project = await projects.get_for_update(dead_letter.project_id)
                        if (
                            project is not None
                            and project.status is VideoProjectStatus.RUNNING
                            and project.current_step is not None
                            and project.current_step.status is VideoStepStatus.RUNNING
                            and project.revision == dead_letter.project_revision
                        ):
                            code = dead_letter.dead_letter_code or "OUTBOX_MAX_DELIVERY_ATTEMPTS"
                            failed = project.fail_current_step(
                                error_code=code,
                                error_message=(
                                    "Task broker delivery exhausted retries and was dead-lettered. "
                                    "Retry after the broker recovers."
                                ),
                            )
                            await projects.save(failed)
                            await projects.append_event(
                                project.id,
                                "video.project.dispatch_dead_lettered",
                                {
                                    "step": dead_letter.step_key,
                                    "error_code": code,
                                    "outbox_id": str(dead_letter.id),
                                    "delivery_attempt_count": dead_letter.delivery_attempt_count,
                                },
                            )
                event = None
            else:
                event = await outbox.claim_due(lease_seconds=lease_seconds, outbox_id=outbox_id)
                if event is not None:
                    with tenant_scope(event.tenant_id):
                        await VideoProjectRepository(
                            session, tenant_id=event.tenant_id
                        ).append_event(
                            event.project_id,
                            "video.project.dispatch_leased",
                            {
                                "step": event.step_key,
                                "outbox_id": str(event.id),
                                "delivery_attempt_count": event.delivery_attempt_count,
                            },
                        )

        if dead_letter is not None:
            result = PublishResult(
                claimed=result.claimed,
                published=result.published,
                failed=result.failed,
                dead_lettered=result.dead_lettered + 1,
            )
            continue
        if event is None:
            return result

        result = PublishResult(
            claimed=result.claimed + 1,
            published=result.published,
            failed=result.failed,
            dead_lettered=result.dead_lettered,
        )
        assert event.lease_token is not None
        try:
            _invoke_dispatcher(
                dispatcher,
                event.task_name,
                event.project_id,
                event.tenant_id,
                shot_version_id=event.shot_version_id,
            )
        except OSError:
            async with _transaction(session):
                with tenant_scope(event.tenant_id):
                    released = await VideoProjectOutboxRepository(
                        session, tenant_id=event.tenant_id
                    ).release(
                        event_id=event.id,
                        lease_token=event.lease_token,
                        error_code="BROKER_UNAVAILABLE",
                        error_detail="The task broker did not accept the dispatch.",
                        backoff_seconds=_backoff_seconds(
                            attempt=event.delivery_attempt_count,
                            base_seconds=retry_base_seconds,
                            max_seconds=retry_max_seconds,
                        ),
                    )
                    if released:
                        await VideoProjectRepository(
                            session, tenant_id=event.tenant_id
                        ).append_event(
                            event.project_id,
                            "video.project.dispatch_retry_scheduled",
                            {
                                "step": event.step_key,
                                "outbox_id": str(event.id),
                                "error_code": "BROKER_UNAVAILABLE",
                            },
                        )
                        result = PublishResult(
                            claimed=result.claimed,
                            published=result.published,
                            failed=result.failed + 1,
                            dead_lettered=result.dead_lettered,
                        )
            continue

        async with _transaction(session):
            with tenant_scope(event.tenant_id):
                published = await VideoProjectOutboxRepository(
                    session, tenant_id=event.tenant_id
                ).mark_published(event_id=event.id, lease_token=event.lease_token)
                if published:
                    await VideoProjectRepository(
                        session, tenant_id=event.tenant_id
                    ).append_event(
                        event.project_id,
                        "video.project.dispatch_published",
                        {
                            "step": event.step_key,
                            "outbox_id": str(event.id),
                        },
                    )
                    result = PublishResult(
                        claimed=result.claimed,
                        published=result.published + 1,
                        failed=result.failed,
                        dead_lettered=result.dead_lettered,
                    )
    return result


async def publish_video_project_outbox(
    session: AsyncSession,
    dispatcher: TaskDispatcher,
    *,
    outbox_id: UUID,
    lease_seconds: int = 30,
) -> PublishResult:
    """Best-effort immediate nudge for one newly enqueued video-project dispatch."""

    return await publish_pending_video_project_outbox(
        session,
        dispatcher,
        limit=1,
        lease_seconds=lease_seconds,
        outbox_id=outbox_id,
    )


async def reconcile_video_project_outbox(
    session_factory: async_sessionmaker[AsyncSession],
    dispatcher: TaskDispatcher,
    *,
    limit: int = 100,
    lease_seconds: int = 30,
) -> PublishResult:
    """Run a bounded cross-tenant video-project outbox reconciliation pass."""

    result = PublishResult()
    for _ in range(limit):
        async with session_factory() as session:
            current = await publish_pending_video_project_outbox(
                session,
                dispatcher,
                limit=1,
                lease_seconds=lease_seconds,
                system_mode=True,
            )
        result = PublishResult(
            claimed=result.claimed + current.claimed,
            published=result.published + current.published,
            failed=result.failed + current.failed,
            dead_lettered=result.dead_lettered + current.dead_lettered,
        )
        if current.claimed == 0 and current.dead_lettered == 0:
            return result
    return result


async def retry_dead_video_project_outbox(
    session: AsyncSession,
    *,
    project_id: UUID,
) -> UUID:
    """Requeue a dead video-project dispatch from a deployment operator channel."""

    async with _transaction(session):
        outbox = VideoProjectOutboxRepository(session)
        projects = VideoProjectRepository(session)
        requeued = await outbox.retry_dead(project_id=project_id)
        if requeued is not None:
            await projects.append_event(
                project_id,
                "video.project.dispatch_manual_retry_scheduled",
                {"step": requeued.step_key, "outbox_id": str(requeued.id)},
            )
            return requeued.id

        project = await projects.get_for_update(project_id)
        if project is None:
            raise ValueError("video project does not exist")
        step = project.current_step
        if (
            project.status is not VideoProjectStatus.FAILED
            or step is None
            or step.status is not VideoStepStatus.FAILED
            or step.error_code not in OUTBOX_DEAD_LETTER_CODES
        ):
            raise ValueError("video project has no dead-lettered dispatch to retry")
        retried = project.retry_failed_step()
        await projects.save(retried)
        recovered = retried.start_current_step()
        recovered_step = recovered.current_step
        if recovered_step is None:
            raise ValueError("video project has no current step to dispatch")
        await projects.save(recovered)
        record = await outbox.enqueue(
            project_id,
            step_key=recovered_step.key.value,
            project_revision=recovered.revision,
            task_name=VIDEO_PROJECT_TASK_NAME,
            dispatch_seq=0,
        )
        await projects.append_event(
            project_id,
            "video.project.dispatch_manual_retry_scheduled",
            {
                "step": recovered_step.key.value,
                "outbox_id": str(record.id),
                "from_error_code": step.error_code,
            },
        )
        return record.id
