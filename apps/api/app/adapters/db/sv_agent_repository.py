from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, literal, select, text, union_all, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.sv_agent_models import (
    SvCommandReceiptRecord,
    SvDecisionEventRecord,
    SvRunRecord,
    SvTaskEventRecord,
    SvTaskRecord,
    SvTaskRevisionRecord,
    SvToolRunEventRecord,
)
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.domain.common.canonical import (
    CanonicalJsonVersion,
    canonical_digest,
    verify_canonical_digest,
)
from app.domain.common.operating_scope import (
    parse_store_execution_scope,
    store_execution_scope_digest,
)
from app.domain.sv_agent.entities import (
    GoalTrack,
    PerformanceWindow,
    RightsState,
    Run,
    RunState,
    TargetPlatform,
    Task,
    TaskBrief,
    task_brief_digest_payload,
)
from app.domain.sv_agent.errors import (
    EventSchemaUnsupported,
    IdempotencyConflict,
    InvalidOperatingScope,
    InvalidRunTransition,
    InvalidTaskRevision,
    JournalIntegrityError,
    RunAlreadySuperseded,
    RunNotFound,
    TaskNotFound,
    TaskRevisionConflict,
)
from app.domain.sv_agent.runtime_records import (
    ActorStamp,
    DecisionEventType,
    EventStream,
    EventType,
    ReplayEntry,
    ReplayPage,
    ReplayQuery,
    TaskEventType,
    ToolRunEventType,
    validate_event_payload,
)

_CREATE_TASK_SCOPE = "sv.task.create.v1"
_WRITE_CANONICAL_VERSION = CanonicalJsonVersion.STRICT_V2


@dataclass(frozen=True, slots=True)
class TaskWriteResult:
    task: Task
    replayed: bool
    event_sequence: int


@dataclass(frozen=True, slots=True)
class RunWriteResult:
    run: Run
    replayed: bool
    event_sequence: int


class SvAgentRepository:
    """Flush-only persistence for the SV-Agent factual runtime.

    The caller owns transaction commit and rollback. This adapter does not expose
    generic event append or approval-decision mutation surfaces.
    """

    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self.session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)

    async def create_task(
        self,
        task: Task,
        *,
        idempotency_key: str,
        initiated_by: ActorStamp,
        executed_by: ActorStamp,
    ) -> TaskWriteResult:
        if task.revision != 1:
            raise InvalidTaskRevision("new task revision must be one")
        if task.brief.operating_scope is None:
            raise InvalidOperatingScope("new tasks require a valid 6-dimension operating_scope")
        key = _validate_idempotency_key(idempotency_key)
        command_payload: dict[str, Any] = {
            "command_type": "task.create.v1",
            "task_id": task.id,
            "task_revision": task.revision,
            "brief": task_brief_digest_payload(task.brief, version=_WRITE_CANONICAL_VERSION),
        }
        await self._lock_receipt_key(_CREATE_TASK_SCOPE, key)
        replayed = await self._replay_receipt(
            scope=_CREATE_TASK_SCOPE,
            key=key,
            command_payload=command_payload,
            legacy_command_payload={
                "command_type": "task.create.v1",
                "task_id": task.id,
                "task_revision": task.revision,
                "brief": task_brief_digest_payload(
                    task.brief, version=CanonicalJsonVersion.LEGACY_STRIP_V1
                ),
            },
        )
        if replayed is not None:
            return replayed

        input_digest = canonical_digest(command_payload, version=_WRITE_CANONICAL_VERSION)
        brief_digest = canonical_digest(
            task_brief_digest_payload(task.brief, version=_WRITE_CANONICAL_VERSION),
            version=_WRITE_CANONICAL_VERSION,
        )
        receipt_id = uuid4()
        event_sequence = await self._next_event_sequence()
        event_payload = validate_event_payload(
            {
                "brief_digest": brief_digest,
                "task_revision_ref": f"{task.id}:{task.revision}",
                "to_revision": task.revision,
            }
        )
        result_payload = {
            "task_id": str(task.id),
            "task_revision": task.revision,
            "event_sequence": event_sequence,
        }

        self.session.add(
            SvTaskRecord(
                id=task.id,
                tenant_id=self._tenant_id,
                current_revision=task.revision,
                active_run_id=None,
                summary=_task_summary(task),
                created_at=task.created_at,
                updated_at=task.updated_at,
            )
        )
        await self.session.flush()
        self.session.add(_task_revision_record(task, version=_WRITE_CANONICAL_VERSION))
        await self.session.flush()
        self.session.add(
            SvCommandReceiptRecord(
                id=receipt_id,
                tenant_id=self._tenant_id,
                task_id=task.id,
                idempotency_scope=_CREATE_TASK_SCOPE,
                idempotency_key=key,
                command_type="task.create.v1",
                expected_task_revision=None,
                input_digest=input_digest,
                result_payload=result_payload,
                result_digest=canonical_digest(result_payload, version=_WRITE_CANONICAL_VERSION),
                canonical_version=_WRITE_CANONICAL_VERSION.value,
            )
        )
        await self.session.flush()
        self.session.add(
            SvTaskEventRecord(
                id=uuid4(),
                event_sequence=event_sequence,
                event_type=TaskEventType.TASK_CREATED.value,
                task_id=task.id,
                run_id=None,
                task_revision=task.revision,
                run_revision=None,
                payload=event_payload,
                payload_digest=canonical_digest(event_payload, version=_WRITE_CANONICAL_VERSION),
                canonical_version=_WRITE_CANONICAL_VERSION.value,
                initiated_by_kind=initiated_by.kind.value,
                initiated_by_ref=initiated_by.ref,
                executed_by_kind=executed_by.kind.value,
                executed_by_ref=executed_by.ref,
                causation_receipt_id=receipt_id,
            )
        )
        await self.session.flush()
        return TaskWriteResult(task=task, replayed=False, event_sequence=event_sequence)

    async def get_task(self, task_id: UUID) -> Task | None:
        head = await self.session.scalar(
            select(SvTaskRecord).where(
                SvTaskRecord.id == task_id,
                SvTaskRecord.tenant_id == self._tenant_id,
            )
        )
        if head is None:
            return None
        revision = await self.session.get(
            SvTaskRevisionRecord,
            (task_id, head.current_revision),
        )
        if revision is None:
            raise JournalIntegrityError("task_head_revision_missing")
        return _task_from_records(head, revision)

    async def revise_task(
        self,
        task: Task,
        *,
        expected_revision: int,
        idempotency_key: str,
        initiated_by: ActorStamp,
        executed_by: ActorStamp,
    ) -> TaskWriteResult:
        if expected_revision < 1 or task.revision != expected_revision + 1:
            raise InvalidTaskRevision("revised task must advance expected revision by one")
        if task.brief.operating_scope is None:
            raise InvalidOperatingScope("revised tasks require a valid 6-dimension operating_scope")
        key = _validate_idempotency_key(idempotency_key)
        scope = f"sv.task.{task.id}.revise.v1"
        command_payload: dict[str, Any] = {
            "command_type": "task.revise.v1",
            "task_id": task.id,
            "expected_task_revision": expected_revision,
            "task_revision": task.revision,
            "brief": task_brief_digest_payload(task.brief, version=_WRITE_CANONICAL_VERSION),
        }
        await self._lock_receipt_key(scope, key)
        replayed = await self._replay_receipt(
            scope=scope,
            key=key,
            command_payload=command_payload,
            legacy_command_payload={
                "command_type": "task.revise.v1",
                "task_id": task.id,
                "expected_task_revision": expected_revision,
                "task_revision": task.revision,
                "brief": task_brief_digest_payload(
                    task.brief, version=CanonicalJsonVersion.LEGACY_STRIP_V1
                ),
            },
        )
        if replayed is not None:
            return replayed

        previous_created_at = await self.session.scalar(
            update(SvTaskRecord)
            .where(
                SvTaskRecord.id == task.id,
                SvTaskRecord.tenant_id == self._tenant_id,
                SvTaskRecord.current_revision == expected_revision,
            )
            .values(
                current_revision=task.revision,
                summary=_task_summary(task),
                updated_at=task.updated_at,
            )
            .returning(SvTaskRecord.created_at)
        )
        if previous_created_at is None:
            exists = await self.session.scalar(
                select(SvTaskRecord.id).where(
                    SvTaskRecord.id == task.id,
                    SvTaskRecord.tenant_id == self._tenant_id,
                )
            )
            if exists is None:
                raise TaskNotFound(str(task.id))
            raise TaskRevisionConflict(f"expected task revision {expected_revision} is stale")
        if previous_created_at != task.created_at:
            raise JournalIntegrityError("task_created_at_mismatch")

        input_digest = canonical_digest(command_payload, version=_WRITE_CANONICAL_VERSION)
        brief_digest = canonical_digest(
            task_brief_digest_payload(task.brief, version=_WRITE_CANONICAL_VERSION),
            version=_WRITE_CANONICAL_VERSION,
        )
        receipt_id = uuid4()
        event_sequence = await self._next_event_sequence()
        event_payload = validate_event_payload(
            {
                "brief_digest": brief_digest,
                "from_revision": expected_revision,
                "task_revision_ref": f"{task.id}:{task.revision}",
                "to_revision": task.revision,
            }
        )
        result_payload = {
            "task_id": str(task.id),
            "task_revision": task.revision,
            "event_sequence": event_sequence,
        }
        self.session.add(_task_revision_record(task, version=_WRITE_CANONICAL_VERSION))
        await self.session.flush()
        self.session.add(
            SvCommandReceiptRecord(
                id=receipt_id,
                tenant_id=self._tenant_id,
                task_id=task.id,
                idempotency_scope=scope,
                idempotency_key=key,
                command_type="task.revise.v1",
                expected_task_revision=expected_revision,
                input_digest=input_digest,
                result_payload=result_payload,
                result_digest=canonical_digest(result_payload, version=_WRITE_CANONICAL_VERSION),
                canonical_version=_WRITE_CANONICAL_VERSION.value,
            )
        )
        await self.session.flush()
        self.session.add(
            SvTaskEventRecord(
                id=uuid4(),
                event_sequence=event_sequence,
                event_type=TaskEventType.TASK_REVISED.value,
                task_id=task.id,
                run_id=None,
                task_revision=task.revision,
                run_revision=None,
                payload=event_payload,
                payload_digest=canonical_digest(event_payload, version=_WRITE_CANONICAL_VERSION),
                canonical_version=_WRITE_CANONICAL_VERSION.value,
                initiated_by_kind=initiated_by.kind.value,
                initiated_by_ref=initiated_by.ref,
                executed_by_kind=executed_by.kind.value,
                executed_by_ref=executed_by.ref,
                causation_receipt_id=receipt_id,
            )
        )
        await self.session.flush()
        return TaskWriteResult(task=task, replayed=False, event_sequence=event_sequence)

    async def create_retry_run(
        self,
        *,
        task_id: UUID,
        failed_run_id: UUID,
        idempotency_key: str,
        initiated_by: ActorStamp,
        executed_by: ActorStamp,
    ) -> RunWriteResult:
        """Create at most one replacement draft Run for a terminal failed Run.

        Never mutates the failed Run row (enforced by both app logic and PG trigger).
        Concurrency-safe via advisory transaction lock, row-level FOR UPDATE locks,
        and the partial unique index ``uq_sv_runs_supersedes_run_id``.
        """
        key = _validate_idempotency_key(idempotency_key)
        scope = f"sv.run.{failed_run_id}.retry.v1"
        command_payload: dict[str, Any] = {
            "command_type": "run.retry.v1",
            "task_id": str(task_id),
            "failed_run_id": str(failed_run_id),
        }
        await self._lock_receipt_key(scope, key)
        replayed = await self._replay_run_receipt(
            scope=scope,
            key=key,
            command_payload=command_payload,
        )
        if replayed is not None:
            return replayed

        task = await self.session.scalar(
            select(SvTaskRecord)
            .where(
                SvTaskRecord.id == task_id,
                SvTaskRecord.tenant_id == self._tenant_id,
            )
            .with_for_update()
        )
        if task is None:
            raise TaskNotFound(str(task_id))

        revision = await self.session.get(
            SvTaskRevisionRecord,
            (task_id, task.current_revision),
        )
        if revision is None:
            raise JournalIntegrityError("task_head_revision_missing")
        if revision.scope_migration_status == "needs_manual_scope":
            raise InvalidOperatingScope(
                "task requires a valid 6-dimension operating_scope before starting a new run"
            )

        failed_row = await self.session.scalar(
            select(SvRunRecord)
            .where(
                SvRunRecord.id == failed_run_id,
                SvRunRecord.task_id == task_id,
            )
            .with_for_update()
        )
        if failed_row is None:
            raise RunNotFound(str(failed_run_id))
        if failed_row.state != RunState.FAILED.value:
            raise InvalidRunTransition(
                f"retry run requires a failed run, got {failed_row.state}"
            )

        existing_replacement = await self.session.scalar(
            select(SvRunRecord.id).where(SvRunRecord.supersedes_run_id == failed_run_id)
        )
        if existing_replacement is not None:
            raise RunAlreadySuperseded(
                f"failed run {failed_run_id} has already been superseded by {existing_replacement}"
            )

        from app.domain.sv_agent.entities import CreativeDimension, PrimaryMechanism

        primary_mechanism = (
            PrimaryMechanism(failed_row.primary_mechanism)
            if failed_row.primary_mechanism is not None
            else None
        )
        creative_dimension = (
            CreativeDimension(failed_row.creative_dimension)
            if failed_row.creative_dimension is not None
            else None
        )
        failed_run = Run(
            id=failed_row.id,
            task_id=failed_row.task_id,
            task_revision=failed_row.task_revision,
            revision=failed_row.revision,
            state=RunState(failed_row.state),
            primary_mechanism=primary_mechanism,
            creative_dimension=creative_dimension,
            created_at=failed_row.created_at,
            updated_at=failed_row.updated_at,
            supersedes_run_id=failed_row.supersedes_run_id,
        )

        new_run = Run.new_retry_from(failed_run, task_revision=task.current_revision)
        input_digest = canonical_digest(command_payload, version=_WRITE_CANONICAL_VERSION)
        receipt_id = uuid4()
        event_sequence = await self._next_event_sequence()
        event_payload = validate_event_payload(
            {
                "run_id": str(new_run.id),
                "supersedes_run_id": str(failed_run_id),
                "task_revision": new_run.task_revision,
            }
        )
        result_payload = {
            "task_id": str(task.id),
            "task_revision": new_run.task_revision,
            "run_id": str(new_run.id),
            "supersedes_run_id": str(failed_run_id),
            "event_sequence": event_sequence,
        }

        try:
            async with self.session.begin_nested():
                self.session.add(
                    SvRunRecord(
                        id=new_run.id,
                        task_id=new_run.task_id,
                        task_revision=new_run.task_revision,
                        revision=new_run.revision,
                        state=new_run.state.value,
                        primary_mechanism=None,
                        creative_dimension=None,
                        supersedes_run_id=failed_run_id,
                        created_at=new_run.created_at,
                        updated_at=new_run.updated_at,
                    )
                )
                await self.session.flush()
        except IntegrityError as exc:
            raise RunAlreadySuperseded(
                f"failed run {failed_run_id} has already been superseded"
            ) from exc

        await self.session.execute(
            update(SvTaskRecord)
            .where(
                SvTaskRecord.id == task.id,
                SvTaskRecord.tenant_id == self._tenant_id,
            )
            .values(
                active_run_id=new_run.id,
                updated_at=new_run.updated_at,
            )
        )
        self.session.add(
            SvCommandReceiptRecord(
                id=receipt_id,
                tenant_id=self._tenant_id,
                task_id=task.id,
                idempotency_scope=scope,
                idempotency_key=key,
                command_type="run.retry.v1",
                expected_task_revision=task.current_revision,
                input_digest=input_digest,
                result_payload=result_payload,
                result_digest=canonical_digest(result_payload, version=_WRITE_CANONICAL_VERSION),
                canonical_version=_WRITE_CANONICAL_VERSION.value,
            )
        )
        await self.session.flush()
        self.session.add(
            SvTaskEventRecord(
                id=uuid4(),
                event_sequence=event_sequence,
                event_type=TaskEventType.RUN_CREATED.value,
                task_id=task.id,
                run_id=new_run.id,
                task_revision=new_run.task_revision,
                run_revision=new_run.revision,
                payload=event_payload,
                payload_digest=canonical_digest(event_payload, version=_WRITE_CANONICAL_VERSION),
                canonical_version=_WRITE_CANONICAL_VERSION.value,
                initiated_by_kind=initiated_by.kind.value,
                initiated_by_ref=initiated_by.ref,
                executed_by_kind=executed_by.kind.value,
                executed_by_ref=executed_by.ref,
                causation_receipt_id=receipt_id,
            )
        )
        await self.session.flush()
        return RunWriteResult(run=new_run, replayed=False, event_sequence=event_sequence)

    async def read_replay(self, query: ReplayQuery) -> ReplayPage:
        owner_id = await self.session.scalar(
            select(SvTaskRecord.id).where(
                SvTaskRecord.id == query.task_id,
                SvTaskRecord.tenant_id == self._tenant_id,
            )
        )
        if owner_id is None:
            return ReplayPage(
                task_id=query.task_id,
                entries=(),
                snapshot_through_sequence=query.through_sequence or 0,
                snapshot_event_count=0,
                next_after_sequence=None,
            )
        events = _replay_union(query.task_id).subquery()
        if query.through_sequence is None:
            snapshot = (
                await self.session.execute(
                    select(
                        func.max(events.c.event_sequence),
                        func.count(events.c.event_sequence),
                    )
                )
            ).one()
            through_sequence = int(snapshot[0] or 0)
            snapshot_event_count = int(snapshot[1] or 0)
        else:
            through_sequence = query.through_sequence
            snapshot_event_count = int(
                await self.session.scalar(
                    select(func.count(events.c.event_sequence)).where(
                        events.c.event_sequence <= through_sequence
                    )
                )
                or 0
            )

        statement = (
            select(events)
            .where(events.c.event_sequence > (query.after_sequence or 0))
            .where(events.c.event_sequence <= through_sequence)
            .order_by(events.c.event_sequence)
            .limit(query.limit + 1)
        )
        rows = (await self.session.execute(statement)).mappings().all()
        has_more = len(rows) > query.limit
        visible_rows = rows[: query.limit]
        entries = tuple(_replay_entry_from_row(dict(row)) for row in visible_rows)
        next_after_sequence = entries[-1].event_sequence if has_more and entries else None
        return ReplayPage(
            task_id=query.task_id,
            entries=entries,
            snapshot_through_sequence=through_sequence,
            snapshot_event_count=snapshot_event_count,
            next_after_sequence=next_after_sequence,
        )

    async def _lock_receipt_key(self, scope: str, key: str) -> None:
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"{self._tenant_id}:{scope}:{key}"},
        )

    async def _replay_receipt(
        self,
        *,
        scope: str,
        key: str,
        command_payload: dict[str, Any],
        legacy_command_payload: dict[str, Any] | None = None,
    ) -> TaskWriteResult | None:
        receipt = await self.session.scalar(
            select(SvCommandReceiptRecord).where(
                SvCommandReceiptRecord.tenant_id == self._tenant_id,
                SvCommandReceiptRecord.idempotency_scope == scope,
                SvCommandReceiptRecord.idempotency_key == key,
            )
        )
        if receipt is None:
            return None
        receipt_version = CanonicalJsonVersion(receipt.canonical_version)
        payload_for_version = (
            legacy_command_payload
            if receipt_version is CanonicalJsonVersion.LEGACY_STRIP_V1
            and legacy_command_payload is not None
            else command_payload
        )
        if not verify_canonical_digest(
            payload_for_version, receipt.input_digest, version=receipt_version
        ):
            raise IdempotencyConflict("idempotency key was used for a different command")
        if not verify_canonical_digest(
            receipt.result_payload, receipt.result_digest, version=receipt_version
        ):
            raise JournalIntegrityError("command_receipt_digest_mismatch")
        task_revision = receipt.result_payload.get("task_revision")
        event_sequence = receipt.result_payload.get("event_sequence")
        if not isinstance(task_revision, int) or not isinstance(event_sequence, int):
            raise JournalIntegrityError("command_receipt_result_invalid")
        task = await self._get_task_revision(receipt.task_id, task_revision)
        if task is None:
            raise JournalIntegrityError("command_receipt_task_revision_missing")
        return TaskWriteResult(task=task, replayed=True, event_sequence=event_sequence)

    async def _replay_run_receipt(
        self,
        *,
        scope: str,
        key: str,
        command_payload: dict[str, Any],
    ) -> RunWriteResult | None:
        receipt = await self.session.scalar(
            select(SvCommandReceiptRecord).where(
                SvCommandReceiptRecord.tenant_id == self._tenant_id,
                SvCommandReceiptRecord.idempotency_scope == scope,
                SvCommandReceiptRecord.idempotency_key == key,
            )
        )
        if receipt is None:
            return None
        receipt_version = CanonicalJsonVersion(receipt.canonical_version)
        if not verify_canonical_digest(
            command_payload, receipt.input_digest, version=receipt_version
        ):
            raise IdempotencyConflict("idempotency key was used for a different command")
        if not verify_canonical_digest(
            receipt.result_payload, receipt.result_digest, version=receipt_version
        ):
            raise JournalIntegrityError("command_receipt_digest_mismatch")
        raw_run_id = receipt.result_payload.get("run_id")
        event_sequence = receipt.result_payload.get("event_sequence")
        if not isinstance(raw_run_id, str) or not isinstance(event_sequence, int):
            raise JournalIntegrityError("command_receipt_result_invalid")
        row = await self.session.get(SvRunRecord, UUID(raw_run_id))
        if row is None:
            raise JournalIntegrityError("command_receipt_run_missing")
        from app.domain.sv_agent.entities import CreativeDimension, PrimaryMechanism

        run = Run(
            id=row.id,
            task_id=row.task_id,
            task_revision=row.task_revision,
            revision=row.revision,
            state=RunState(row.state),
            primary_mechanism=(
                PrimaryMechanism(row.primary_mechanism)
                if row.primary_mechanism is not None
                else None
            ),
            creative_dimension=(
                CreativeDimension(row.creative_dimension)
                if row.creative_dimension is not None
                else None
            ),
            created_at=row.created_at,
            updated_at=row.updated_at,
            supersedes_run_id=row.supersedes_run_id,
        )
        return RunWriteResult(run=run, replayed=True, event_sequence=event_sequence)

    async def _get_task_revision(self, task_id: UUID, revision_number: int) -> Task | None:
        head = await self.session.scalar(
            select(SvTaskRecord).where(
                SvTaskRecord.id == task_id,
                SvTaskRecord.tenant_id == self._tenant_id,
            )
        )
        revision = await self.session.get(
            SvTaskRevisionRecord,
            (task_id, revision_number),
        )
        if head is None or revision is None:
            return None
        return _task_from_records(head, revision)

    async def _next_event_sequence(self) -> int:
        sequence = await self.session.scalar(select(func.nextval("sv_runtime_event_sequence")))
        if not isinstance(sequence, int) or sequence < 1:
            raise JournalIntegrityError("event_sequence_unavailable")
        return sequence


def _validate_idempotency_key(value: str) -> str:
    if not value or value != value.strip() or len(value) > 255:
        raise ValueError("idempotency_key_invalid")
    return value


def _task_summary(task: Task) -> dict[str, Any]:
    return {
        "goal_track": task.brief.goal_track.value,
        "platform": task.brief.platform.value,
        "subject": task.brief.subject,
    }


def _task_revision_record(
    task: Task,
    *,
    version: CanonicalJsonVersion = _WRITE_CANONICAL_VERSION,
) -> SvTaskRevisionRecord:
    scope_dict = (
        task.brief.operating_scope.to_contract_dict()
        if task.brief.operating_scope is not None
        else None
    )
    scope_sha = (
        store_execution_scope_digest(task.brief.operating_scope)
        if task.brief.operating_scope is not None
        else None
    )
    return SvTaskRevisionRecord(
        task_id=task.id,
        revision=task.revision,
        goal_track=task.brief.goal_track.value,
        decision_question=task.brief.decision_question,
        subject=task.brief.subject,
        platform=task.brief.platform.value,
        market=task.brief.market,
        language=task.brief.language,
        performance_start=task.brief.performance_window.start,
        performance_end=task.brief.performance_window.end,
        performance_timezone=task.brief.performance_window.timezone,
        stop_condition=task.brief.stop_condition,
        initial_rights_state=task.brief.initial_rights_state.value,
        operating_scope=scope_dict,
        operating_scope_sha256=scope_sha,
        scope_migration_status=task.brief.scope_migration_status,
        canonical_version=version.value,
        brief_digest=canonical_digest(
            task_brief_digest_payload(task.brief, version=version),
            version=version,
        ),
        created_at=task.updated_at,
    )


def _task_from_records(head: SvTaskRecord, revision: SvTaskRevisionRecord) -> Task:
    version = CanonicalJsonVersion(revision.canonical_version)
    scope = (
        parse_store_execution_scope(revision.operating_scope)
        if revision.operating_scope is not None
        else None
    )
    brief = TaskBrief(
        goal_track=GoalTrack(revision.goal_track),
        decision_question=revision.decision_question,
        subject=revision.subject,
        platform=TargetPlatform(revision.platform),
        market=revision.market,
        language=revision.language,
        performance_window=PerformanceWindow(
            start=revision.performance_start,
            end=revision.performance_end,
            timezone=revision.performance_timezone,
        ),
        stop_condition=revision.stop_condition,
        initial_rights_state=RightsState(revision.initial_rights_state),
        operating_scope=scope,
        scope_migration_status=revision.scope_migration_status,
    )
    if not verify_canonical_digest(
        task_brief_digest_payload(brief, version=version),
        revision.brief_digest,
        version=version,
    ):
        raise JournalIntegrityError("task_brief_digest_mismatch")
    return Task(
        id=head.id,
        revision=revision.revision,
        brief=brief,
        created_at=head.created_at,
        updated_at=revision.created_at,
    )


def _replay_union(task_id: UUID) -> Any:
    task_events = select(
        SvTaskEventRecord.id.label("event_id"),
        SvTaskEventRecord.event_sequence,
        literal(EventStream.TASK.value).label("stream"),
        SvTaskEventRecord.event_type,
        SvTaskEventRecord.task_id,
        SvTaskEventRecord.run_id,
        SvTaskEventRecord.task_revision,
        SvTaskEventRecord.run_revision,
        SvTaskEventRecord.payload,
        SvTaskEventRecord.payload_digest,
        SvTaskEventRecord.canonical_version,
    ).where(SvTaskEventRecord.task_id == task_id)
    tool_events = select(
        SvToolRunEventRecord.id.label("event_id"),
        SvToolRunEventRecord.event_sequence,
        literal(EventStream.TOOL_RUN.value).label("stream"),
        SvToolRunEventRecord.event_type,
        SvToolRunEventRecord.task_id,
        SvToolRunEventRecord.run_id,
        SvToolRunEventRecord.task_revision,
        SvToolRunEventRecord.run_revision,
        SvToolRunEventRecord.payload,
        SvToolRunEventRecord.payload_digest,
        SvToolRunEventRecord.canonical_version,
    ).where(SvToolRunEventRecord.task_id == task_id)
    decision_events = select(
        SvDecisionEventRecord.id.label("event_id"),
        SvDecisionEventRecord.event_sequence,
        literal(EventStream.DECISION.value).label("stream"),
        SvDecisionEventRecord.event_type,
        SvDecisionEventRecord.task_id,
        SvDecisionEventRecord.run_id,
        SvDecisionEventRecord.task_revision,
        SvDecisionEventRecord.run_revision,
        SvDecisionEventRecord.payload,
        SvDecisionEventRecord.payload_digest,
        SvDecisionEventRecord.canonical_version,
    ).where(SvDecisionEventRecord.task_id == task_id)
    return union_all(task_events, tool_events, decision_events)


def _replay_entry_from_row(row: dict[str, Any]) -> ReplayEntry:
    try:
        stream = EventStream(row["stream"])
        event_type: EventType
        if stream is EventStream.TASK:
            event_type = TaskEventType(row["event_type"])
        elif stream is EventStream.TOOL_RUN:
            event_type = ToolRunEventType(row["event_type"])
        else:
            event_type = DecisionEventType(row["event_type"])
    except (KeyError, ValueError) as exc:
        raise EventSchemaUnsupported("event_type_unknown") from exc
    return ReplayEntry(
        event_id=row["event_id"],
        event_sequence=row["event_sequence"],
        stream=stream,
        event_type=event_type,
        task_id=row["task_id"],
        run_id=row["run_id"],
        task_revision=row["task_revision"],
        run_revision=row["run_revision"],
        payload=row["payload"],
        payload_digest=row["payload_digest"],
        canonical_version=CanonicalJsonVersion(
            row.get("canonical_version", CanonicalJsonVersion.LEGACY_STRIP_V1.value)
        ),
    )
