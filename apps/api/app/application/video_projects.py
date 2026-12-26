from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.outbox import VIDEO_PROJECT_TASK_NAME
from app.application.video_project_executor import (
    StepBlocked,
    StepExecutionFailed,
    StepPollPending,
    compute_tts_input_digest,
)
from app.application.video_project_facts import (
    resolve_and_validate_binding,
    verify_bound_facts_for_update,
)
from app.application.video_project_journal import find_unreconciled_for_step
from app.domain.video.projects import (
    FactBindingMode,
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey, StepKey


class VideoProjectNotFound(Exception):
    code = "VIDEO_PROJECT_NOT_FOUND"


class StepSubmitUnreconciled(Exception):
    def __init__(
        self,
        *,
        code: str,
        step_key: str,
        operation: str,
        detail: str,
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.step_key = step_key
        self.operation = operation


class StepExecutor(Protocol):
    async def execute(self, project: VideoProject, step: VideoProjectStep) -> dict[str, Any]: ...


class DeterministicStepExecutor:
    async def execute(self, project: VideoProject, step: VideoProjectStep) -> dict[str, Any]:
        return {
            "status": "placeholder",
            "step": step.key.value,
            "scene": project.scene.value,
            "title": project.title,
            "brief": project.brief,
            "note": (
                "Orchestration state only. Image, TTS and prompt providers are "
                "wired in a later stage."
            ),
        }


@dataclass(frozen=True, slots=True)
class VideoProjectCommand:
    scene: SceneKey
    title: str
    brief: dict[str, Any]
    product_id: UUID | None = None
    fact_snapshot_id: UUID | None = None
    selected_fact_ids: tuple[UUID, ...] | None = None
    excluded_fact_ids: tuple[UUID, ...] = ()
    created_by_user_id: str | None = None


class VideoProjectService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repository = VideoProjectRepository(session)

    async def create(self, command: VideoProjectCommand) -> VideoProject:
        binding = await resolve_and_validate_binding(
            self._session,
            scene=command.scene,
            product_id=command.product_id,
            fact_snapshot_id=command.fact_snapshot_id,
            selected_fact_ids=command.selected_fact_ids,
            excluded_fact_ids=command.excluded_fact_ids,
        )
        project = VideoProject.create(
            scene=command.scene,
            title=command.title,
            brief=command.brief,
            product_id=binding.product_id,
            fact_snapshot_id=binding.fact_snapshot_id,
            fact_binding_mode=binding.mode,
            selected_fact_ids=binding.selected_fact_ids,
            excluded_fact_ids=binding.excluded_fact_ids,
            created_by_user_id=command.created_by_user_id,
        )
        await self._repository.add(project)
        await self._repository.append_event(
            project.id,
            "video.project.created",
            {
                "scene": project.scene.value,
                "title": project.title,
                "fact_binding_mode": project.fact_binding_mode.value,
                "fact_snapshot_id": (
                    str(project.fact_snapshot_id)
                    if project.fact_snapshot_id is not None
                    else None
                ),
            },
        )
        return project

    async def get(self, project_id: UUID) -> VideoProject:
        project = await self._repository.get(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        return project

    async def list_recent(self, *, limit: int = 50) -> list[VideoProject]:
        return await self._repository.list_recent(limit=limit)

    async def duplicate(
        self,
        project_id: UUID,
        *,
        title: str | None = None,
        product_id: UUID | None = None,
        fact_snapshot_id: UUID | None = None,
        selected_fact_ids: tuple[UUID, ...] | None = None,
        excluded_fact_ids: tuple[UUID, ...] | None = None,
    ) -> VideoProject:
        source = await self.get(project_id)
        if product_id is not None or fact_snapshot_id is not None:
            binding = await resolve_and_validate_binding(
                self._session,
                scene=source.scene,
                product_id=product_id,
                fact_snapshot_id=fact_snapshot_id,
                selected_fact_ids=selected_fact_ids,
                excluded_fact_ids=excluded_fact_ids or (),
            )
        elif source.fact_binding_mode is FactBindingMode.BOUND:
            await verify_bound_facts_for_update(self._session, source)
            binding = await resolve_and_validate_binding(
                self._session,
                scene=source.scene,
                product_id=source.product_id,
                fact_snapshot_id=source.fact_snapshot_id,
                selected_fact_ids=source.selected_fact_ids,
                excluded_fact_ids=source.excluded_fact_ids,
            )
        else:
            binding = await resolve_and_validate_binding(
                self._session,
                scene=source.scene,
                product_id=None,
                fact_snapshot_id=None,
                selected_fact_ids=selected_fact_ids,
                excluded_fact_ids=excluded_fact_ids or (),
            )
        duplicated = source.duplicate(
            title=title,
            product_id=binding.product_id,
            fact_snapshot_id=binding.fact_snapshot_id,
            fact_binding_mode=binding.mode,
            selected_fact_ids=binding.selected_fact_ids,
            excluded_fact_ids=binding.excluded_fact_ids,
            created_by_user_id=source.created_by_user_id,
        )
        await self._repository.add(duplicated)
        await self._repository.append_event(
            duplicated.id,
            "video.project.created",
            {
                "scene": duplicated.scene.value,
                "title": duplicated.title,
                "duplicated_from": str(source.id),
                "fact_binding_mode": duplicated.fact_binding_mode.value,
                "fact_snapshot_id": (
                    str(duplicated.fact_snapshot_id)
                    if duplicated.fact_snapshot_id is not None
                    else None
                ),
            },
        )
        return duplicated


class VideoProjectRunner:
    def __init__(
        self,
        session: AsyncSession,
        executor: StepExecutor | None = None,
    ) -> None:
        self._session = session
        self._repository = VideoProjectRepository(session)
        self._executor = executor or DeterministicStepExecutor()

    async def start_next(self, project_id: UUID) -> VideoProject:
        started, _outbox_id = await self.start_next_with_outbox(project_id)
        return started

    async def start_next_with_outbox(self, project_id: UUID) -> tuple[VideoProject, UUID]:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        await verify_bound_facts_for_update(self._session, project)
        started = project.start_current_step()
        step = started.current_step
        if step is None:
            raise VideoProjectNotFound("project has no current step")
        await self._repository.save(started)
        await self._repository.append_event(
            project_id,
            "video.project.step_started",
            {"step": step.key.value},
        )
        outbox = await VideoProjectOutboxRepository(self._session).enqueue(
            project_id,
            step_key=step.key.value,
            project_revision=started.revision,
            task_name=VIDEO_PROJECT_TASK_NAME,
            dispatch_seq=0,
        )
        return started, outbox.id

    async def fail_current(
        self,
        project_id: UUID,
        *,
        error_code: str,
        error_message: str,
    ) -> VideoProject:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        failed = project.fail_current_step(
            error_code=error_code,
            error_message=error_message,
        )
        await self._repository.save(failed)
        await self._repository.append_event(
            project_id,
            "video.project.step_failed",
            {"error_code": error_code},
        )
        return failed

    async def skip_current(self, project_id: UUID, reason: str) -> VideoProject:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        skipped = project.skip_current_step(reason)
        await self._repository.save(skipped)
        await self._repository.append_event(
            project_id,
            "video.project.step_skipped",
            {"reason": reason[:2000]},
        )
        return skipped

    async def retry_failed(
        self,
        project_id: UUID,
        *,
        default_voice_id: str = "",
        tts_model: str = "tts-l1-v3",
    ) -> VideoProject:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        step = project.current_step
        if (
            project.status is VideoProjectStatus.FAILED
            and step is not None
            and step.status is VideoStepStatus.FAILED
        ):
            tts_digest = (
                compute_tts_input_digest(
                    project,
                    tts_model=tts_model,
                    default_voice_id=default_voice_id,
                )
                if step.key is StepKey.TTS_AUDIO
                else None
            )
            unreconciled = await find_unreconciled_for_step(
                self._session,
                project_id,
                step.key.value,
                tts_input_digest=tts_digest,
            )
            if unreconciled is not None:
                raise StepSubmitUnreconciled(
                    code=unreconciled.error_code_for_block,
                    step_key=step.key.value,
                    operation=unreconciled.operation,
                    detail=(
                        f"A previous {unreconciled.operation} submit may have reached the "
                        "provider and is unreconciled. Reconcile it via "
                        f"/api/v1/video-projects/{project_id}/reconciliations before retrying."
                    ),
                )
        recovered = project.retry_failed_step()
        recovered_step = recovered.current_step
        if recovered_step is None:
            raise VideoProjectNotFound("project has no current step")
        await self._repository.save(recovered)
        await self._repository.append_event(
            project_id,
            "video.project.step_retry_requested",
            {"step": recovered_step.key.value},
        )
        return recovered

    async def decide_gate(
        self,
        project_id: UUID,
        *,
        decision: str,
        rationale: str | None,
    ) -> VideoProject:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        updated = project.approve_current_gate(
            decision=decision,
            rationale=rationale,
        )
        await self._repository.save(updated)
        if decision == "revise":
            step = updated.current_step
            if step is None:
                raise VideoProjectNotFound("project has no current step")
            await self._repository.append_event(
                project_id,
                "video.project.gate_revise_requested",
                {"step": step.key.value, "rationale": rationale},
            )
        else:
            await self._repository.append_event(
                project_id,
                "video.project.gate_decided",
                {"decision": decision, "status": updated.status.value},
            )
        return updated

    async def update_brief(
        self,
        project_id: UUID,
        *,
        brief: dict[str, Any],
        title: str | None = None,
    ) -> VideoProject:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        updated = project.update_brief(brief, title=title)
        await self._repository.save(updated)
        await self._repository.append_event(
            project_id,
            "video.project.brief_updated",
            {"updated_keys": sorted(brief.keys()), "title_updated": title is not None},
        )
        return updated


class VideoProjectWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        executor: StepExecutor,
        *,
        lease_ttl_seconds: int = 900,
    ) -> None:
        self._session_factory = session_factory
        self._executor = executor
        self._lease_ttl_seconds = lease_ttl_seconds

    async def execute_current(self, project_id: UUID) -> VideoProject:
        lease_token = uuid4()
        async with self._session_factory() as session, session.begin():
            project, acquired = await VideoProjectRepository(session).acquire_execution_lease(
                project_id,
                lease_token=lease_token,
                ttl_seconds=self._lease_ttl_seconds,
            )
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        step = project.current_step
        if (
            not acquired
            or project.status is not VideoProjectStatus.RUNNING
            or step is None
            or step.status is not VideoStepStatus.RUNNING
        ):
            return project
        try:
            execute_with_lease = getattr(self._executor, "execute_with_lease", None)
            if callable(execute_with_lease):
                output = await execute_with_lease(project, step, lease_token=lease_token)
            else:
                output = await self._executor.execute(project, step)
        except StepPollPending as pending:
            return await self._defer_poll(project_id, pending, lease_token=lease_token)
        except (StepBlocked, StepExecutionFailed) as exc:
            return await self._fail(
                project_id,
                exc.code,
                str(exc),
                output=getattr(exc, "output", None),
                lease_token=lease_token,
            )
        except Exception:
            await self._release_lease(project_id, lease_token=lease_token)
            raise

        async with self._session_factory() as session, session.begin():
            repository = VideoProjectRepository(session)
            current = await repository.get_for_update(project_id)
            if current is None:
                raise VideoProjectNotFound(str(project_id))
            current_step = current.current_step
            if (
                current.current_step_index != project.current_step_index
                or current_step is None
                or current_step.status is not VideoStepStatus.RUNNING
            ):
                await repository.release_execution_lease(project_id, lease_token=lease_token)
                return current
            completed = current.complete_current_step(output)
            if not await repository.save_with_lease(completed, lease_token=lease_token):
                return current
            await repository.append_event(
                project_id,
                "video.project.step_completed",
                {
                    "step": step.key.value,
                    "status": completed.status.value,
                },
            )
            return completed

    async def _fail(
        self,
        project_id: UUID,
        error_code: str,
        error_message: str,
        *,
        output: dict[str, Any] | None = None,
        lease_token: UUID,
    ) -> VideoProject:
        async with self._session_factory() as session, session.begin():
            repository = VideoProjectRepository(session)
            current = await repository.get_for_update(project_id)
            if current is None:
                raise VideoProjectNotFound(str(project_id))
            current_step = current.current_step
            if current_step is None or current_step.status is not VideoStepStatus.RUNNING:
                await repository.release_execution_lease(project_id, lease_token=lease_token)
                return current
            failed = current.fail_current_step(
                error_code=error_code,
                error_message=error_message,
                output=output,
            )
            if not await repository.save_with_lease(failed, lease_token=lease_token):
                return current
            await repository.append_event(
                project_id,
                "video.project.step_failed",
                {
                    "step": current_step.key.value,
                    "error_code": error_code,
                },
            )
            return failed

    async def _defer_poll(
        self,
        project_id: UUID,
        pending: StepPollPending,
        *,
        lease_token: UUID,
    ) -> VideoProject:
        async with self._session_factory() as session, session.begin():
            repository = VideoProjectRepository(session)
            current = await repository.get_for_update(project_id)
            if current is None:
                raise VideoProjectNotFound(str(project_id))
            current_step = current.current_step
            if (
                current.status is not VideoProjectStatus.RUNNING
                or current_step is None
                or current_step.status is not VideoStepStatus.RUNNING
            ):
                await repository.release_execution_lease(project_id, lease_token=lease_token)
                return current
            released = await repository.release_execution_lease(
                project_id, lease_token=lease_token
            )
            if not released:
                return current
            await repository.append_event(
                project_id,
                "video.project.poll_deferred",
                {
                    "step": pending.step_key,
                    "operation": pending.operation,
                    "task_id": pending.task_id,
                    "poll_count": pending.poll_count,
                },
            )
            outbox_repo = VideoProjectOutboxRepository(session)
            next_seq = await outbox_repo.next_dispatch_seq(project_id, current.revision)
            await outbox_repo.enqueue(
                project_id,
                step_key=pending.step_key,
                project_revision=current.revision,
                task_name=VIDEO_PROJECT_TASK_NAME,
                dispatch_seq=next_seq,
                delay_seconds=pending.next_delay_seconds,
                extra_payload={
                    "poll_count": pending.poll_count,
                    "operation": pending.operation,
                },
            )
            return current

    async def _release_lease(self, project_id: UUID, *, lease_token: UUID) -> None:
        async with self._session_factory() as session, session.begin():
            await VideoProjectRepository(session).release_execution_lease(
                project_id,
                lease_token=lease_token,
            )
