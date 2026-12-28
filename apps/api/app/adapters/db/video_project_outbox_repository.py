from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import (
    SYSTEM_QUERY_EXECUTION_OPTION,
    resolve_session_tenant,
)
from app.adapters.db.video_project_models import (
    VideoProjectOutboxEventRecord,
    VideoProjectRecord,
    WorkerDeadLetterRecord,
)
from app.adapters.db.video_shot_models import VideoProjectShotVersionRecord
from app.domain.common.canonical import canonical_digest
from app.domain.video.projects import VideoProjectStatus

_ACTIVE_SHOT_VERSION_STATUSES = ("pending", "generating", "reconciling")


class VideoProjectOutboxRepository:
    """Commit-free repository for video_project_outbox_events."""

    EVENT_TYPE = "video_project.step.dispatch.v1"
    SHOT_EVENT_TYPE = "video_project.shot.dispatch.v1"

    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID | None = None,
        system_mode: bool = False,
    ) -> None:
        self.session = session
        self._system_mode = system_mode
        self._tenant_id: UUID | None = (
            None if system_mode else resolve_session_tenant(session, tenant_id)
        )

    def _exec_opts(self) -> dict[str, Any]:
        return {SYSTEM_QUERY_EXECUTION_OPTION: True} if self._system_mode else {}

    def _require_tenant_id(self) -> UUID:
        if self._tenant_id is None:
            return resolve_session_tenant(self.session)
        return self._tenant_id

    async def _database_now(self) -> Any:
        now = await self.session.scalar(select(func.statement_timestamp()))
        if now is None:
            raise RuntimeError("PostgreSQL did not return statement_timestamp")
        return now

    async def next_dispatch_seq(self, project_id: UUID, project_revision: int) -> int:
        tenant_id = self._require_tenant_id()
        current = await self.session.scalar(
            select(func.max(VideoProjectOutboxEventRecord.dispatch_seq)).where(
                VideoProjectOutboxEventRecord.project_id == project_id,
                VideoProjectOutboxEventRecord.tenant_id == tenant_id,
                VideoProjectOutboxEventRecord.project_revision == project_revision,
            )
        )
        return 0 if current is None else int(current) + 1

    async def enqueue(
        self,
        project_id: UUID,
        *,
        step_key: str,
        project_revision: int,
        task_name: str,
        dispatch_seq: int = 0,
        delay_seconds: float = 0.0,
        queue_name: str = "video_interactive",
        extra_payload: dict[str, Any] | None = None,
    ) -> VideoProjectOutboxEventRecord:
        tenant_id = self._require_tenant_id()
        now = await self._database_now()
        payload: dict[str, Any] = {
            "project_id": str(project_id),
            "tenant_id": str(tenant_id),
            "step_key": step_key,
            "project_revision": project_revision,
            "dispatch_seq": dispatch_seq,
            "task_name": task_name,
        }
        if extra_payload:
            payload.update(extra_payload)
        record = VideoProjectOutboxEventRecord(
            id=uuid4(),
            tenant_id=tenant_id,
            event_type=self.EVENT_TYPE,
            project_id=project_id,
            step_key=step_key,
            project_revision=project_revision,
            dispatch_seq=dispatch_seq,
            task_name=task_name,
            payload=payload,
            payload_digest=canonical_digest(payload),
            delivery_state="pending",
            delivery_attempt_count=0,
            delivery_cycle_started_at=now,
            manual_retry_count=0,
            available_at=now + timedelta(seconds=max(0.0, delay_seconds)),
            queue_name=queue_name,
        )
        self.session.add(record)
        await self.session.flush()
        return record

    async def enqueue_shot(
        self,
        project_id: UUID,
        *,
        shot_id: UUID,
        shot_version_id: UUID,
        step_key: str,
        project_revision: int,
        task_name: str,
        dispatch_seq: int | None = None,
        delay_seconds: float = 0.0,
        queue_name: str = "video_interactive",
        extra_payload: dict[str, Any] | None = None,
    ) -> VideoProjectOutboxEventRecord:
        tenant_id = self._require_tenant_id()
        now = await self._database_now()
        seq = (
            dispatch_seq
            if dispatch_seq is not None
            else await self.next_dispatch_seq(project_id, project_revision)
        )
        payload: dict[str, Any] = {
            "project_id": str(project_id),
            "tenant_id": str(tenant_id),
            "shot_id": str(shot_id),
            "shot_version_id": str(shot_version_id),
            "step_key": step_key,
            "project_revision": project_revision,
            "dispatch_seq": seq,
            "task_name": task_name,
        }
        if extra_payload:
            payload.update(extra_payload)
        record = VideoProjectOutboxEventRecord(
            id=uuid4(),
            tenant_id=tenant_id,
            event_type=self.SHOT_EVENT_TYPE,
            project_id=project_id,
            shot_id=shot_id,
            shot_version_id=shot_version_id,
            step_key=step_key,
            project_revision=project_revision,
            dispatch_seq=seq,
            task_name=task_name,
            payload=payload,
            payload_digest=canonical_digest(payload),
            delivery_state="pending",
            delivery_attempt_count=0,
            delivery_cycle_started_at=now,
            manual_retry_count=0,
            available_at=now + timedelta(seconds=max(0.0, delay_seconds)),
            queue_name=queue_name,
        )
        self.session.add(record)
        await self.session.flush()
        return record

    async def get(
        self, outbox_id: UUID, *, for_update: bool = False
    ) -> VideoProjectOutboxEventRecord | None:
        tenant_id = self._require_tenant_id()
        statement = select(VideoProjectOutboxEventRecord).where(
            VideoProjectOutboxEventRecord.id == outbox_id,
            VideoProjectOutboxEventRecord.tenant_id == tenant_id,
        )
        if for_update:
            statement = statement.with_for_update()
        return await self.session.scalar(statement)

    async def latest_for_project(
        self, project_id: UUID
    ) -> VideoProjectOutboxEventRecord | None:
        tenant_id = self._require_tenant_id()
        return await self.session.scalar(
            select(VideoProjectOutboxEventRecord)
            .where(
                VideoProjectOutboxEventRecord.project_id == project_id,
                VideoProjectOutboxEventRecord.tenant_id == tenant_id,
            )
            .order_by(
                VideoProjectOutboxEventRecord.created_at.desc(),
                VideoProjectOutboxEventRecord.project_revision.desc(),
                VideoProjectOutboxEventRecord.dispatch_seq.desc(),
            )
            .limit(1)
        )

    async def dead_letter_due(
        self,
        *,
        max_delivery_attempts: int,
        max_delivery_age_seconds: int,
        outbox_id: UUID | None = None,
    ) -> VideoProjectOutboxEventRecord | None:
        now = await self._database_now()
        expired_cycle = (
            VideoProjectOutboxEventRecord.delivery_cycle_started_at
            <= now - timedelta(seconds=max_delivery_age_seconds)
        )
        # B8 Q4 condition ③: entries deferred solely by fair scheduling (never failed delivery)
        # MUST NOT be dead-lettered by OUTBOX_MAX_DELIVERY_AGE.
        not_fairness_only_deferred = or_(
            VideoProjectOutboxEventRecord.fairness_defer_count == 0,
            VideoProjectOutboxEventRecord.delivery_attempt_count > 0,
        )
        eligible = or_(
            VideoProjectOutboxEventRecord.delivery_state == "pending",
            and_(
                VideoProjectOutboxEventRecord.delivery_state == "leased",
                VideoProjectOutboxEventRecord.lease_expires_at <= now,
            ),
        )
        exhausted = or_(
            VideoProjectOutboxEventRecord.delivery_attempt_count >= max_delivery_attempts,
            and_(expired_cycle, not_fairness_only_deferred),
        )
        active_target = or_(
            and_(
                VideoProjectOutboxEventRecord.event_type == self.EVENT_TYPE,
                VideoProjectRecord.status == VideoProjectStatus.RUNNING.value,
                VideoProjectRecord.revision == VideoProjectOutboxEventRecord.project_revision,
            ),
            and_(
                VideoProjectOutboxEventRecord.event_type == self.SHOT_EVENT_TYPE,
                VideoProjectShotVersionRecord.status.in_(_ACTIVE_SHOT_VERSION_STATUSES),
            ),
        )
        conditions = [
            eligible,
            exhausted,
            active_target,
        ]
        if self._tenant_id is not None:
            conditions.append(VideoProjectOutboxEventRecord.tenant_id == self._tenant_id)
        if outbox_id is not None:
            conditions.append(VideoProjectOutboxEventRecord.id == outbox_id)
        record = await self.session.scalar(
            select(VideoProjectOutboxEventRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectOutboxEventRecord.project_id,
            )
            .outerjoin(
                VideoProjectShotVersionRecord,
                VideoProjectShotVersionRecord.id == VideoProjectOutboxEventRecord.shot_version_id,
            )
            .where(*conditions)
            .order_by(
                VideoProjectOutboxEventRecord.delivery_cycle_started_at,
                VideoProjectOutboxEventRecord.id,
            )
            .with_for_update(skip_locked=True, of=VideoProjectOutboxEventRecord)
            .limit(1)
            .execution_options(**self._exec_opts())
        )
        if record is None:
            return None
        record.delivery_state = "dead"
        record.lease_token = None
        record.lease_expires_at = None
        record.available_at = now
        record.dead_letter_code = (
            "OUTBOX_MAX_DELIVERY_ATTEMPTS"
            if record.delivery_attempt_count >= max_delivery_attempts
            else "OUTBOX_MAX_DELIVERY_AGE"
        )
        record.dead_lettered_at = now
        record.last_error_code = record.dead_letter_code
        record.last_error_detail = "Video project task dispatch requires operator recovery."
        await self.session.flush()
        return record

    async def retire_stale_due(self, *, outbox_id: UUID | None = None) -> int:
        """Mark obsolete pending/expired-lease rows published without dispatching."""
        now = await self._database_now()
        eligible = or_(
            and_(
                VideoProjectOutboxEventRecord.delivery_state == "pending",
                VideoProjectOutboxEventRecord.available_at <= now,
            ),
            and_(
                VideoProjectOutboxEventRecord.delivery_state == "leased",
                VideoProjectOutboxEventRecord.lease_expires_at <= now,
            ),
        )
        stale_target = or_(
            and_(
                VideoProjectOutboxEventRecord.event_type == self.EVENT_TYPE,
                or_(
                    VideoProjectRecord.status != VideoProjectStatus.RUNNING.value,
                    VideoProjectRecord.revision != VideoProjectOutboxEventRecord.project_revision,
                ),
            ),
            and_(
                VideoProjectOutboxEventRecord.event_type == self.SHOT_EVENT_TYPE,
                or_(
                    VideoProjectShotVersionRecord.id.is_(None),
                    VideoProjectShotVersionRecord.status.not_in(_ACTIVE_SHOT_VERSION_STATUSES),
                ),
            ),
        )
        conditions = [
            eligible,
            stale_target,
        ]
        if self._tenant_id is not None:
            conditions.append(VideoProjectOutboxEventRecord.tenant_id == self._tenant_id)
        if outbox_id is not None:
            conditions.append(VideoProjectOutboxEventRecord.id == outbox_id)
        stale_ids = list(
            await self.session.scalars(
                select(VideoProjectOutboxEventRecord.id)
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectOutboxEventRecord.project_id,
                )
                .outerjoin(
                    VideoProjectShotVersionRecord,
                    VideoProjectShotVersionRecord.id
                    == VideoProjectOutboxEventRecord.shot_version_id,
                )
                .where(*conditions)
                .with_for_update(skip_locked=True, of=VideoProjectOutboxEventRecord)
                .execution_options(**self._exec_opts())
            )
        )
        if not stale_ids:
            return 0
        await self.session.execute(
            update(VideoProjectOutboxEventRecord)
            .where(VideoProjectOutboxEventRecord.id.in_(stale_ids))
            .values(
                delivery_state="published",
                published_at=now,
                lease_token=None,
                lease_expires_at=None,
                last_error_code="OUTBOX_SUPERSEDED",
                last_error_detail="Project revision or status advanced before dispatch.",
            )
            .execution_options(**self._exec_opts())
        )
        await self.session.flush()
        return len(stale_ids)

    async def claim_due(
        self,
        *,
        lease_seconds: int,
        outbox_id: UUID | None = None,
    ) -> VideoProjectOutboxEventRecord | None:
        await self.retire_stale_due(outbox_id=outbox_id)
        now = await self._database_now()
        active_target = or_(
            and_(
                VideoProjectOutboxEventRecord.event_type == self.EVENT_TYPE,
                VideoProjectRecord.status == VideoProjectStatus.RUNNING.value,
                VideoProjectRecord.revision == VideoProjectOutboxEventRecord.project_revision,
            ),
            and_(
                VideoProjectOutboxEventRecord.event_type == self.SHOT_EVENT_TYPE,
                VideoProjectShotVersionRecord.status.in_(_ACTIVE_SHOT_VERSION_STATUSES),
            ),
        )
        conditions = [
            or_(
                and_(
                    VideoProjectOutboxEventRecord.delivery_state == "pending",
                    VideoProjectOutboxEventRecord.available_at <= now,
                ),
                and_(
                    VideoProjectOutboxEventRecord.delivery_state == "leased",
                    VideoProjectOutboxEventRecord.lease_expires_at <= now,
                ),
            ),
            active_target,
        ]
        if self._tenant_id is not None:
            conditions.append(VideoProjectOutboxEventRecord.tenant_id == self._tenant_id)
        if outbox_id is not None:
            conditions.append(VideoProjectOutboxEventRecord.id == outbox_id)
        record = await self.session.scalar(
            select(VideoProjectOutboxEventRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectOutboxEventRecord.project_id,
            )
            .outerjoin(
                VideoProjectShotVersionRecord,
                VideoProjectShotVersionRecord.id == VideoProjectOutboxEventRecord.shot_version_id,
            )
            .where(*conditions)
            .order_by(
                VideoProjectOutboxEventRecord.available_at,
                VideoProjectOutboxEventRecord.id,
            )
            .with_for_update(skip_locked=True, of=VideoProjectOutboxEventRecord)
            .limit(1)
            .execution_options(**self._exec_opts())
        )
        if record is None:
            return None
        record.delivery_state = "leased"
        record.delivery_attempt_count += 1
        record.lease_token = uuid4()
        record.lease_expires_at = now + timedelta(seconds=lease_seconds)
        record.dead_letter_code = None
        record.dead_lettered_at = None
        record.last_error_code = None
        record.last_error_detail = None
        await self.session.flush()
        return record

    async def claim_due_fair(
        self,
        *,
        lease_seconds: int,
        outbox_id: UUID | None = None,
        max_batch_in_flight_per_tenant: int | None = None,
        fairness_backoff_seconds: float = 1.0,
    ) -> VideoProjectOutboxEventRecord | None:
        """Fairly claim one due video-project outbox event (B8 Q4 / ADR 0028).

        - Strictly video-project outbox only; Job outbox semantics remain untouched.
        - Interactive queue (`video_interactive` / legacy) always takes priority over `video_batch`.
        - Per-tenant `video_batch` in-flight cap prevents a large batch from starving other tenants;
          deferred rows bump `fairness_defer_count` / `deferred_by_fairness_at` and are exempt
          from `OUTBOX_MAX_DELIVERY_AGE` while awaiting their turn.
        - Eligible batch tenants are picked by (in_flight ASC, oldest_available_at ASC, tenant_id)
          so both small tenants and large batches make steady forward progress.
        """
        if outbox_id is not None:
            return await self.claim_due(lease_seconds=lease_seconds, outbox_id=outbox_id)

        from app.application.fair_scheduler import (
            QUEUE_VIDEO_BATCH,
            default_max_batch_in_flight_per_tenant,
        )
        from app.observability.metrics import METRICS_REGISTRY

        await self.retire_stale_due()
        now = await self._database_now()
        cap = (
            max_batch_in_flight_per_tenant
            if max_batch_in_flight_per_tenant is not None
            else default_max_batch_in_flight_per_tenant()
        )
        active_target = or_(
            and_(
                VideoProjectOutboxEventRecord.event_type == self.EVENT_TYPE,
                VideoProjectRecord.status == VideoProjectStatus.RUNNING.value,
                VideoProjectRecord.revision == VideoProjectOutboxEventRecord.project_revision,
            ),
            and_(
                VideoProjectOutboxEventRecord.event_type == self.SHOT_EVENT_TYPE,
                VideoProjectShotVersionRecord.status.in_(_ACTIVE_SHOT_VERSION_STATUSES),
            ),
        )
        due_filter = or_(
            and_(
                VideoProjectOutboxEventRecord.delivery_state == "pending",
                VideoProjectOutboxEventRecord.available_at <= now,
            ),
            and_(
                VideoProjectOutboxEventRecord.delivery_state == "leased",
                VideoProjectOutboxEventRecord.lease_expires_at <= now,
            ),
        )

        # Priority 1: interactive / legacy events always go first.
        inter_conditions = [
            due_filter,
            active_target,
            VideoProjectOutboxEventRecord.queue_name != QUEUE_VIDEO_BATCH,
        ]
        if self._tenant_id is not None:
            inter_conditions.append(VideoProjectOutboxEventRecord.tenant_id == self._tenant_id)
        record = await self.session.scalar(
            select(VideoProjectOutboxEventRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectOutboxEventRecord.project_id,
            )
            .outerjoin(
                VideoProjectShotVersionRecord,
                VideoProjectShotVersionRecord.id == VideoProjectOutboxEventRecord.shot_version_id,
            )
            .where(*inter_conditions)
            .order_by(
                VideoProjectOutboxEventRecord.available_at,
                VideoProjectOutboxEventRecord.id,
            )
            .with_for_update(skip_locked=True, of=VideoProjectOutboxEventRecord)
            .limit(1)
            .execution_options(**self._exec_opts())
        )
        if record is not None:
            record.delivery_state = "leased"
            record.delivery_attempt_count += 1
            record.lease_token = uuid4()
            record.lease_expires_at = now + timedelta(seconds=lease_seconds)
            record.dead_letter_code = None
            record.dead_lettered_at = None
            record.last_error_code = None
            record.last_error_detail = None
            await self.session.flush()
            return record

        # Priority 2: fair selection across due video_batch tenants.
        batch_conditions = [
            due_filter,
            active_target,
            VideoProjectOutboxEventRecord.queue_name == QUEUE_VIDEO_BATCH,
        ]
        if self._tenant_id is not None:
            batch_conditions.append(VideoProjectOutboxEventRecord.tenant_id == self._tenant_id)
        due_tenant_rows = (
            await self.session.execute(
                select(
                    VideoProjectOutboxEventRecord.tenant_id,
                    func.min(VideoProjectOutboxEventRecord.available_at),
                )
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectOutboxEventRecord.project_id,
                )
                .outerjoin(
                    VideoProjectShotVersionRecord,
                    VideoProjectShotVersionRecord.id
                    == VideoProjectOutboxEventRecord.shot_version_id,
                )
                .where(*batch_conditions)
                .group_by(VideoProjectOutboxEventRecord.tenant_id)
                .execution_options(**self._exec_opts())
            )
        ).all()
        if not due_tenant_rows:
            return None

        candidate_tids = [row[0] for row in due_tenant_rows]
        from app.settings import settings

        # Item #14: real in-flight count across:
        # 1) outbox rows currently leased for video_batch,
        # 2) batch shot versions currently in 'generating', and
        # 3) recently published video_batch outbox dispatches whose shot version is still
        #    'pending' (waiting in Celery broker before worker picks it up / finishes).
        in_flight_units: dict[UUID, set[str]] = {tid: set() for tid in candidate_tids}

        leased_rows = (
            await self.session.execute(
                select(
                    VideoProjectOutboxEventRecord.tenant_id,
                    VideoProjectOutboxEventRecord.shot_version_id,
                    VideoProjectOutboxEventRecord.id,
                )
                .where(
                    VideoProjectOutboxEventRecord.tenant_id.in_(candidate_tids),
                    VideoProjectOutboxEventRecord.queue_name == QUEUE_VIDEO_BATCH,
                    VideoProjectOutboxEventRecord.delivery_state == "leased",
                    VideoProjectOutboxEventRecord.lease_expires_at > now,
                )
                .execution_options(**self._exec_opts())
            )
        ).all()
        for tid, sv_id, ob_id in leased_rows:
            in_flight_units[tid].add(f"sv:{sv_id}" if sv_id is not None else f"ob:{ob_id}")

        generating_rows = (
            await self.session.execute(
                select(
                    VideoProjectRecord.tenant_id,
                    VideoProjectShotVersionRecord.id,
                )
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
                )
                .where(
                    VideoProjectRecord.tenant_id.in_(candidate_tids),
                    VideoProjectRecord.batch_id.is_not(None),
                    VideoProjectRecord.cancelled_at.is_(None),
                    VideoProjectRecord.archived_at.is_(None),
                    VideoProjectShotVersionRecord.status == "generating",
                )
                .execution_options(**self._exec_opts())
            )
        ).all()
        for tid, sv_id in generating_rows:
            in_flight_units[tid].add(f"sv:{sv_id}")

        pub_window = now - timedelta(
            seconds=max(lease_seconds, int(settings.video_project_execution_lease_seconds))
        )
        published_pending_rows = (
            await self.session.execute(
                select(
                    VideoProjectOutboxEventRecord.tenant_id,
                    VideoProjectOutboxEventRecord.shot_version_id,
                )
                .join(
                    VideoProjectShotVersionRecord,
                    VideoProjectShotVersionRecord.id
                    == VideoProjectOutboxEventRecord.shot_version_id,
                )
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectShotVersionRecord.project_id,
                )
                .where(
                    VideoProjectOutboxEventRecord.tenant_id.in_(candidate_tids),
                    VideoProjectOutboxEventRecord.queue_name == QUEUE_VIDEO_BATCH,
                    VideoProjectOutboxEventRecord.delivery_state == "published",
                    VideoProjectOutboxEventRecord.published_at >= pub_window,
                    VideoProjectRecord.batch_id.is_not(None),
                    VideoProjectRecord.cancelled_at.is_(None),
                    VideoProjectRecord.archived_at.is_(None),
                    VideoProjectShotVersionRecord.status == "pending",
                    or_(
                        VideoProjectOutboxEventRecord.last_error_code.is_(None),
                        VideoProjectOutboxEventRecord.last_error_code != "OUTBOX_SUPERSEDED",
                    ),
                )
                .execution_options(**self._exec_opts())
            )
        ).all()
        for tid, sv_id in published_pending_rows:
            if sv_id is not None:
                in_flight_units[tid].add(f"sv:{sv_id}")

        in_flight_by_tid: dict[UUID, int] = {
            tid: len(units) for tid, units in in_flight_units.items()
        }

        eligible_tenants: list[tuple[int, Any, UUID]] = []
        throttled_tids: list[UUID] = []
        for tid, oldest_at in due_tenant_rows:
            used = in_flight_by_tid.get(tid, 0)
            if used < cap:
                eligible_tenants.append((used, oldest_at, tid))
            else:
                throttled_tids.append(tid)

        if throttled_tids:
            res = await self.session.execute(
                update(VideoProjectOutboxEventRecord)
                .where(
                    VideoProjectOutboxEventRecord.tenant_id.in_(throttled_tids),
                    VideoProjectOutboxEventRecord.queue_name == QUEUE_VIDEO_BATCH,
                    VideoProjectOutboxEventRecord.delivery_state == "pending",
                    VideoProjectOutboxEventRecord.available_at <= now,
                )
                .values(
                    deferred_by_fairness_at=now,
                    fairness_defer_count=VideoProjectOutboxEventRecord.fairness_defer_count + 1,
                    available_at=now + timedelta(seconds=max(0.05, fairness_backoff_seconds)),
                )
                .returning(VideoProjectOutboxEventRecord.id)
                .execution_options(**self._exec_opts())
            )
            deferred_n = len(res.all())
            for _ in range(deferred_n):
                METRICS_REGISTRY.inc_fair_scheduler_deferred(queue_name=QUEUE_VIDEO_BATCH)

        if not eligible_tenants:
            await self.session.flush()
            return None

        eligible_tenants.sort(key=lambda item: (item[0], item[1], str(item[2])))
        for _used, _oldest, target_tid in eligible_tenants:
            picked = await self.session.scalar(
                select(VideoProjectOutboxEventRecord)
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectOutboxEventRecord.project_id,
                )
                .outerjoin(
                    VideoProjectShotVersionRecord,
                    VideoProjectShotVersionRecord.id
                    == VideoProjectOutboxEventRecord.shot_version_id,
                )
                .where(
                    *batch_conditions,
                    VideoProjectOutboxEventRecord.tenant_id == target_tid,
                )
                .order_by(
                    VideoProjectOutboxEventRecord.available_at,
                    VideoProjectOutboxEventRecord.id,
                )
                .with_for_update(skip_locked=True, of=VideoProjectOutboxEventRecord)
                .limit(1)
                .execution_options(**self._exec_opts())
            )
            if picked is not None:
                picked.delivery_state = "leased"
                picked.delivery_attempt_count += 1
                picked.lease_token = uuid4()
                picked.lease_expires_at = now + timedelta(seconds=lease_seconds)
                picked.dead_letter_code = None
                picked.dead_lettered_at = None
                picked.last_error_code = None
                picked.last_error_detail = None
                await self.session.flush()
                return picked
        await self.session.flush()
        return None

    async def mark_published(self, *, event_id: UUID, lease_token: UUID) -> bool:
        now = await self._database_now()
        conditions = [
            VideoProjectOutboxEventRecord.id == event_id,
            VideoProjectOutboxEventRecord.delivery_state == "leased",
            VideoProjectOutboxEventRecord.lease_token == lease_token,
            VideoProjectOutboxEventRecord.lease_expires_at > now,
        ]
        if self._tenant_id is not None:
            conditions.append(VideoProjectOutboxEventRecord.tenant_id == self._tenant_id)
        published_id = await self.session.scalar(
            update(VideoProjectOutboxEventRecord)
            .where(*conditions)
            .values(
                delivery_state="published",
                published_at=now,
                lease_token=None,
                lease_expires_at=None,
            )
            .returning(VideoProjectOutboxEventRecord.id)
            .execution_options(**self._exec_opts())
        )
        return published_id is not None

    async def release(
        self,
        *,
        event_id: UUID,
        lease_token: UUID,
        error_code: str,
        error_detail: str,
        backoff_seconds: int,
    ) -> bool:
        now = await self._database_now()
        conditions = [
            VideoProjectOutboxEventRecord.id == event_id,
            VideoProjectOutboxEventRecord.delivery_state == "leased",
            VideoProjectOutboxEventRecord.lease_token == lease_token,
        ]
        if self._tenant_id is not None:
            conditions.append(VideoProjectOutboxEventRecord.tenant_id == self._tenant_id)
        released_id = await self.session.scalar(
            update(VideoProjectOutboxEventRecord)
            .where(*conditions)
            .values(
                delivery_state="pending",
                available_at=now + timedelta(seconds=backoff_seconds),
                lease_token=None,
                lease_expires_at=None,
                last_error_code=error_code,
                last_error_detail=error_detail[:500],
            )
            .returning(VideoProjectOutboxEventRecord.id)
            .execution_options(**self._exec_opts())
        )
        return released_id is not None

    async def retry_dead(self, *, project_id: UUID) -> VideoProjectOutboxEventRecord | None:
        now = await self._database_now()
        active_target = or_(
            and_(
                VideoProjectOutboxEventRecord.event_type == self.EVENT_TYPE,
                VideoProjectRecord.status == VideoProjectStatus.RUNNING.value,
                VideoProjectRecord.revision == VideoProjectOutboxEventRecord.project_revision,
            ),
            and_(
                VideoProjectOutboxEventRecord.event_type == self.SHOT_EVENT_TYPE,
                VideoProjectShotVersionRecord.status.in_(_ACTIVE_SHOT_VERSION_STATUSES),
            ),
        )
        conditions = [
            VideoProjectOutboxEventRecord.project_id == project_id,
            VideoProjectOutboxEventRecord.delivery_state == "dead",
            active_target,
        ]
        if self._tenant_id is not None:
            conditions.append(VideoProjectOutboxEventRecord.tenant_id == self._tenant_id)
        record = await self.session.scalar(
            select(VideoProjectOutboxEventRecord)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectOutboxEventRecord.project_id,
            )
            .outerjoin(
                VideoProjectShotVersionRecord,
                VideoProjectShotVersionRecord.id == VideoProjectOutboxEventRecord.shot_version_id,
            )
            .where(*conditions)
            .order_by(VideoProjectOutboxEventRecord.created_at.desc())
            .with_for_update(of=VideoProjectOutboxEventRecord)
            .limit(1)
            .execution_options(**self._exec_opts())
        )
        if record is None:
            return None
        record.delivery_state = "pending"
        record.delivery_attempt_count = 0
        record.delivery_cycle_started_at = now
        record.manual_retry_count += 1
        record.last_manual_retry_at = now
        record.available_at = now
        record.lease_token = None
        record.lease_expires_at = None
        record.dead_letter_code = None
        record.dead_lettered_at = None
        record.last_error_code = None
        record.last_error_detail = None
        await self.session.flush()
        return record


class WorkerDeadLetterRepository:
    """Commit-free append-only repository for worker_dead_letters."""

    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self.session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def record(
        self,
        *,
        task_name: str,
        entity_type: str,
        entity_id: UUID,
        celery_task_id: str | None,
        retries: int,
        error_code: str,
        error_detail: str,
        payload: dict[str, Any] | None = None,
    ) -> WorkerDeadLetterRecord:
        entry = WorkerDeadLetterRecord(
            id=uuid4(),
            tenant_id=self._tenant_id,
            task_name=task_name,
            entity_type=entity_type,
            entity_id=entity_id,
            celery_task_id=celery_task_id,
            retries=max(0, retries),
            error_code=error_code[:64],
            error_detail=error_detail[:4000],
            payload=payload or {},
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def list_by_entity(
        self, *, entity_type: str, entity_id: UUID
    ) -> list[WorkerDeadLetterRecord]:
        rows = await self.session.scalars(
            select(WorkerDeadLetterRecord)
            .where(
                WorkerDeadLetterRecord.tenant_id == self._tenant_id,
                WorkerDeadLetterRecord.entity_type == entity_type,
                WorkerDeadLetterRecord.entity_id == entity_id,
            )
            .order_by(WorkerDeadLetterRecord.dead_lettered_at, WorkerDeadLetterRecord.id)
        )
        return list(rows)
