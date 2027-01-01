import inspect
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.repositories import JobRepository, OutboxRepository
from app.adapters.db.tenant_guard import get_active_tenant_id, tenant_scope
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.domain.jobs.entities import JobType
from app.domain.sage_contracts.error_codes import (
    GENERIC_SHOT_USER_MESSAGE,
    seller_user_message,
)
from app.domain.video.projects import VideoProjectStatus, VideoStepStatus
from app.observability.logging import redact_text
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
    queue_name: str | None = None,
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
    has_queue_kw = any(p.name == "queue_name" for p in params)
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    kwargs: dict[str, Any] = {}
    if shot_version_id is not None and (accepts_varkw or has_shot_kw):
        kwargs["shot_version_id"] = shot_version_id
    if queue_name is not None and (accepts_varkw or has_queue_kw):
        kwargs["queue_name"] = queue_name
    if kwargs:
        dispatcher(task_name, entity_id, tenant_id, **kwargs)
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


@dataclass(frozen=True, slots=True)
class ShotVersionAttemptClosure:
    """Result of closing all open submit attempts for a shot version."""

    requires_reconcile: bool
    active_credits: int
    settled_credits: int
    released_credits: int


async def close_open_shot_version_attempts(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
    shot_version_id: UUID,
    error_code: str,
    error_detail: str,
    release_source: str = "dead_letter",
    now: datetime | None = None,
) -> ShotVersionAttemptClosure:
    """Lock and close all open submit attempts for a shot version against the ledger.

    - Any ``accepted``/``unreconciled`` attempt with no terminal ledger entry MUST NOT be
      blindly released or marked failed: transition ``accepted`` -> ``unreconciled`` and
      return ``requires_reconcile=True``.
    - Settled attempts are marked ``reconciled_charged``.
    - Unsettled ``attempting`` (or already-released) attempts are marked
      ``rejected_not_charged`` and released on the ledger if still open.
    - Also sweeps any dangling active reserve rows tied to this shot version's attempts.
    """
    from sqlalchemy import select

    from app.adapters.db.points_ledger_models import PointsLedgerEntryRecord
    from app.adapters.db.points_ledger_repository import PointsLedgerRepository
    from app.adapters.db.video_project_models import VideoProjectSubmitAttemptRecord
    from app.adapters.db.video_project_submit_repository import (
        VideoProjectSubmitRepository,
    )
    from app.application.points_ledger import PointsLedgerService

    submit_repo = VideoProjectSubmitRepository(session, tenant_id=tenant_id)
    ledger_repo = PointsLedgerRepository(session, tenant_id=tenant_id)
    ledger_svc = PointsLedgerService(session, tenant_id=tenant_id)
    now_ts = now or datetime.now(UTC)

    open_attempts = list(
        (
            await session.scalars(
                select(VideoProjectSubmitAttemptRecord)
                .where(
                    VideoProjectSubmitAttemptRecord.project_id == project_id,
                    VideoProjectSubmitAttemptRecord.shot_version_id == shot_version_id,
                    VideoProjectSubmitAttemptRecord.status.in_(
                        ("attempting", "accepted", "unreconciled")
                    ),
                )
                .order_by(VideoProjectSubmitAttemptRecord.created_at)
                .with_for_update()
            )
        ).all()
    )
    attempt_terminals: list[tuple[VideoProjectSubmitAttemptRecord, Any]] = []
    unsettled_accepted: list[VideoProjectSubmitAttemptRecord] = []
    for att in open_attempts:
        existing_terminal = await ledger_repo.get_terminal_entry(att.id)
        attempt_terminals.append((att, existing_terminal))
        if att.status in ("accepted", "unreconciled") and existing_terminal is None:
            unsettled_accepted.append(att)

    if unsettled_accepted:
        for att in unsettled_accepted:
            if att.status == "accepted":
                await submit_repo.update_attempt(
                    att.id,
                    status="unreconciled",
                    error_code=error_code[:64],
                    error_detail=error_detail[:500],
                    updated_at=now_ts,
                )
        active_cr, settled_cr, released_cr = await ledger_repo.get_shot_version_credit_totals(
            project_id, shot_version_id
        )
        return ShotVersionAttemptClosure(
            requires_reconcile=True,
            active_credits=active_cr,
            settled_credits=settled_cr,
            released_credits=released_cr,
        )

    handled_reservation_ids: set[UUID] = set()
    for att, existing_terminal in attempt_terminals:
        handled_reservation_ids.add(att.id)
        if existing_terminal is not None and existing_terminal.entry_type == "settle":
            await submit_repo.update_attempt(
                att.id,
                status="reconciled_charged",
                error_code=error_code[:64],
                error_detail=error_detail[:500],
                updated_at=now_ts,
            )
        else:
            await submit_repo.update_attempt(
                att.id,
                status="rejected_not_charged",
                error_code=error_code[:64],
                error_detail=error_detail[:500],
                updated_at=now_ts,
            )
            if existing_terminal is None:
                await ledger_svc.release(
                    reservation_id=att.id,
                    outcome=f"{release_source}_released",
                    reason_code=error_code[:64],
                    metadata={"source": release_source, "shot_version_id": str(shot_version_id)},
                )

    attempt_ids_subq = select(VideoProjectSubmitAttemptRecord.id).where(
        VideoProjectSubmitAttemptRecord.project_id == project_id,
        VideoProjectSubmitAttemptRecord.shot_version_id == shot_version_id,
    )
    terminal_alias = PointsLedgerEntryRecord.__table__.alias("ple_dl_term")
    dangling_reserves = list(
        (
            await session.scalars(
                select(PointsLedgerEntryRecord.reservation_id).where(
                    PointsLedgerEntryRecord.tenant_id == tenant_id,
                    PointsLedgerEntryRecord.project_id == project_id,
                    PointsLedgerEntryRecord.entry_type == "reserve",
                    PointsLedgerEntryRecord.attempt_id.in_(attempt_ids_subq),
                    ~select(terminal_alias.c.id)
                    .where(
                        terminal_alias.c.tenant_id == PointsLedgerEntryRecord.tenant_id,
                        terminal_alias.c.reservation_id == PointsLedgerEntryRecord.reservation_id,
                        terminal_alias.c.entry_type.in_(("settle", "release")),
                    )
                    .exists(),
                )
            )
        ).all()
    )
    for res_id in dangling_reserves:
        if res_id not in handled_reservation_ids:
            await ledger_svc.release(
                reservation_id=res_id,
                outcome=f"{release_source}_released",
                reason_code=error_code[:64],
                metadata={
                    "source": f"{release_source}_sweep",
                    "shot_version_id": str(shot_version_id),
                },
            )

    active_cr, settled_cr, released_cr = await ledger_repo.get_shot_version_credit_totals(
        project_id, shot_version_id
    )
    return ShotVersionAttemptClosure(
        requires_reconcile=False,
        active_credits=active_cr,
        settled_credits=settled_cr,
        released_credits=released_cr,
    )


async def dead_letter_shot_version(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID,
    shot_version_id: UUID,
    shot_id: UUID | None = None,
    error_code: str,
    error_detail: str,
    user_message: str = "镜头生成未能完成，已释放本次预扣点数，请稍后重试。",
) -> None:
    """Close open attempts, release all pending ledger holds, and mark shot failed (F-ACC-003).

    Runs within the caller's active transaction and tenant scope. Respects the
    ``trg_vpsv_terminal_no_open_attempt`` trigger by closing all open
    ``video_project_submit_attempts`` BEFORE transitioning ``video_project_shot_versions``
    to ``failed``.
    """
    from app.adapters.db.video_shot_repository import VideoShotRepository
    from app.domain.video.shots import ShotStatus
    from app.domain.video.stream_events import (
        EVENT_SHOT_FAILED,
        EVENT_SHOT_RECONCILE_REQUIRED,
        build_shot_failed_payload,
        build_shot_reconcile_required_payload,
    )

    # Fixed lock order: video_projects -> close_open_shot_version_attempts ->
    # video_project_shots -> video_project_shot_versions.
    # Lock video_projects up front because append_stream_event and advance_queued_shots
    # lock video_projects FOR UPDATE later in this same transaction after ledger writes.
    project = await VideoProjectRepository(session, tenant_id=tenant_id).get_for_update(project_id)
    if project is None:
        return

    shots_repo = VideoShotRepository(session, tenant_id=tenant_id)
    now_dl = datetime.now(UTC)

    ver = await shots_repo.get_shot_version(shot_version_id)
    if ver is None or ver.project_id != project_id:
        return
    if ver.status in (ShotStatus.SUCCEEDED, ShotStatus.FAILED, ShotStatus.CANCELLED):
        return

    resolved_shot_id = shot_id if shot_id is not None else ver.shot_id

    safe_error_detail = redact_text(error_detail)
    safe_user_message = user_message
    try:
        build_shot_failed_payload(
            shot_id=ver.shot_id,
            version=ver.version_number,
            error_code=error_code,
            user_message=safe_user_message,
            credits_released=None,
            retryable=True,
        )
    except ValueError:
        safe_user_message = seller_user_message(
            error_code, default=GENERIC_SHOT_USER_MESSAGE
        )

    closure = await close_open_shot_version_attempts(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        shot_version_id=shot_version_id,
        error_code=error_code,
        error_detail=safe_error_detail,
        release_source="dead_letter",
        now=now_dl,
    )
    shot = await shots_repo.get_shot(
        project_id, resolved_shot_id, for_update=True, include_archived=True
    )
    if closure.requires_reconcile:
        await shots_repo.update_shot_version(
            shot_version_id,
            values={
                "status": ShotStatus.RECONCILING.value,
                "error_code": error_code[:64],
                "error_detail": safe_error_detail[:2000],
                "execution_lease_token": None,
                "execution_lease_expires_at": None,
            },
            updated_at=now_dl,
        )
        if shot is not None and shot.current_version_id == shot_version_id:
            await shots_repo.update_shot(
                project_id,
                shot.id,
                values={"status": ShotStatus.RECONCILING.value},
                updated_at=now_dl,
            )
        await shots_repo.append_stream_event(
            project_id,
            EVENT_SHOT_RECONCILE_REQUIRED,
            build_shot_reconcile_required_payload(
                shot_id=ver.shot_id,
                version=ver.version_number,
                credits_frozen=closure.active_credits if closure.active_credits > 0 else None,
                reason_code=error_code,
            ),
            occurred_at=now_dl,
        )
        return

    await shots_repo.update_shot_version(
        shot_version_id,
        values={
            "status": ShotStatus.FAILED.value,
            "error_code": error_code[:64],
            "error_detail": safe_error_detail[:2000],
            "credits_settled": closure.settled_credits,
            "credits_released": closure.released_credits,
            "finished_at": now_dl,
            "execution_lease_token": None,
            "execution_lease_expires_at": None,
        },
        updated_at=now_dl,
    )
    if shot is not None and shot.current_version_id == shot_version_id:
        await shots_repo.update_shot(
            project_id,
            shot.id,
            values={"status": ShotStatus.FAILED.value},
            updated_at=now_dl,
        )
    await shots_repo.append_stream_event(
        project_id,
        EVENT_SHOT_FAILED,
        build_shot_failed_payload(
            shot_id=ver.shot_id,
            version=ver.version_number,
            error_code=error_code,
            user_message=safe_user_message,
            credits_released=closure.released_credits if closure.released_credits > 0 else None,
            retryable=True,
        ),
        occurred_at=now_dl,
    )
    from app.application.video_shots import VideoShotService

    await VideoShotService(session, tenant_id=tenant_id).advance_queued_shots(project_id)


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
                        code = dead_letter.dead_letter_code or "OUTBOX_MAX_DELIVERY_ATTEMPTS"
                        await dead_letter_shot_version(
                            session,
                            tenant_id=dead_letter.tenant_id,
                            project_id=dead_letter.project_id,
                            shot_version_id=dead_letter.shot_version_id,
                            shot_id=dead_letter.shot_id,
                            error_code=code,
                            error_detail="Outbox dispatch dead-lettered.",
                            user_message="镜头调度重试耗尽，已释放本次预扣点数，可稍后重试。",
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
                event = await outbox.claim_due_fair(
                    lease_seconds=lease_seconds, outbox_id=outbox_id
                )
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
                queue_name=event.queue_name,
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


async def publish_pending_viral_replication_outbox(
    session: AsyncSession,
    dispatcher: TaskDispatcher,
    *,
    limit: int = 10,
    lease_seconds: int = 30,
    job_id: UUID | None = None,
    max_delivery_attempts: int | None = None,
    max_delivery_age_seconds: int | None = None,
    retry_base_seconds: int | None = None,
    retry_max_seconds: int | None = None,
    system_mode: bool | None = None,
) -> PublishResult:
    """Claim and dispatch durable viral replication outbox events (B7 / Q2=A)."""
    from app.adapters.db.viral_replication_repository import (
        ViralReplicationOutboxRepository,
        ViralReplicationRepository,
    )
    from app.application.points_ledger import PointsLedgerService

    use_system_mode = (
        system_mode
        if system_mode is not None
        else (session.info.get("tenant_id") is None and get_active_tenant_id() is None)
    )
    max_attempts = max_delivery_attempts or settings.outbox_max_delivery_attempts
    max_age = (
        settings.outbox_max_delivery_age_seconds
        if max_delivery_age_seconds is None
        else max_delivery_age_seconds
    )
    base_s = settings.outbox_retry_base_seconds if retry_base_seconds is None else retry_base_seconds
    max_s = settings.outbox_retry_max_seconds if retry_max_seconds is None else retry_max_seconds

    result = PublishResult()
    for _ in range(limit):
        async with _transaction(session):
            outbox = ViralReplicationOutboxRepository(session, system_mode=use_system_mode)
            dead = await outbox.dead_letter_due(
                max_delivery_attempts=max_attempts,
                max_delivery_age_seconds=max_age,
                job_id=job_id,
            )
            if dead is not None:
                with tenant_scope(dead.tenant_id):
                    job = await ViralReplicationRepository(
                        session, tenant_id=dead.tenant_id
                    ).get_job(dead.job_id, for_update=True)
                    if job is not None and job.status in {"decomposing", "adapting"}:
                        res_id = (
                            job.decompose_reservation_id
                            if job.status == "decomposing"
                            else job.adapt_reservation_id
                        )
                        if res_id is not None:
                            await PointsLedgerService(
                                session, tenant_id=dead.tenant_id
                            ).release(
                                reservation_id=res_id,
                                outcome="released",
                                reason_code=dead.dead_letter_code or "OUTBOX_MAX_DELIVERY_ATTEMPTS",
                            )
                        job.status = "failed"
                        job.error_code = dead.dead_letter_code or "OUTBOX_MAX_DELIVERY_ATTEMPTS"
                        job.error_detail = "Viral replication dispatch exceeded retry budget."
                event = None
            else:
                event = await outbox.claim_due(lease_seconds=lease_seconds, job_id=job_id)

        if dead is not None:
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
                    await ViralReplicationOutboxRepository(
                        session, tenant_id=event.tenant_id
                    ).release(
                        event_id=event.id,
                        lease_token=event.lease_token,
                        error_code="BROKER_UNAVAILABLE",
                        error_detail="Broker did not accept viral replication task.",
                        backoff_seconds=_backoff_seconds(
                            attempt=event.delivery_attempt_count,
                            base_seconds=base_s,
                            max_seconds=max_s,
                        ),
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
                marked = await ViralReplicationOutboxRepository(
                    session, tenant_id=event.tenant_id
                ).mark_published(event_id=event.id, lease_token=event.lease_token)
        if marked:
            result = PublishResult(
                claimed=result.claimed,
                published=result.published + 1,
                failed=result.failed,
                dead_lettered=result.dead_lettered,
            )
    return result


async def reconcile_viral_replication_outbox(
    session_factory: async_sessionmaker[AsyncSession],
    dispatcher: TaskDispatcher,
    *,
    batch_size: int = 20,
    lease_seconds: int = 30,
) -> PublishResult:
    """Recover pending/expired viral replication outbox rows from the reconciler loop."""
    result = PublishResult()
    for _ in range(batch_size):
        async with session_factory() as session:
            current = await publish_pending_viral_replication_outbox(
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
