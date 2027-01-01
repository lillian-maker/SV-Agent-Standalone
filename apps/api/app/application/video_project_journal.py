from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    VideoProjectRecord,
)
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_project_submit_repository import VideoProjectSubmitRepository
from app.adapters.db.video_shot_models import VideoProjectShotRecord
from app.application.points_ledger import PointsLedgerService
from app.domain.billing.price_card import (
    CostCapExceeded,
    LiveChargeLockedError,
    PriceCardModelUnpriced,
    PriceCardRegistry,
)
from app.domain.billing.sell_price_card import SellPriceCardRegistry
from app.domain.video.budget import (
    BudgetExceeded,
    BudgetLimits,
    ProjectUsage,
    assert_budget,
    usage_from_events,
)
from app.domain.video.contracts import VideoTaskState
from app.ports.image_provider import ImageSubmission
from app.ports.tenant_quota import QuotaExceededError
from app.ports.video_project_journal import (
    PROVIDER_RECEIPT_EVENT_TYPES,
    B9SubmitReservation,
    ImageSubmitReservation,
    JournalSubmitBlocked,
    SubmitOperation,
    TextSubmitReservation,
    TtsSubmitReservation,
    UnreconciledSubmit,
    VideoSubmitReservation,
)
from app.ports.video_provider import VideoSubmission

_ATTEMPTED = "video.project.video_submit_attempted"
_SUBMITTED = "video.project.video_submitted"
_IMAGE_ATTEMPTED = "video.project.image_submit_attempted"
_IMAGE_SUBMITTED = "video.project.image_submitted"
_TTS_ATTEMPTED = "video.project.tts_submit_attempted"
_TTS_COMPLETED = "video.project.tts_completed"
_TEXT_ATTEMPTED = "video.project.text_submit_attempted"
_AVATAR_VIDEO_ATTEMPTED = "video.project.avatar_video_submit_attempted"
_LIP_SYNC_ATTEMPTED = "video.project.lip_sync_submit_attempted"
_DUBBING_TTS_ATTEMPTED = "video.project.dubbing_tts_submit_attempted"
_TRANSLATION_ATTEMPTED = "video.project.translation_submit_attempted"
_PROVIDER_COMPLETED = "video.project.provider_completed"
_SUBMIT_REJECTED = "video.project.submit_rejected"
_STORAGE_DEGRADED = "video.project.storage_degraded"

_EVENT_BY_OP: dict[SubmitOperation, str] = {
    "video": _ATTEMPTED,
    "image": _IMAGE_ATTEMPTED,
    "tts": _TTS_ATTEMPTED,
    "text": _TEXT_ATTEMPTED,
    "avatar_video": _AVATAR_VIDEO_ATTEMPTED,
    "lip_sync": _LIP_SYNC_ATTEMPTED,
    "dubbing_tts": _DUBBING_TTS_ATTEMPTED,
    "translation": _TRANSLATION_ATTEMPTED,
}
_OP_BY_EVENT: dict[str, SubmitOperation] = {v: k for k, v in _EVENT_BY_OP.items()}


async def find_legacy_unreconciled_items(
    session: AsyncSession,
    project_id: UUID,
) -> list[UnreconciledSubmit]:
    events = await VideoProjectRepository(session).list_budget_events(project_id)
    reconciliations = await VideoProjectSubmitRepository(session).list_reconciliations(project_id)
    reconciled_legacy_seqs = {
        rec.legacy_attempt_sequence
        for rec in reconciliations
        if rec.legacy_attempt_sequence is not None
    }

    submitted_video_steps = {
        event.payload.get("step")
        for event in events
        if event.event_type == _SUBMITTED
        and isinstance(event.payload.get("task_id"), str)
        and bool(event.payload.get("task_id"))
    }
    submitted_image_steps = {
        event.payload.get("step")
        for event in events
        if event.event_type == _IMAGE_SUBMITTED
        and isinstance(event.payload.get("task_id"), str)
        and bool(event.payload.get("task_id"))
    }
    completed_tts_keys = {
        (event.payload.get("step"), event.payload.get("input_digest"))
        for event in events
        if event.event_type == _TTS_COMPLETED
    }

    pending: list[UnreconciledSubmit] = []
    for event in events:
        op = _OP_BY_EVENT.get(event.event_type)
        if op is None:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if payload.get("attempt_id"):
            continue
        if event.sequence in reconciled_legacy_seqs:
            continue
        step_key = payload.get("step")
        if not isinstance(step_key, str) or not step_key:
            continue
        input_digest = payload.get("input_digest")
        digest_str = input_digest if isinstance(input_digest, str) and input_digest else None
        if op == "video" and step_key in submitted_video_steps:
            continue
        if op == "image" and step_key in submitted_image_steps:
            continue
        if op == "tts" and digest_str is not None and (step_key, digest_str) in completed_tts_keys:
            continue
        provider = payload.get("provider")
        model = payload.get("model")
        pending.append(
            UnreconciledSubmit(
                operation=op,
                step_key=step_key,
                attempt_id=None,
                legacy_attempt_sequence=event.sequence,
                input_digest=digest_str,
                provider=provider if isinstance(provider, str) else None,
                model=model if isinstance(model, str) else None,
                status="unreconciled",
            )
        )
    return pending


async def find_unreconciled_items(
    session: AsyncSession,
    project_id: UUID,
) -> list[UnreconciledSubmit]:
    submit_repo = VideoProjectSubmitRepository(session)
    attempts = await submit_repo.list_unreconciled_attempts(project_id)
    items = [
        UnreconciledSubmit(
            operation=attempt.operation,  # type: ignore[arg-type]
            step_key=attempt.step_key,
            attempt_id=attempt.id,
            legacy_attempt_sequence=None,
            input_digest=attempt.input_digest,
            provider=attempt.provider,
            model=attempt.model,
            status=attempt.status,
            error_code=attempt.error_code,
            error_detail=attempt.error_detail,
            shot_id=attempt.shot_id,
            shot_version_id=attempt.shot_version_id,
        )
        for attempt in attempts
    ]
    items.extend(await find_legacy_unreconciled_items(session, project_id))
    return items


async def find_unreconciled_for_step(
    session: AsyncSession,
    project_id: UUID,
    step_key: str,
    *,
    tts_input_digest: str | None = None,
) -> UnreconciledSubmit | None:
    """Check video, image, and TTS for unreconciled submissions inside the caller's tx."""
    items = await find_unreconciled_items(session, project_id)
    for item in items:
        if item.step_key != step_key:
            continue
        # A legacy TTS/text event without input_digest cannot be proven distinct: fail closed.
        if (
            item.operation in {"tts", "text"}
            and tts_input_digest is not None
            and item.input_digest is not None
            and item.input_digest != tts_input_digest
        ):
            continue
        return item
    return None


class DbVideoProjectStepJournal:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        tenant_id: UUID | None = None,
        price_card_registry: PriceCardRegistry | None = None,
        price_card_version: str | None = None,
        sell_price_card_registry: SellPriceCardRegistry | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._tenant_id = tenant_id
        self._price_card_registry = price_card_registry
        self._price_card_version = price_card_version
        self._sell_price_card_registry = sell_price_card_registry

    async def usage(self, project_id: UUID) -> ProjectUsage:
        async with self._session_factory() as session:
            tenant_id = resolve_session_tenant(session, self._tenant_id)
            rows = await session.execute(
                select(
                    VideoProjectEventRecord.event_type,
                    VideoProjectEventRecord.payload,
                )
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectEventRecord.project_id,
                )
                .where(
                    VideoProjectEventRecord.project_id == project_id,
                    VideoProjectRecord.tenant_id == tenant_id,
                    VideoProjectEventRecord.event_type.in_(PROVIDER_RECEIPT_EVENT_TYPES),
                )
                .order_by(VideoProjectEventRecord.sequence)
            )
            return usage_from_events((event_type, payload) for event_type, payload in rows)

    async def submit_attempted(self, project_id: UUID, step_key: str) -> bool:
        async with self._session_factory() as session:
            return await self._step_has_unreconciled(session, project_id, step_key, "video")

    async def record_submit_attempted(self, project_id: UUID, step_key: str) -> None:
        await self._append(project_id, _ATTEMPTED, {"step": step_key})

    async def submitted_task(self, project_id: UUID, step_key: str) -> VideoSubmission | None:
        async with self._session_factory() as session:
            return await self._video_submitted_task(session, project_id, step_key)

    async def record_submitted(
        self,
        project_id: UUID,
        step_key: str,
        submission: VideoSubmission,
        *,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "step": step_key,
            "provider": submission.provider,
            "model": submission.model,
            "task_id": submission.task_id,
        }
        if shot_version_id is not None:
            payload["shot_id"] = str(shot_id)
            payload["shot_version_id"] = str(shot_version_id)
        await self._append(project_id, _SUBMITTED, payload)

    async def image_submit_attempted(
        self,
        project_id: UUID,
        step_key: str,
    ) -> bool:
        async with self._session_factory() as session:
            return await self._step_has_unreconciled(session, project_id, step_key, "image")

    async def record_image_submit_attempted(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        provider: str,
        model: str,
    ) -> None:
        await self._append(
            project_id,
            _IMAGE_ATTEMPTED,
            {
                "step": step_key,
                "input_digest": input_digest,
                "provider": provider,
                "model": model,
            },
        )

    async def image_submitted_task(
        self,
        project_id: UUID,
        step_key: str,
    ) -> ImageSubmission | None:
        async with self._session_factory() as session:
            return await self._image_submitted_task(session, project_id, step_key)

    async def record_image_submitted(
        self,
        project_id: UUID,
        step_key: str,
        submission: ImageSubmission,
        *,
        input_digest: str,
        units: dict[str, Any],
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "step": step_key,
            "input_digest": input_digest,
            "provider": submission.provider,
            "model": submission.model,
            "task_id": submission.task_id,
            "units": units,
        }
        if shot_version_id is not None:
            payload["shot_id"] = str(shot_id)
            payload["shot_version_id"] = str(shot_version_id)
        await self._append(project_id, _IMAGE_SUBMITTED, payload)

    async def tts_attempted(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str | None = None,
    ) -> bool:
        async with self._session_factory() as session:
            return await self._step_has_unreconciled(
                session,
                project_id,
                step_key,
                "tts",
                input_digest=input_digest,
            )

    async def record_tts_attempted(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        provider: str,
        model: str,
    ) -> None:
        await self._append(
            project_id,
            _TTS_ATTEMPTED,
            {
                "step": step_key,
                "input_digest": input_digest,
                "provider": provider,
                "model": model,
            },
        )

    async def tts_completed(
        self,
        project_id: UUID,
        step_key: str,
        input_digest: str,
    ) -> dict[str, Any] | None:
        async with self._session_factory() as session:
            return await self._tts_completed(session, project_id, step_key, input_digest)

    async def record_tts_completed(
        self,
        project_id: UUID,
        step_key: str,
        input_digest: str,
        payload: dict[str, Any],
    ) -> None:
        await self._append(
            project_id,
            _TTS_COMPLETED,
            {
                "step": step_key,
                "input_digest": input_digest,
                **payload,
            },
        )

    async def record_provider_completed(
        self,
        project_id: UUID,
        step_key: str,
        payload: dict[str, Any],
    ) -> None:
        await self._append(
            project_id,
            _PROVIDER_COMPLETED,
            {"step": step_key, **payload},
        )

    async def record_storage_degraded(
        self,
        project_id: UUID,
        step_key: str,
        payload: dict[str, Any],
    ) -> None:
        await self._append(
            project_id,
            _STORAGE_DEGRADED,
            {"step": step_key, **payload},
        )

    async def count_poll_deferrals(
        self,
        project_id: UUID,
        step_key: str,
        operation: str,
        task_id: str,
        *,
        shot_version_id: UUID | None = None,
    ) -> int:
        async with self._session_factory() as session:
            tenant_id = resolve_session_tenant(session, self._tenant_id)
            rows = await session.scalars(
                select(VideoProjectEventRecord.payload)
                .join(
                    VideoProjectRecord,
                    VideoProjectRecord.id == VideoProjectEventRecord.project_id,
                )
                .where(
                    VideoProjectEventRecord.project_id == project_id,
                    VideoProjectRecord.tenant_id == tenant_id,
                    VideoProjectEventRecord.event_type == "video.project.poll_deferred",
                )
            )
            shot_ver_str = str(shot_version_id) if shot_version_id is not None else None
            return sum(
                1
                for payload in rows
                if isinstance(payload, dict)
                and payload.get("step") == step_key
                and payload.get("operation") == operation
                and payload.get("task_id") == task_id
                and payload.get("shot_version_id") == shot_ver_str
            )

    async def reserve_video_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        duration_seconds: float,
        limits: BudgetLimits,
        lease_token: UUID | None = None,
        resolution: str | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> VideoSubmitReservation:
        try:
            async with self._session_factory() as session, session.begin():
                # Fixed lock order: tenant_points_accounts -> video_projects -> video_project_shots.
                await PointsLedgerRepository(session, tenant_id=self._tenant_id).lock_tenant_account()
                await self._lock_and_verify_lease(session, project_id, lease_token)
                await self._lock_shot_if_present(session, project_id, shot_id, shot_version_id)
                submit_repo = VideoProjectSubmitRepository(session)
                accepted = await submit_repo.find_accepted_attempt(
                    project_id, step_key, "video", shot_version_id=shot_version_id
                )
                if accepted is not None and accepted.external_task_id:
                    reserve_entry = await PointsLedgerRepository(
                        session, tenant_id=self._tenant_id
                    ).get_reserve_by_attempt(accepted.id)
                    return VideoSubmitReservation(
                        kind="resume",
                        attempt_id=accepted.id,
                        submission=VideoSubmission(
                            provider=accepted.provider,
                            model=accepted.model,
                            task_id=accepted.external_task_id,
                            state=VideoTaskState.QUEUED,
                        ),
                        credits_reserved=(
                            int(reserve_entry.credits) if reserve_entry is not None else None
                        ),
                    )
                existing = await self._video_submitted_task(
                    session, project_id, step_key, shot_version_id=shot_version_id
                )
                if existing is not None:
                    return VideoSubmitReservation(kind="resume", submission=existing)
                if await self._step_has_unreconciled(
                    session, project_id, step_key, "video", shot_version_id=shot_version_id
                ):
                    raise JournalSubmitBlocked(
                        "VIDEO_SUBMIT_UNRECONCILED",
                        "A previous submit may have reached the provider. "
                        "Reconcile the provider task before retrying.",
                    )
                usage = await self._usage_in_session(session, project_id)
                try:
                    assert_budget(limits, usage, video_seconds=duration_seconds)
                except BudgetExceeded as exc:
                    raise JournalSubmitBlocked(exc.code, str(exc)) from exc
                attempt_id = uuid4()
                await submit_repo.add_attempt(
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation="video",
                    input_digest=input_digest,
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    shot_id=shot_id,
                    shot_version_id=shot_version_id,
                )
                reserved_credits = await self._reserve_ledger_in_session(
                    session,
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation="video",
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    units={"seconds": duration_seconds},
                    resolution=resolution,
                    limits=limits,
                )
                event_payload: dict[str, Any] = {
                    "step": step_key,
                    "attempt_id": str(attempt_id),
                    "input_digest": input_digest,
                    "provider": provider,
                    "model": model,
                }
                if shot_version_id is not None:
                    event_payload["shot_id"] = str(shot_id)
                    event_payload["shot_version_id"] = str(shot_version_id)
                await VideoProjectRepository(session).append_event(
                    project_id,
                    _ATTEMPTED,
                    event_payload,
                )
                return VideoSubmitReservation(
                    kind="proceed",
                    attempt_id=attempt_id,
                    credits_reserved=reserved_credits,
                )
        except IntegrityError as exc:
            raise JournalSubmitBlocked(
                "VIDEO_SUBMIT_UNRECONCILED",
                "Another video submit attempt is already active or unreconciled for this step.",
            ) from exc

    async def reserve_image_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        image_count: int,
        limits: BudgetLimits,
        lease_token: UUID | None = None,
        resolution: str | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> ImageSubmitReservation:
        try:
            async with self._session_factory() as session, session.begin():
                await PointsLedgerRepository(session, tenant_id=self._tenant_id).lock_tenant_account()
                await self._lock_and_verify_lease(session, project_id, lease_token)
                await self._lock_shot_if_present(session, project_id, shot_id, shot_version_id)
                submit_repo = VideoProjectSubmitRepository(session)
                accepted = await submit_repo.find_accepted_attempt(
                    project_id, step_key, "image", shot_version_id=shot_version_id
                )
                if accepted is not None and accepted.external_task_id:
                    reserve_entry = await PointsLedgerRepository(
                        session, tenant_id=self._tenant_id
                    ).get_reserve_by_attempt(accepted.id)
                    return ImageSubmitReservation(
                        kind="resume",
                        attempt_id=accepted.id,
                        submission=ImageSubmission(
                            provider=accepted.provider,
                            model=accepted.model,
                            task_id=accepted.external_task_id,
                        ),
                        credits_reserved=(
                            int(reserve_entry.credits) if reserve_entry is not None else None
                        ),
                    )
                existing = await self._image_submitted_task(
                    session, project_id, step_key, shot_version_id=shot_version_id
                )
                if existing is not None:
                    return ImageSubmitReservation(kind="resume", submission=existing)
                if await self._step_has_unreconciled(
                    session, project_id, step_key, "image", shot_version_id=shot_version_id
                ):
                    raise JournalSubmitBlocked(
                        "IMAGE_SUBMIT_UNRECONCILED",
                        "A previous image submit may have reached the provider. "
                        "Reconcile the provider task before retrying.",
                    )
                usage = await self._usage_in_session(session, project_id)
                try:
                    assert_budget(limits, usage, images=image_count)
                except BudgetExceeded as exc:
                    raise JournalSubmitBlocked(exc.code, str(exc)) from exc
                attempt_id = uuid4()
                await submit_repo.add_attempt(
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation="image",
                    input_digest=input_digest,
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    shot_id=shot_id,
                    shot_version_id=shot_version_id,
                )
                reserved_credits = await self._reserve_ledger_in_session(
                    session,
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation="image",
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    units={"images": image_count},
                    resolution=resolution,
                    limits=limits,
                )
                event_payload: dict[str, Any] = {
                    "step": step_key,
                    "attempt_id": str(attempt_id),
                    "input_digest": input_digest,
                    "provider": provider,
                    "model": model,
                }
                if shot_version_id is not None:
                    event_payload["shot_id"] = str(shot_id)
                    event_payload["shot_version_id"] = str(shot_version_id)
                await VideoProjectRepository(session).append_event(
                    project_id,
                    _IMAGE_ATTEMPTED,
                    event_payload,
                )
                return ImageSubmitReservation(
                    kind="proceed",
                    attempt_id=attempt_id,
                    credits_reserved=reserved_credits,
                )
        except IntegrityError as exc:
            raise JournalSubmitBlocked(
                "IMAGE_SUBMIT_UNRECONCILED",
                "Another image submit attempt is already active or unreconciled for this step.",
            ) from exc

    async def reserve_tts_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        tts_characters: int,
        limits: BudgetLimits,
        lease_token: UUID | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> TtsSubmitReservation:
        try:
            async with self._session_factory() as session, session.begin():
                await PointsLedgerRepository(session, tenant_id=self._tenant_id).lock_tenant_account()
                await self._lock_and_verify_lease(session, project_id, lease_token)
                await self._lock_shot_if_present(session, project_id, shot_id, shot_version_id)
                completed = await self._tts_completed(
                    session,
                    project_id,
                    step_key,
                    input_digest,
                    shot_version_id=shot_version_id,
                )
                if completed is not None:
                    return TtsSubmitReservation(kind="cached", receipt=completed)
                if await self._step_has_unreconciled(
                    session,
                    project_id,
                    step_key,
                    "tts",
                    input_digest=input_digest,
                    shot_version_id=shot_version_id,
                ):
                    raise JournalSubmitBlocked(
                        "TTS_SUBMIT_UNRECONCILED",
                        "A previous TTS attempt with the same input may have been charged. "
                        "Reconcile it before retrying.",
                    )
                usage = await self._usage_in_session(session, project_id)
                try:
                    assert_budget(limits, usage, tts_characters=tts_characters)
                except BudgetExceeded as exc:
                    raise JournalSubmitBlocked(exc.code, str(exc)) from exc
                attempt_id = uuid4()
                await VideoProjectSubmitRepository(session).add_attempt(
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation="tts",
                    input_digest=input_digest,
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    shot_id=shot_id,
                    shot_version_id=shot_version_id,
                )
                reserved_credits = await self._reserve_ledger_in_session(
                    session,
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation="tts",
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    units={"characters": tts_characters},
                    resolution=None,
                    limits=limits,
                )
                event_payload: dict[str, Any] = {
                    "step": step_key,
                    "attempt_id": str(attempt_id),
                    "input_digest": input_digest,
                    "provider": provider,
                    "model": model,
                }
                if shot_version_id is not None:
                    event_payload["shot_id"] = str(shot_id)
                    event_payload["shot_version_id"] = str(shot_version_id)
                await VideoProjectRepository(session).append_event(
                    project_id,
                    _TTS_ATTEMPTED,
                    event_payload,
                )
                return TtsSubmitReservation(
                    kind="proceed",
                    attempt_id=attempt_id,
                    credits_reserved=reserved_credits,
                )
        except IntegrityError as exc:
            raise JournalSubmitBlocked(
                "TTS_SUBMIT_UNRECONCILED",
                "Another TTS submit attempt with the same input is already active or unreconciled.",
            ) from exc

    async def reserve_text_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        estimated_prompt_tokens: int,
        max_output_tokens: int,
        limits: BudgetLimits,
        lease_token: UUID | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> TextSubmitReservation:
        try:
            async with self._session_factory() as session, session.begin():
                await PointsLedgerRepository(session, tenant_id=self._tenant_id).lock_tenant_account()
                await self._lock_and_verify_lease(session, project_id, lease_token)
                await self._lock_shot_if_present(session, project_id, shot_id, shot_version_id)
                if await self._step_has_unreconciled(
                    session,
                    project_id,
                    step_key,
                    "text",
                    input_digest=input_digest,
                    shot_version_id=shot_version_id,
                ):
                    raise JournalSubmitBlocked(
                        "TEXT_SUBMIT_UNRECONCILED",
                        "A previous text LLM attempt with the same input has an unknown outcome. "
                        "Reconcile it before retrying.",
                    )
                usage = await self._usage_in_session(session, project_id)
                try:
                    assert_budget(limits, usage, submit=False, text_calls=1)
                except BudgetExceeded as exc:
                    raise JournalSubmitBlocked(exc.code, str(exc)) from exc
                attempt_id = uuid4()
                await VideoProjectSubmitRepository(session).add_attempt(
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation="text",
                    input_digest=input_digest,
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    shot_id=shot_id,
                    shot_version_id=shot_version_id,
                )
                await self._reserve_ledger_in_session(
                    session,
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation="text",
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    units={
                        "prompt_tokens": estimated_prompt_tokens,
                        "completion_tokens": max_output_tokens,
                    },
                    resolution=None,
                    limits=limits,
                )
                event_payload: dict[str, Any] = {
                    "step": step_key,
                    "attempt_id": str(attempt_id),
                    "input_digest": input_digest,
                    "provider": provider,
                    "model": model,
                }
                if shot_version_id is not None:
                    event_payload["shot_id"] = str(shot_id)
                    event_payload["shot_version_id"] = str(shot_version_id)
                await VideoProjectRepository(session).append_event(
                    project_id,
                    _TEXT_ATTEMPTED,
                    event_payload,
                )
                return TextSubmitReservation(kind="proceed", attempt_id=attempt_id)
        except IntegrityError as exc:
            raise JournalSubmitBlocked(
                "TEXT_SUBMIT_UNRECONCILED",
                "Another text LLM attempt with the same input is already active or unreconciled.",
            ) from exc

    async def reserve_b9_submit(
        self,
        project_id: UUID,
        step_key: str,
        *,
        operation: SubmitOperation,
        input_digest: str,
        idempotency_key: str,
        provider: str,
        model: str,
        units: dict[str, Any],
        limits: BudgetLimits,
        resolution: str | None = None,
        lease_token: UUID | None = None,
        shot_id: UUID | None = None,
        shot_version_id: UUID | None = None,
    ) -> B9SubmitReservation:
        """Reserve a B9 paid operation (avatar_video / lip_sync / dubbing_tts / translation).

        Uses the exact fixed lock order: tenant_points_accounts -> video_projects -> video_project_shots.
        Always checks unreconciled attempts and locks sell_price_card_version (defaulting to v3 for B9).
        """
        if operation not in {"avatar_video", "lip_sync", "dubbing_tts", "translation"}:
            raise ValueError(f"Unsupported B9 operation: {operation}")
        try:
            async with self._session_factory() as session, session.begin():
                await PointsLedgerRepository(session, tenant_id=self._tenant_id).lock_tenant_account()
                await self._lock_and_verify_lease(session, project_id, lease_token)
                await self._lock_shot_if_present(session, project_id, shot_id, shot_version_id)
                submit_repo = VideoProjectSubmitRepository(session)
                accepted = await submit_repo.find_accepted_attempt(
                    project_id, step_key, operation, shot_version_id=shot_version_id
                )
                if accepted is not None and accepted.external_task_id:
                    reserve_entry = await PointsLedgerRepository(
                        session, tenant_id=self._tenant_id
                    ).get_reserve_by_attempt(accepted.id)
                    return B9SubmitReservation(
                        kind="resume",
                        attempt_id=accepted.id,
                        external_task_id=accepted.external_task_id,
                        credits_reserved=(
                            int(reserve_entry.credits) if reserve_entry is not None else None
                        ),
                    )
                if await self._step_has_unreconciled(
                    session,
                    project_id,
                    step_key,
                    operation,
                    input_digest=input_digest,
                    shot_version_id=shot_version_id,
                ):
                    raise JournalSubmitBlocked(
                        f"{operation.upper()}_SUBMIT_UNRECONCILED",
                        f"A previous {operation} submit may have reached the provider. "
                        "Reconcile before retrying.",
                    )
                attempt_id = uuid4()
                await submit_repo.add_attempt(
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation=operation,
                    input_digest=input_digest,
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    shot_id=shot_id,
                    shot_version_id=shot_version_id,
                )
                reserved_credits = await self._reserve_ledger_in_session(
                    session,
                    attempt_id=attempt_id,
                    project_id=project_id,
                    step_key=step_key,
                    operation=operation,
                    idempotency_key=idempotency_key,
                    provider=provider,
                    model=model,
                    units=units,
                    resolution=resolution,
                    limits=limits,
                )
                event_payload: dict[str, Any] = {
                    "step": step_key,
                    "attempt_id": str(attempt_id),
                    "input_digest": input_digest,
                    "provider": provider,
                    "model": model,
                    "operation": operation,
                }
                if shot_version_id is not None:
                    event_payload["shot_id"] = str(shot_id)
                    event_payload["shot_version_id"] = str(shot_version_id)
                await VideoProjectRepository(session).append_event(
                    project_id,
                    _EVENT_BY_OP[operation],
                    event_payload,
                )
                return B9SubmitReservation(
                    kind="proceed",
                    attempt_id=attempt_id,
                    credits_reserved=reserved_credits,
                )
        except IntegrityError as exc:
            raise JournalSubmitBlocked(
                f"{operation.upper()}_SUBMIT_UNRECONCILED",
                f"Another {operation} submit attempt is already active or unreconciled.",
            ) from exc

    async def mark_submit_accepted(
        self,
        attempt_id: UUID,
        *,
        external_task_id: str | None = None,
    ) -> None:
        async with self._session_factory() as session, session.begin():
            await VideoProjectSubmitRepository(session).update_attempt(
                attempt_id,
                status="accepted",
                external_task_id=external_task_id,
            )

    async def mark_submit_rejected(
        self,
        attempt_id: UUID,
        *,
        project_id: UUID,
        step_key: str,
        operation: SubmitOperation,
        error_code: str,
        error_detail: str,
    ) -> int:
        """Pre-acceptance rejection (not_accepted): release credits AND refund submit counter."""
        async with self._session_factory() as session, session.begin():
            await VideoProjectSubmitRepository(session).update_attempt(
                attempt_id,
                status="rejected_not_charged",
                error_code=error_code,
                error_detail=error_detail,
            )
            released = await PointsLedgerService(
                session,
                tenant_id=self._tenant_id,
                registry=self._price_card_registry,
                price_card_version=self._price_card_version,
                sell_registry=self._sell_price_card_registry,
            ).release(
                reservation_id=attempt_id,
                outcome="rejected_not_accepted",
                reason_code=error_code,
            )
            await VideoProjectRepository(session).append_event(
                project_id,
                _SUBMIT_REJECTED,
                {
                    "step": step_key,
                    "operation": operation,
                    "attempt_id": str(attempt_id),
                    "error_code": error_code,
                    "charged": False,
                },
            )
            return int(released.credits) if released is not None else 0

    async def mark_submit_succeeded(
        self,
        attempt_id: UUID,
        *,
        actual_units: dict[str, Any] | None = None,
        resolution: str | None = None,
        usage_estimated: bool = False,
    ) -> dict[str, Any] | None:
        async with self._session_factory() as session, session.begin():
            settled = await PointsLedgerService(
                session,
                tenant_id=self._tenant_id,
                registry=self._price_card_registry,
                price_card_version=self._price_card_version,
                sell_registry=self._sell_price_card_registry,
            ).settle(
                reservation_id=attempt_id,
                actual_units=actual_units,
                resolution=resolution,
                outcome="succeeded",
                usage_estimated=usage_estimated,
            )
            if settled is None:
                return None
            # F-ACC-R1-003: close the submit attempt once ledger settlement commits so
            # trg_vpsv_terminal_no_open_attempt never blocks subsequent step/shot failures.
            await VideoProjectSubmitRepository(session).update_attempt(
                attempt_id,
                status="reconciled_charged",
            )
            _entry, quote = settled
            return quote.to_receipt_fields()

    async def mark_submit_failed_after_accept(
        self,
        attempt_id: UUID,
        *,
        error_code: str,
        error_detail: str,
        settle_instead_of_release: bool = False,
        actual_units: dict[str, Any] | None = None,
        usage_estimated: bool = False,
    ) -> dict[str, Any] | None:
        """Post-acceptance terminal failure: NEVER refunds paid_submits/text_calls.

        - Default (`settle_instead_of_release=False`): release reserved credits only.
        - `TTS_AUDIO_TOO_LONG` (`settle_instead_of_release=True`, Q2=A): settle real cost.
        """
        async with self._session_factory() as session, session.begin():
            await VideoProjectSubmitRepository(session).update_attempt(
                attempt_id,
                status="accepted",
                error_code=error_code,
                error_detail=error_detail,
            )
            ledger = PointsLedgerService(
                session,
                tenant_id=self._tenant_id,
                registry=self._price_card_registry,
                price_card_version=self._price_card_version,
                sell_registry=self._sell_price_card_registry,
            )
            if settle_instead_of_release:
                settled = await ledger.settle(
                    reservation_id=attempt_id,
                    actual_units=actual_units,
                    outcome="failed_charged",
                    reason_code=error_code,
                    usage_estimated=usage_estimated,
                )
                if settled is None:
                    return None
                entry, quote = settled
                await VideoProjectSubmitRepository(session).update_attempt(
                    attempt_id,
                    status="reconciled_charged",
                    error_code=error_code,
                    error_detail=error_detail,
                )
                # B4 / Q2: waive seller-side charge on TTS_AUDIO_TOO_LONG for sell-priced projects.
                if entry.pricing_kind == "sell" and error_code == "TTS_AUDIO_TOO_LONG":
                    await ledger.waive_single_reservation(
                        attempt_id,
                        reason_code="WAIVER_TTS_TOO_LONG",
                        metadata={"error_code": error_code},
                    )
                return quote.to_receipt_fields()
            released = await ledger.release(
                reservation_id=attempt_id,
                outcome="failed_after_accept",
                reason_code=error_code,
            )
            await VideoProjectSubmitRepository(session).update_attempt(
                attempt_id,
                status="rejected_not_charged",
                error_code=error_code,
                error_detail=error_detail,
            )
            if released is None:
                return None
            return {
                "price_card_version": released.price_card_version,
                "pricing_mode": released.pricing_mode,
                "cost_basis": "synthetic_price_card",
                "currency": "CNY",
                "credits": 0,
                "released_credits": released.credits,
                "estimated_cost": 0.0,
                "estimated_cost_cny": "0.000000",
                "cost_per_credit_cny": str(released.cost_per_credit_cny),
                "cost_cap_breach_post_hoc": False,
                "usage_estimated": False,
                "live_charge_applied": False,
            }

    async def mark_submit_unreconciled(
        self,
        attempt_id: UUID,
        *,
        error_code: str,
        error_detail: str,
    ) -> None:
        async with self._session_factory() as session, session.begin():
            await VideoProjectSubmitRepository(session).update_attempt(
                attempt_id,
                status="unreconciled",
                error_code=error_code,
                error_detail=error_detail,
            )

    async def _reserve_ledger_in_session(
        self,
        session: AsyncSession,
        *,
        attempt_id: UUID,
        project_id: UUID,
        step_key: str,
        operation: SubmitOperation,
        idempotency_key: str,
        provider: str,
        model: str,
        units: dict[str, Any],
        resolution: str | None,
        limits: BudgetLimits,
    ) -> int:
        ledger = PointsLedgerService(
            session,
            tenant_id=self._tenant_id,
            registry=self._price_card_registry,
            price_card_version=self._price_card_version,
        )
        summary = await ledger.repository.get_project_summary(project_id)
        project_credit_used = summary.credits_reserved_active + summary.credits_settled
        project_row = await VideoProjectRepository(
            session, tenant_id=self._tenant_id
        ).get(project_id)
        sell_version = project_row.sell_price_card_version if project_row is not None else None
        if not sell_version and operation in {"avatar_video", "lip_sync", "dubbing_tts", "translation"}:
            from app.settings import settings

            sell_version = settings.avatar_dubbing_sell_price_card_version
        try:
            # Scope ledger idempotency key per attempt so legitimate retries after
            # pre-acceptance rejection or confirm_not_charged get a fresh reserve entry,
            # while duplicate calls for the same attempt remain idempotent.
            ledger_idempotency_key = f"{idempotency_key}:{attempt_id}"[:128]
            if sell_version:
                brief = project_row.brief if project_row is not None else None
                aspect_ratio = (
                    brief["aspect_ratio"]
                    if isinstance(brief, dict)
                    and isinstance(brief.get("aspect_ratio"), str)
                    and brief["aspect_ratio"]
                    else "9:16"
                )
                sell_ledger = PointsLedgerService(
                    session,
                    tenant_id=self._tenant_id,
                    registry=self._price_card_registry,
                    price_card_version=self._price_card_version,
                    sell_registry=self._sell_price_card_registry,
                    sell_price_card_version=sell_version,
                )
                entry, _quote, _sq = await sell_ledger.reserve_sell(
                    reservation_id=attempt_id,
                    idempotency_key=ledger_idempotency_key,
                    scope_type="video_project",
                    operation=operation,
                    provider=provider,
                    model=model,
                    units=units,
                    resolution=resolution,
                    project_id=project_id,
                    step_key=step_key,
                    attempt_id=attempt_id,
                    project_credit_limit=limits.max_credits,
                    project_credit_used=project_credit_used,
                    lock_tenant=False,  # Already locked in fixed order before video_projects.
                    metadata={"submit_idempotency_key": idempotency_key},
                    aspect_ratio=aspect_ratio,
                )
            else:
                entry, _quote = await ledger.reserve(
                    reservation_id=attempt_id,
                    idempotency_key=ledger_idempotency_key,
                    scope_type="video_project",
                    operation=operation,
                    provider=provider,
                    model=model,
                    units=units,
                    resolution=resolution,
                    project_id=project_id,
                    step_key=step_key,
                    attempt_id=attempt_id,
                    project_credit_limit=limits.max_credits,
                    project_credit_used=project_credit_used,
                    lock_tenant=False,  # Already locked in fixed order before video_projects.
                    metadata={"submit_idempotency_key": idempotency_key},
                )
            return int(entry.credits)
        except (
            BudgetExceeded,
            CostCapExceeded,
            PriceCardModelUnpriced,
            LiveChargeLockedError,
            QuotaExceededError,
        ) as exc:
            raise JournalSubmitBlocked(exc.code, str(exc)) from exc
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code in {
                "INSUFFICIENT_CREDITS",
                "PRICE_SPEC_NOT_FOUND",
                "CREDITS_LEDGER_UNAVAILABLE",
                "LEDGER_RESERVE_UNKNOWN",
                "IDEMPOTENCY_CONFLICT",
            }:
                raise JournalSubmitBlocked(str(code), str(exc)) from exc
            raise

    async def _lock_and_verify_lease(
        self,
        session: AsyncSession,
        project_id: UUID,
        lease_token: UUID | None,
    ) -> None:
        exists, current_token = await VideoProjectRepository(session).get_lease_token_for_update(
            project_id
        )
        if not exists:
            raise JournalSubmitBlocked(
                "VIDEO_PROJECT_NOT_FOUND",
                f"Video project {project_id} does not exist.",
            )
        if lease_token is not None and current_token != lease_token:
            raise JournalSubmitBlocked(
                "EXECUTION_LEASE_LOST",
                "Execution lease is no longer held by this worker.",
            )

    async def _lock_shot_if_present(
        self,
        session: AsyncSession,
        project_id: UUID,
        shot_id: UUID | None,
        shot_version_id: UUID | None,
    ) -> None:
        if (shot_id is None) != (shot_version_id is None):
            raise JournalSubmitBlocked(
                "SHOT_BINDING_INVALID",
                "shot_id and shot_version_id must be provided together.",
            )
        if shot_id is None:
            return
        locked_id = await session.scalar(
            select(VideoProjectShotRecord.id)
            .where(
                VideoProjectShotRecord.id == shot_id,
                VideoProjectShotRecord.project_id == project_id,
            )
            .with_for_update()
        )
        if locked_id is None:
            raise JournalSubmitBlocked(
                "SHOT_NOT_FOUND",
                f"Shot {shot_id} does not exist for project {project_id}.",
            )

    async def _usage_in_session(
        self,
        session: AsyncSession,
        project_id: UUID,
    ) -> ProjectUsage:
        events = await VideoProjectRepository(session).list_budget_events(project_id)
        return usage_from_events((event.event_type, event.payload) for event in events)

    async def _step_has_unreconciled(
        self,
        session: AsyncSession,
        project_id: UUID,
        step_key: str,
        operation: SubmitOperation,
        *,
        input_digest: str | None = None,
        shot_version_id: UUID | None = None,
    ) -> bool:
        items = await find_unreconciled_items(session, project_id)
        for item in items:
            if item.operation != operation or item.step_key != step_key:
                continue
            if item.shot_version_id != shot_version_id:
                continue
            if (
                operation in {"tts", "text"}
                and input_digest is not None
                and item.input_digest is not None
                and item.input_digest != input_digest
            ):
                continue
            return True
        return False

    async def _video_submitted_task(
        self,
        session: AsyncSession,
        project_id: UUID,
        step_key: str,
        *,
        shot_version_id: UUID | None = None,
    ) -> VideoSubmission | None:
        tenant_id = resolve_session_tenant(session, self._tenant_id)
        conditions = [
            VideoProjectEventRecord.project_id == project_id,
            VideoProjectRecord.tenant_id == tenant_id,
            VideoProjectEventRecord.event_type == _SUBMITTED,
            VideoProjectEventRecord.payload["step"].astext == step_key,
        ]
        if shot_version_id is None:
            conditions.append(VideoProjectEventRecord.payload["shot_version_id"].astext.is_(None))
        else:
            conditions.append(
                VideoProjectEventRecord.payload["shot_version_id"].astext == str(shot_version_id)
            )
        payload = await session.scalar(
            select(VideoProjectEventRecord.payload)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectEventRecord.project_id,
            )
            .where(*conditions)
            .order_by(VideoProjectEventRecord.sequence.desc())
            .limit(1)
        )
        if not isinstance(payload, dict):
            return None
        provider = payload.get("provider")
        model = payload.get("model")
        task_id = payload.get("task_id")
        if (
            not isinstance(provider, str)
            or not provider
            or not isinstance(model, str)
            or not model
            or not isinstance(task_id, str)
            or not task_id
        ):
            return None
        return VideoSubmission(
            provider=provider,
            model=model,
            task_id=task_id,
            state=VideoTaskState.QUEUED,
        )

    async def _image_submitted_task(
        self,
        session: AsyncSession,
        project_id: UUID,
        step_key: str,
        *,
        shot_version_id: UUID | None = None,
    ) -> ImageSubmission | None:
        tenant_id = resolve_session_tenant(session, self._tenant_id)
        conditions = [
            VideoProjectEventRecord.project_id == project_id,
            VideoProjectRecord.tenant_id == tenant_id,
            VideoProjectEventRecord.event_type == _IMAGE_SUBMITTED,
            VideoProjectEventRecord.payload["step"].astext == step_key,
        ]
        if shot_version_id is None:
            conditions.append(VideoProjectEventRecord.payload["shot_version_id"].astext.is_(None))
        else:
            conditions.append(
                VideoProjectEventRecord.payload["shot_version_id"].astext == str(shot_version_id)
            )
        payload = await session.scalar(
            select(VideoProjectEventRecord.payload)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectEventRecord.project_id,
            )
            .where(*conditions)
            .order_by(VideoProjectEventRecord.sequence.desc())
            .limit(1)
        )
        if not isinstance(payload, dict):
            return None
        provider = payload.get("provider")
        model = payload.get("model")
        task_id = payload.get("task_id")
        if (
            not isinstance(provider, str)
            or not provider
            or not isinstance(model, str)
            or not model
            or not isinstance(task_id, str)
            or not task_id
        ):
            return None
        return ImageSubmission(
            provider=provider,
            model=model,
            task_id=task_id,
        )

    async def _tts_completed(
        self,
        session: AsyncSession,
        project_id: UUID,
        step_key: str,
        input_digest: str,
        *,
        shot_version_id: UUID | None = None,
    ) -> dict[str, Any] | None:
        tenant_id = resolve_session_tenant(session, self._tenant_id)
        conditions = [
            VideoProjectEventRecord.project_id == project_id,
            VideoProjectRecord.tenant_id == tenant_id,
            VideoProjectEventRecord.event_type == _TTS_COMPLETED,
            VideoProjectEventRecord.payload["step"].astext == step_key,
            VideoProjectEventRecord.payload["input_digest"].astext == input_digest,
        ]
        if shot_version_id is None:
            conditions.append(VideoProjectEventRecord.payload["shot_version_id"].astext.is_(None))
        else:
            conditions.append(
                VideoProjectEventRecord.payload["shot_version_id"].astext == str(shot_version_id)
            )
        payload = await session.scalar(
            select(VideoProjectEventRecord.payload)
            .join(
                VideoProjectRecord,
                VideoProjectRecord.id == VideoProjectEventRecord.project_id,
            )
            .where(*conditions)
            .order_by(VideoProjectEventRecord.sequence.desc())
            .limit(1)
        )
        return payload if isinstance(payload, dict) else None

    async def _append(self, project_id: UUID, event_type: str, payload: dict[str, Any]) -> None:
        async with self._session_factory() as session, session.begin():
            await VideoProjectRepository(session, tenant_id=self._tenant_id).append_event(
                project_id, event_type, payload
            )
