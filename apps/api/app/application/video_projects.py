from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.video_project_executor import StepBlocked, StepExecutionFailed
from app.domain.video.projects import (
    VideoProject,
    VideoProjectStatus,
    VideoProjectStep,
    VideoStepStatus,
)
from app.domain.video.scenes import SceneKey


class VideoProjectNotFound(Exception):
    code = "VIDEO_PROJECT_NOT_FOUND"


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


class VideoProjectService:
    def __init__(self, session: AsyncSession) -> None:
        self._repository = VideoProjectRepository(session)

    async def create(self, command: VideoProjectCommand) -> VideoProject:
        project = VideoProject.create(
            scene=command.scene,
            title=command.title,
            brief=command.brief,
        )
        await self._repository.add(project)
        await self._repository.append_event(
            project.id,
            "video.project.created",
            {"scene": project.scene.value, "title": project.title},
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
    ) -> VideoProject:
        source = await self.get(project_id)
        duplicated = source.duplicate(title=title)
        await self._repository.add(duplicated)
        await self._repository.append_event(
            duplicated.id,
            "video.project.created",
            {
                "scene": duplicated.scene.value,
                "title": duplicated.title,
                "duplicated_from": str(source.id),
            },
        )
        return duplicated


class VideoProjectRunner:
    def __init__(
        self,
        session: AsyncSession,
        executor: StepExecutor | None = None,
    ) -> None:
        self._repository = VideoProjectRepository(session)
        self._executor = executor or DeterministicStepExecutor()

    async def start_next(self, project_id: UUID) -> VideoProject:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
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
        return started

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

    async def retry_failed(self, project_id: UUID) -> VideoProject:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        recovered = project.retry_failed_step()
        step = recovered.current_step
        if step is None:
            raise VideoProjectNotFound("project has no current step")
        await self._repository.save(recovered)
        await self._repository.append_event(
            project_id,
            "video.project.step_retry_requested",
            {"step": step.key.value},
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
    ) -> None:
        self._session_factory = session_factory
        self._executor = executor

    async def execute_current(self, project_id: UUID) -> VideoProject:
        async with self._session_factory() as session:
            project = await VideoProjectRepository(session).get(project_id)
        if project is None:
            raise VideoProjectNotFound(str(project_id))
        step = project.current_step
        if (
            project.status is not VideoProjectStatus.RUNNING
            or step is None
            or step.status is not VideoStepStatus.RUNNING
        ):
            return project
        try:
            output = await self._executor.execute(project, step)
        except (StepBlocked, StepExecutionFailed) as exc:
            return await self._fail(project_id, exc.code, str(exc))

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
                return current
            completed = current.complete_current_step(output)
            await repository.save(completed)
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
        self, project_id: UUID, error_code: str, error_message: str
    ) -> VideoProject:
        async with self._session_factory() as session, session.begin():
            repository = VideoProjectRepository(session)
            current = await repository.get_for_update(project_id)
            if current is None:
                raise VideoProjectNotFound(str(project_id))
            current_step = current.current_step
            if (
                current_step is None
                or current_step.status is not VideoStepStatus.RUNNING
            ):
                return current
            failed = current.fail_current_step(
                error_code=error_code,
                error_message=error_message,
            )
            await repository.save(failed)
            await repository.append_event(
                project_id,
                "video.project.step_failed",
                {
                    "step": current_step.key.value,
                    "error_code": error_code,
                },
            )
            return failed
