import asyncio
import hashlib
from pathlib import Path
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    VideoProjectOutboxEventRecord,
    VideoProjectRecord,
)
from app.adapters.db.video_project_outbox_repository import VideoProjectOutboxRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.outbox import (
    publish_pending_video_project_outbox,
    reconcile_video_project_outbox,
    retry_dead_video_project_outbox,
)
from app.application.video_project_executor import VideoProjectStepExecutor
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_projects import VideoProjectRunner, VideoProjectWorker
from app.domain.video.budget import BudgetLimits
from app.domain.video.contracts import VideoTaskState
from app.domain.video.projects import VideoProject, VideoProjectStatus
from app.domain.video.scenes import SceneKey, StepKey
from app.ports.image_provider import (
    ImageGenerationItem,
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageSubmission,
)
from app.ports.media_assembly import MediaAssemblyRequest, MediaAssemblyResult
from app.ports.media_intake import DownloadedMedia, MediaProbeResult
from app.ports.text_provider import TextGenerationRequest, TextGenerationResult
from app.ports.video_provider import (
    VideoGenerationRequest,
    VideoSubmission,
    VideoTaskStatus,
)
from app.worker.reconciler import RECONCILE_INTERVAL_SECONDS


class _DummyText:
    async def generate(self, _request: TextGenerationRequest) -> TextGenerationResult:
        return TextGenerationResult(model="fake-text", content='{"summary":"ok"}')


class _DummyIntake:
    async def download(self, _url: str, destination_dir: Path) -> DownloadedMedia:
        destination_dir.mkdir(parents=True, exist_ok=True)
        path = destination_dir / "dl.mp4"
        payload = b"fake-video-bytes"
        path.write_bytes(payload)
        return DownloadedMedia(
            path=path,
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            mime_type="video/mp4",
        )


class _DummyProbe:
    async def probe(self, _media: DownloadedMedia) -> MediaProbeResult:
        return MediaProbeResult(
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=False,
        )


class _DummyAssembler:
    async def compose(self, request: MediaAssemblyRequest) -> MediaAssemblyResult:
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        request.output_path.write_bytes(b"final")
        return MediaAssemblyResult(
            path=request.output_path,
            sha256=hashlib.sha256(b"final").hexdigest(),
            size_bytes=5,
            duration_seconds=5.0,
            width=720,
            height=1280,
            video_codec="h264",
            has_audio=False,
        )


class _MultiPollVideoProvider:
    provider_label = "tokenhub"

    def __init__(self, states: list[VideoTaskState]) -> None:
        self.states = states
        self.submit_calls = 0
        self.status_calls = 0

    async def submit(self, request: VideoGenerationRequest) -> VideoSubmission:
        self.submit_calls += 1
        return VideoSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id="vid-poll-1",
            state=VideoTaskState.QUEUED,
        )

    async def get_status(self, submission: VideoSubmission) -> VideoTaskStatus:
        state = self.states[min(self.status_calls, len(self.states) - 1)]
        self.status_calls += 1
        return VideoTaskStatus(
            task_id=submission.task_id,
            state=state,
            output_url="https://cdn.example/clip.mp4" if state is VideoTaskState.SUCCEEDED else None,
        )


class _MultiPollImageProvider:
    provider_label = "tencent_vod_aigc"

    def __init__(self, polls_before_finish: int) -> None:
        self.polls_before_finish = polls_before_finish
        self.submit_calls = 0
        self.poll_calls = 0

    async def submit(self, request: ImageGenerationRequest) -> ImageSubmission:
        self.submit_calls += 1
        return ImageSubmission(
            provider=self.provider_label,
            model=request.model,
            task_id="img-poll-1",
        )

    async def poll_once(
        self,
        submission: ImageSubmission,
        request: ImageGenerationRequest,
    ) -> ImageGenerationResult | None:
        self.poll_calls += 1
        if self.poll_calls <= self.polls_before_finish:
            return None
        return ImageGenerationResult(
            model=request.model,
            images=[
                ImageGenerationItem(
                    b64_json="iVBORw0KGgo=",
                )
            ],
            provider_task_id=submission.task_id,
        )

    async def complete(
        self,
        submission: ImageSubmission,
        request: ImageGenerationRequest,
    ) -> ImageGenerationResult:
        raise AssertionError("short-task worker mode should use poll_once, not complete")


async def _seed_project_at_step(
    factory: async_sessionmaker,
    target_step: StepKey,
) -> UUID:
    project = VideoProject.create(
        scene=SceneKey.S1_PRODUCT_DIRECT,
        title="Outbox test project",
        brief={
            "product_name": "Bottle",
            "selling_points": ["fast heating"],
            "usage_scene": "night feed",
            "tone": "warm",
            "duration_seconds": 5,
            "image_prompt": "A white bottle",
            "prompt": "A white bottle rotates",
        },
    )
    while project.current_step is not None and project.current_step.key is not target_step:
        project = project.start_current_step()
        project = project.complete_current_step({})
        if project.status is VideoProjectStatus.AWAITING_APPROVAL:
            project = project.approve_current_gate(decision="approved", rationale="ok")
    async with factory() as session, session.begin():
        await VideoProjectRepository(session).add(project)
    return project.id


async def test_outbox_recovers_broker_outage_in_one_cycle_without_duplicate_paid_submit(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    assert RECONCILE_INTERVAL_SECONDS == 5
    engine = create_async_engine(test_database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        project_id = await _seed_project_at_step(factory, StepKey.SEEDANCE_CLIPS)
        async with factory() as session, session.begin():
            started, outbox_id = await VideoProjectRunner(session).start_next_with_outbox(
                project_id
            )
        assert started.status is VideoProjectStatus.RUNNING

        # Inject broker outage during immediate post-commit nudge.
        async with factory() as session:
            def broken_broker(_name: str, _pid: UUID) -> None:
                raise OSError("broker down")

            nudge = await publish_pending_video_project_outbox(
                session, broken_broker, outbox_id=outbox_id
            )
        assert nudge.failed == 1
        assert nudge.published == 0

        # Project remains RUNNING (never falsely failed by broker outage).
        async with factory() as session:
            stored = await VideoProjectRepository(session).get(project_id)
            assert stored is not None and stored.status is VideoProjectStatus.RUNNING
            # Simulate one reconciler scan cycle elapsing.
            await session.execute(
                update(VideoProjectOutboxEventRecord)
                .where(VideoProjectOutboxEventRecord.id == outbox_id)
                .values(available_at=started.created_at)
            )
            await session.commit()

        dispatched: list[UUID] = []
        reconciled = await reconcile_video_project_outbox(
            factory, lambda _name, pid: dispatched.append(pid)
        )
        assert reconciled.published == 1
        assert dispatched == [project_id]

        # Duplicate delivery concurrently executes against M1-3 lease -> exactly 1 paid submit.
        provider = _MultiPollVideoProvider([VideoTaskState.SUCCEEDED])
        executor = VideoProjectStepExecutor(
            text_provider=_DummyText(),
            video_provider=provider,
            intake=_DummyIntake(),
            probe=_DummyProbe(),
            assembler=_DummyAssembler(),
            journal=DbVideoProjectStepJournal(factory),
            output_root=tmp_path,
            budget_limits=BudgetLimits(),
            poll_interval_seconds=0.01,
            max_polls=5,
            requeue_on_poll_pending=True,
            max_polls_per_invocation=1,
        )
        worker = VideoProjectWorker(factory, executor)
        await asyncio.gather(
            worker.execute_current(project_id),
            worker.execute_current(project_id),
        )
        assert provider.submit_calls == 1
    finally:
        await engine.dispose()


async def test_outbox_dead_letter_marks_step_failed_and_operator_retry_recovers(
    test_database_url: str,
) -> None:
    engine = create_async_engine(test_database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        project_id = await _seed_project_at_step(factory, StepKey.SCRIPTS)
        async with factory() as session, session.begin():
            started, outbox_id = await VideoProjectRunner(session).start_next_with_outbox(
                project_id
            )

        # Simulate exhausted attempts.
        async with factory() as session, session.begin():
            await session.execute(
                update(VideoProjectOutboxEventRecord)
                .where(VideoProjectOutboxEventRecord.id == outbox_id)
                .values(delivery_attempt_count=3, available_at=started.created_at)
            )

        async with factory() as session:
            result = await publish_pending_video_project_outbox(
                session,
                lambda _name, _pid: (_ for _ in ()).throw(OSError("still down")),
                outbox_id=outbox_id,
                max_delivery_attempts=3,
            )
        assert result.dead_lettered == 1

        async with factory() as session:
            outbox_row = await VideoProjectOutboxRepository(session).get(outbox_id)
            project = await session.get(VideoProjectRecord, project_id)
            events = (
                await session.scalars(
                    select(VideoProjectEventRecord.event_type).where(
                        VideoProjectEventRecord.project_id == project_id
                    )
                )
            ).all()
        assert outbox_row is not None and outbox_row.delivery_state == "dead"
        assert project is not None and project.status == "failed"
        assert project.steps[project.current_step_index]["error_code"] == (
            "OUTBOX_MAX_DELIVERY_ATTEMPTS"
        )
        assert "video.project.dispatch_dead_lettered" in events

        # Operator CLI recovery resets step -> RUNNING and enqueues a new pending outbox row.
        async with factory() as session:
            new_outbox_id = await retry_dead_video_project_outbox(
                session, project_id=project_id
            )
        dispatched: list[UUID] = []
        async with factory() as session:
            replayed = await publish_pending_video_project_outbox(
                session,
                lambda _name, pid: dispatched.append(pid),
                outbox_id=new_outbox_id,
            )
        assert replayed.published == 1
        assert dispatched == [project_id]
    finally:
        await engine.dispose()


async def test_long_polling_video_and_image_complete_via_short_task_reenqueue(
    test_database_url: str,
    tmp_path: Path,
) -> None:
    engine = create_async_engine(test_database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        # --- Video multi-poll re-enqueue ---
        video_project_id = await _seed_project_at_step(factory, StepKey.SEEDANCE_CLIPS)
        async with factory() as session, session.begin():
            await VideoProjectRunner(session).start_next_with_outbox(video_project_id)
        video_provider = _MultiPollVideoProvider(
            [VideoTaskState.QUEUED, VideoTaskState.RUNNING, VideoTaskState.SUCCEEDED]
        )
        video_worker = VideoProjectWorker(
            factory,
            VideoProjectStepExecutor(
                text_provider=_DummyText(),
                video_provider=video_provider,
                intake=_DummyIntake(),
                probe=_DummyProbe(),
                assembler=_DummyAssembler(),
                journal=DbVideoProjectStepJournal(factory),
                output_root=tmp_path,
                budget_limits=BudgetLimits(),
                poll_interval_seconds=5.0,
                max_polls=10,
                requeue_on_poll_pending=True,
                max_polls_per_invocation=1,
            ),
        )
        # Round 1: submit + QUEUED -> defers poll
        p1 = await video_worker.execute_current(video_project_id)
        assert p1.status is VideoProjectStatus.RUNNING
        assert video_provider.submit_calls == 1
        # Round 2: resume + RUNNING -> defers poll (no resubmit!)
        p2 = await video_worker.execute_current(video_project_id)
        assert p2.status is VideoProjectStatus.RUNNING
        assert video_provider.submit_calls == 1
        # Round 3: resume + SUCCEEDED -> completes step
        p3 = await video_worker.execute_current(video_project_id)
        assert p3.status is not VideoProjectStatus.RUNNING
        assert video_provider.submit_calls == 1

        async with factory() as session:
            outbox_rows = (
                await session.scalars(
                    select(VideoProjectOutboxEventRecord)
                    .where(VideoProjectOutboxEventRecord.project_id == video_project_id)
                    .order_by(VideoProjectOutboxEventRecord.dispatch_seq)
                )
            ).all()
        assert len(outbox_rows) == 3  # initial + 2 deferred poll dispatches

        # --- Image multi-poll re-enqueue ---
        image_project_id = await _seed_project_at_step(factory, StepKey.KEYFRAME_IMAGES)
        async with factory() as session, session.begin():
            await VideoProjectRunner(session).start_next_with_outbox(image_project_id)
        image_provider = _MultiPollImageProvider(polls_before_finish=2)
        image_worker = VideoProjectWorker(
            factory,
            VideoProjectStepExecutor(
                text_provider=_DummyText(),
                video_provider=video_provider,
                image_task_provider=image_provider,
                intake=_DummyIntake(),
                probe=_DummyProbe(),
                assembler=_DummyAssembler(),
                journal=DbVideoProjectStepJournal(factory),
                output_root=tmp_path,
                budget_limits=BudgetLimits(),
                image_poll_interval_seconds=5.0,
                image_max_polls=10,
                requeue_on_poll_pending=True,
                max_polls_per_invocation=1,
            ),
        )
        ip1 = await image_worker.execute_current(image_project_id)
        assert ip1.status is VideoProjectStatus.RUNNING
        ip2 = await image_worker.execute_current(image_project_id)
        assert ip2.status is VideoProjectStatus.RUNNING
        ip3 = await image_worker.execute_current(image_project_id)
        assert ip3.status is not VideoProjectStatus.RUNNING
        assert image_provider.submit_calls == 1
        assert image_provider.poll_calls == 3
    finally:
        await engine.dispose()
