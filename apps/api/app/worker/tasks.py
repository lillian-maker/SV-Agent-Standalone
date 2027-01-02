import asyncio
import inspect
import json
import logging
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import httpx
import redis
from celery.exceptions import SoftTimeLimitExceeded  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.adapters.connectors.import_errors import import_error_detail_for_code
from app.adapters.connectors.schema_org import (
    ProductDataMissing,
    SchemaOrgProductConnector,
    SourceContentTypeUnsupported,
    SourceFetchTimeout,
    SourceHttpError,
    SourceTooLarge,
    SourceUnavailable,
)
from app.adapters.connectors.ssrf import SourceFetchBlocked, SourceTooManyRedirects
from app.adapters.db.models import JobRecord, ProductSourceRecord
from app.adapters.db.repositories import (
    ImportAttemptRepository,
    JobRepository,
    ProductRepository,
)
from app.adapters.db.tenant_guard import (
    SYSTEM_QUERY_EXECUTION_OPTION,
    bind_session_tenant,
    get_active_tenant_id,
    tenant_scope,
)
from app.adapters.db.video_project_models import VideoProjectRecord
from app.adapters.db.video_project_outbox_repository import WorkerDeadLetterRepository
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.viral_replication_models import ViralReplicationJobRecord
from app.adapters.media.ffmpeg_assembler import FfmpegMediaAssembler
from app.adapters.media.ffmpeg_frames import FfmpegFrameExtractor
from app.adapters.media.ffmpeg_quality import FfmpegQualityProbe
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.adapters.media.http_intake import HttpMediaIntake
from app.adapters.providers.deterministic import DeterministicScriptProvider
from app.adapters.providers.fallback import FallbackScriptProvider
from app.adapters.providers.fallback_text import FallbackTextProvider
from app.adapters.providers.fallback_video import FallbackVideoProvider
from app.adapters.providers.openai_compatible import OpenAICompatibleScriptProvider
from app.adapters.providers.tencent_mps_tts import TencentMpsTtsProvider
from app.adapters.providers.tencent_vod_aigc_image import (
    TencentVodAigcImageProvider,
)
from app.adapters.providers.tokenhub_text import TokenHubTextProvider
from app.adapters.providers.tokenhub_video import TokenHubVideoProvider
from app.adapters.storage.object_store import build_object_store
from app.application.generations import GenerationWorker
from app.application.outbox import TASK_NAME_BY_JOB_TYPE, VIDEO_PROJECT_TASK_NAME
from app.application.paid_calls_guard import ensure_paid_calls_enabled
from app.application.platform_credentials import (
    PLATFORM_CREDENTIALS_DISABLED_CODE,
    PlatformManagedCredentialsDisabledError,
)
from app.application.provider_credential_factory import build_provider_credential_service
from app.application.provider_credentials import ProviderCredentialService
from app.application.script_ledger_provider import LedgerGuardedScriptProvider
from app.application.video_project_executor import VideoProjectStepExecutor
from app.application.video_project_facts import (
    load_pending_product_confirmed_bundle,
    verify_bound_facts_for_update,
)
from app.application.video_project_journal import DbVideoProjectStepJournal
from app.application.video_projects import StepBlocked, VideoProjectWorker
from app.domain.common.canonical import canonical_digest
from app.domain.jobs.entities import TERMINAL_STATES, JobState, JobType
from app.domain.products.entities import ProductFact, ProductSnapshot
from app.domain.providers.credentials import ProviderKey
from app.domain.providers.errors import (
    CredentialEncryptionUnavailable,
    ProviderCredentialInvalid,
)
from app.domain.providers.model_routes import (
    effective_candidate_model,
    effective_candidate_thinking,
    model_route,
)
from app.domain.sage_contracts.error_codes import (
    GENERIC_ASSEMBLY_USER_MESSAGE,
    seller_user_message,
)
from app.domain.video.contracts import video_route
from app.domain.video.projects import VideoProjectStatus, VideoStepStatus
from app.observability.logging import redact_text
from app.ports.product_connector import ProductConnector
from app.settings import settings
from app.worker.celery_app import celery_app


class ProductImportWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        connector: ProductConnector,
    ) -> None:
        self.session_factory = session_factory
        self.connector = connector

    async def run(self, job_id: UUID, *, allow_retry: bool = False) -> UUID | None:
        source_id, source_url, should_execute, attempt_token = await self._start(
            job_id, allow_retry=allow_retry
        )
        if not should_execute:
            return source_id
        assert source_url is not None
        assert attempt_token is not None
        try:
            parsed = await self.connector.fetch(source_url)
            response_digest = canonical_digest(parsed.raw_payload)
            if not await self._mark_parsing(
                job_id,
                attempt_token=attempt_token,
                response_digest=response_digest,
                resolution_digest=parsed.resolution_digest,
            ):
                return None
            async with self.session_factory() as session, session.begin():
                jobs = JobRepository(session)
                job = await jobs.get(job_id, for_update=True)
                if job is None or job.result_id is None:
                    raise LookupError(str(job_id))
                if job.attempt_count != attempt_token or job.state is not JobState.PARSING:
                    return job.result_id if job.state is JobState.SUCCEEDED else None
                source = await session.scalar(
                    select(ProductSourceRecord)
                    .where(ProductSourceRecord.id == job.result_id)
                    .with_for_update()
                )
                if source is None:
                    raise LookupError(str(job.result_id))
                source.raw_payload = parsed.raw_payload
                source.content_digest = canonical_digest(parsed.raw_payload)
                source.parse_status = "succeeded"
                source.error_code = None
                source.retrieved_at = datetime.now(UTC)
                snapshot = ProductSnapshot.create(
                    source_id=source.id,
                    title=parsed.title,
                    description=parsed.description,
                    category_path=parsed.category_path,
                    images=parsed.images,
                    price_amount=parsed.price_amount,
                    price_currency=parsed.price_currency,
                )
                products = ProductRepository(session)
                await products.add_snapshot(snapshot)
                for fact in self._proposed_facts(snapshot, parsed.description):
                    await products.add_fact(fact)
                await jobs.save(job.transition_to(JobState.SUCCEEDED))
                await ImportAttemptRepository(session).append(
                    job_id=job.id,
                    source_id=source.id,
                    attempt_token=attempt_token,
                    stage="succeeded",
                    source_url_digest=job.input_digest,
                    resolution_digest=parsed.resolution_digest,
                    response_digest=response_digest,
                    snapshot_id=snapshot.id,
                )
                return source.id
        except (SQLAlchemyError, OSError):
            raise
        except (
            SourceFetchBlocked,
            SourceTooManyRedirects,
            SourceFetchTimeout,
            SourceHttpError,
            SourceTooLarge,
            SourceUnavailable,
            SourceContentTypeUnsupported,
            ProductDataMissing,
        ) as exc:
            await self._mark_failed(job_id, exc.code, attempt_token=attempt_token)
            return None
        except Exception:
            await self._mark_failed(job_id, "PRODUCT_IMPORT_FAILED", attempt_token=attempt_token)
            raise

    async def _start(
        self, job_id: UUID, *, allow_retry: bool
    ) -> tuple[UUID | None, str | None, bool, int | None]:
        async with self.session_factory() as session, session.begin():
            jobs = JobRepository(session)
            job = await jobs.get(job_id, for_update=True)
            if job is None or job.job_type is not JobType.PRODUCT_IMPORT or job.result_id is None:
                raise LookupError(str(job_id))
            source = await session.get(ProductSourceRecord, job.result_id)
            if source is None:
                raise LookupError(str(job.result_id))
            if job.state in TERMINAL_STATES:
                return source.id, None, False, None
            if job.state is JobState.QUEUED:
                job = job.transition_to(JobState.FETCHING)
                await jobs.save(job)
            elif allow_retry:
                job = job.register_retry()
                await jobs.save(job)
            else:
                return None, None, False, None
            await ImportAttemptRepository(session).append(
                job_id=job.id,
                source_id=source.id,
                attempt_token=job.attempt_count,
                stage="started",
                source_url_digest=job.input_digest,
            )
            return source.id, source.source_url, True, job.attempt_count

    async def _mark_parsing(
        self,
        job_id: UUID,
        *,
        attempt_token: int,
        response_digest: str,
        resolution_digest: str | None,
    ) -> bool:
        async with self.session_factory() as session, session.begin():
            jobs = JobRepository(session)
            job = await jobs.get(job_id, for_update=True)
            if job is None or job.attempt_count != attempt_token:
                return False
            if job.state is JobState.FETCHING:
                await jobs.save(job.transition_to(JobState.PARSING))
                if job.result_id is None:
                    raise LookupError(str(job_id))
                await ImportAttemptRepository(session).append(
                    job_id=job.id,
                    source_id=job.result_id,
                    attempt_token=attempt_token,
                    stage="parsed",
                    source_url_digest=job.input_digest,
                    resolution_digest=resolution_digest,
                    response_digest=response_digest,
                )
                return True
            return job.state is JobState.PARSING

    async def _mark_failed(self, job_id: UUID, code: str, *, attempt_token: int) -> None:
        async with self.session_factory() as session, session.begin():
            jobs = JobRepository(session)
            job = await jobs.get(job_id, for_update=True)
            if job is None or job.state in TERMINAL_STATES or job.attempt_count != attempt_token:
                return
            if job.result_id is not None:
                source = await session.get(ProductSourceRecord, job.result_id)
                if source is not None:
                    source.parse_status = "failed"
                    source.error_code = code
            await jobs.save(
                job.transition_to(
                    JobState.FAILED,
                    error_code=code,
                    error_detail=import_error_detail_for_code(code),
                )
            )
            if job.result_id is not None:
                await ImportAttemptRepository(session).append(
                    job_id=job.id,
                    source_id=job.result_id,
                    attempt_token=attempt_token,
                    stage="failed",
                    source_url_digest=job.input_digest,
                    error_code=code,
                )

    @staticmethod
    def _proposed_facts(snapshot: ProductSnapshot, description: str) -> list[ProductFact]:
        facts: list[ProductFact] = []
        if description:
            facts.append(
                ProductFact.create(
                    snapshot_id=snapshot.id,
                    claim_type="description",
                    claim=description,
                    value={"description": description},
                    evidence_kind="source_field",
                    evidence_locator="description",
                    evidence_excerpt=description[:1000],
                    confidence=Decimal(1),
                )
            )
        if snapshot.price_amount is not None and snapshot.price_currency is not None:
            price_claim = f"Listed price: {snapshot.price_amount} {snapshot.price_currency}"
            facts.append(
                ProductFact.create(
                    snapshot_id=snapshot.id,
                    claim_type="price",
                    claim=price_claim,
                    value={
                        "amount": str(snapshot.price_amount),
                        "currency": snapshot.price_currency,
                    },
                    evidence_kind="source_field",
                    evidence_locator="offers.price",
                    evidence_excerpt=price_claim,
                    confidence=Decimal(1),
                )
            )
        return facts


async def _script_provider_chain(
    factory: async_sessionmaker[AsyncSession],
    client: httpx.AsyncClient,
) -> tuple[list[OpenAICompatibleScriptProvider], list[str]]:
    route = model_route("script.generate")
    async with factory() as config_session:
        resolved = await build_provider_credential_service(config_session).resolve_route(route)
    providers = []
    labels = []
    for candidate, credential in resolved:
        model = effective_candidate_model(candidate, credential)
        providers.append(
            OpenAICompatibleScriptProvider(
                client=client,
                base_url=credential.base_url,
                model=model,
                api_key=credential.api_key,
                json_mode=candidate.json_mode.value,
                max_tokens=candidate.max_tokens,
                temperature=candidate.temperature,
                thinking=effective_candidate_thinking(candidate, model),
            )
        )
        labels.append(f"{candidate.provider_key.value}/{model}")
    return providers, labels


async def _run_generation(job_id: UUID, *, allow_retry: bool = False) -> str | None:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        if settings.script_provider == "openai_compatible":
            try:
                await ensure_paid_calls_enabled("text")
            except StepBlocked as exc:
                LOGGER.warning(
                    "script generation blocked before provider",
                    extra={
                        "event": "script_generation_blocked",
                        "job_id": str(job_id),
                        "error_code": exc.code,
                        "raw_error": redact_text(str(exc))[:1000],
                    },
                )
                await GenerationWorker(
                    factory, DeterministicScriptProvider()
                ).fail_before_provider(
                    job_id,
                    code=exc.code,
                    detail=seller_user_message(exc.code),
                    allow_retry=allow_retry,
                )
                return None
            async with httpx.AsyncClient(
                trust_env=False,
                timeout=httpx.Timeout(120, connect=10),
            ) as client:
                try:
                    providers, labels = await _script_provider_chain(factory, client)
                except CREDENTIAL_RESOLUTION_ERRORS as exc:
                    error_code = (
                        PLATFORM_CREDENTIALS_DISABLED_CODE
                        if isinstance(exc, PlatformManagedCredentialsDisabledError)
                        else CREDENTIAL_RESOLUTION_ERROR_CODE
                    )
                    LOGGER.warning(
                        "script provider credential resolution failed",
                        extra={
                            "event": "script_credential_resolution_failed",
                            "job_id": str(job_id),
                            "error_code": error_code,
                            "raw_error": redact_text(str(exc))[:1000],
                        },
                    )
                    await GenerationWorker(
                        factory, DeterministicScriptProvider()
                    ).fail_before_provider(
                        job_id,
                        code=error_code,
                        detail=seller_user_message(error_code),
                        allow_retry=allow_retry,
                    )
                    return None
                if not providers:
                    await GenerationWorker(
                        factory, DeterministicScriptProvider()
                    ).fail_before_provider(
                        job_id,
                        code="PROVIDER_MISCONFIGURED",
                        detail="No script provider route has a configured API key.",
                        allow_retry=allow_retry,
                    )
                    return None
                studio_project_id: UUID | None = None
                studio_sell_card_version: str | None = None
                async with factory() as meta_session:
                    from app.adapters.db.models import JobRecord, ScriptGenerationRecord

                    meta_job = await meta_session.get(JobRecord, job_id)
                    if meta_job is not None and meta_job.result_id is not None:
                        meta_gen = await meta_session.get(
                            ScriptGenerationRecord, meta_job.result_id
                        )
                        if meta_gen is not None and isinstance(meta_gen.configuration, dict):
                            studio_cfg = meta_gen.configuration.get("studio")
                            if isinstance(studio_cfg, dict):
                                raw_pid = studio_cfg.get("project_id")
                                if isinstance(raw_pid, str) and raw_pid.strip():
                                    studio_project_id = UUID(raw_pid.strip())
                                raw_ver = studio_cfg.get("sell_price_card_version")
                                if isinstance(raw_ver, str) and raw_ver.strip():
                                    studio_sell_card_version = raw_ver.strip()
                provider = FallbackScriptProvider(providers, labels=labels)
                guarded_provider = LedgerGuardedScriptProvider(
                    session_factory=factory,
                    job_id=job_id,
                    provider=provider,
                    model=labels[0].split("/", 1)[-1] if labels else "gpt-5.5",
                    provider_label="openai_compatible",
                    project_id=studio_project_id,
                    sell_price_card_version=studio_sell_card_version,
                )
                result = await GenerationWorker(factory, guarded_provider).run(
                    job_id, allow_retry=allow_retry
                )
        else:
            result = await GenerationWorker(factory, DeterministicScriptProvider()).run(
                job_id, allow_retry=allow_retry
            )
        return str(result) if result is not None else None
    finally:
        await engine.dispose()


async def _run_import(job_id: UUID, *, allow_retry: bool = False) -> str | None:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with httpx.AsyncClient(
            trust_env=False,
            timeout=httpx.Timeout(15, connect=5),
        ) as client:
            result = await ProductImportWorker(factory, SchemaOrgProductConnector(client)).run(
                job_id, allow_retry=allow_retry
            )
        return str(result) if result is not None else None
    finally:
        await engine.dispose()


LOGGER = logging.getLogger(__name__)
DEAD_LETTER_REDIS_KEY = "rem:celery:dead_letter"
TRANSIENT_INFRASTRUCTURE_ERRORS = (SQLAlchemyError, OSError)

# Credential resolution raises outside the transient-retry tuple; without an
# explicit catch the Celery task would crash-loop on redelivery (acks are
# disabled on failure) and the Job/step would never reach a terminal state.
CREDENTIAL_RESOLUTION_ERRORS = (
    CredentialEncryptionUnavailable,
    ProviderCredentialInvalid,
    PlatformManagedCredentialsDisabledError,
)
CREDENTIAL_RESOLUTION_ERROR_CODE = "PROVIDER_MISCONFIGURED"


def _is_retry_or_redelivery(task: object) -> bool:
    request = getattr(task, "request", None)
    delivery_info = getattr(request, "delivery_info", None) or {}
    retries = int(getattr(request, "retries", 0) or 0)
    return bool(delivery_info.get("redelivered")) or retries > 0


def _dead_letter_to_redis_fallback(payload: dict[str, object]) -> None:
    try:
        client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
        try:
            client.lpush(DEAD_LETTER_REDIS_KEY, json.dumps(payload))
        finally:
            client.close()
    except Exception:
        LOGGER.critical(
            "dead letter Redis fallback failed",
            extra={"event": "worker_dead_letter_fallback_failed", **payload},
            exc_info=True,
        )


async def _dead_letter_and_fail(
    *,
    task_name: str,
    entity_type: Literal["job", "video_project", "viral_replication_job"],
    entity_id: UUID,
    celery_task_id: str | None,
    retries: int,
    error_code: str,
    error_detail: str,
    shot_version_id: UUID | None = None,
) -> None:
    safe_detail = error_detail[:4000]
    fallback_payload: dict[str, object] = {
        "task_name": task_name,
        "entity_type": entity_type,
        "entity_id": str(entity_id),
        "celery_task_id": celery_task_id,
        "retries": retries,
        "error_code": error_code,
        "error_detail": safe_detail,
        "dead_lettered_at": datetime.now(UTC).isoformat(),
    }
    if shot_version_id is not None:
        fallback_payload["shot_version_id"] = str(shot_version_id)
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            dl_payload: dict[str, object] = {"celery_task_id": celery_task_id}
            if shot_version_id is not None:
                dl_payload["shot_version_id"] = str(shot_version_id)
            await WorkerDeadLetterRepository(session).record(
                task_name=task_name,
                entity_type=entity_type,
                entity_id=entity_id,
                celery_task_id=celery_task_id,
                retries=retries,
                error_code=error_code,
                error_detail=safe_detail,
                payload=dl_payload,
            )
            if entity_type == "job":
                jobs = JobRepository(session)
                job = await jobs.get(entity_id, for_update=True)
                if job is not None and job.state not in TERMINAL_STATES:
                    await jobs.save(
                        job.transition_to(
                            JobState.FAILED,
                            error_code=error_code,
                            error_detail=safe_detail[:500],
                        )
                    )
                    await jobs.append_event(
                        job,
                        event_type="worker_dead_lettered",
                        error_code=error_code,
                        error_detail=safe_detail[:500],
                    )
            elif entity_type == "viral_replication_job":
                vr_job = await session.scalar(
                    select(ViralReplicationJobRecord)
                    .where(ViralReplicationJobRecord.id == entity_id)
                    .with_for_update()
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
                if vr_job is not None and vr_job.status in {"decomposing", "adapting"}:
                    vr_job.status = "reconciling"
                    vr_job.error_code = error_code
                    vr_job.error_detail = safe_detail[:500]
                    vr_job.updated_at = datetime.now(UTC)
                    await session.flush()
            elif shot_version_id is not None:
                from app.application.outbox import dead_letter_shot_version

                active_tid = get_active_tenant_id()
                if active_tid is not None:
                    await dead_letter_shot_version(
                        session,
                        tenant_id=active_tid,
                        project_id=entity_id,
                        shot_version_id=shot_version_id,
                        error_code=error_code,
                        error_detail=safe_detail,
                    )
            else:
                projects = VideoProjectRepository(session)
                project = await projects.get_for_update(entity_id)
                if (
                    project is not None
                    and project.status is VideoProjectStatus.RUNNING
                    and project.current_step is not None
                    and project.current_step.status is VideoStepStatus.RUNNING
                ):
                    step_key = project.current_step.key.value
                    failed = project.fail_current_step(
                        error_code=error_code,
                        error_message=safe_detail[:500],
                    )
                    await projects.save(failed)
                    await projects.append_event(
                        entity_id,
                        "video.project.step_dead_lettered",
                        {
                            "step": step_key,
                            "error_code": error_code,
                            "retries": retries,
                            "celery_task_id": celery_task_id,
                        },
                    )
    except (SQLAlchemyError, OSError):
        LOGGER.critical(
            "dead letter DB write failed; falling back to Redis list",
            extra={"event": "worker_dead_letter_db_failed", **fallback_payload},
            exc_info=True,
        )
        _dead_letter_to_redis_fallback(fallback_payload)
    finally:
        await engine.dispose()


async def _validate_worker_entity_tenant(
    *,
    entity_type: Literal["job", "video_project", "viral_replication_job"],
    entity_id: UUID,
    expected_tenant_id: UUID,
) -> tuple[bool, UUID | None]:
    """Verify task tenant_id matches the persisted entity owner before execution."""
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            if entity_type == "job":
                owner = await session.scalar(
                    select(JobRecord.tenant_id)
                    .where(JobRecord.id == entity_id)
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
            elif entity_type == "viral_replication_job":
                owner = await session.scalar(
                    select(ViralReplicationJobRecord.tenant_id)
                    .where(ViralReplicationJobRecord.id == entity_id)
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
            else:
                owner = await session.scalar(
                    select(VideoProjectRecord.tenant_id)
                    .where(VideoProjectRecord.id == entity_id)
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
        if owner is None:
            return True, None
        return owner == expected_tenant_id, owner
    finally:
        await engine.dispose()


async def _record_tenant_mismatch_dead_letter(
    *,
    task_name: str,
    entity_type: Literal["job", "video_project", "viral_replication_job"],
    entity_id: UUID,
    owner_tenant_id: UUID,
    presented_tenant_id: UUID,
    celery_task_id: str | None,
    retries: int,
) -> None:
    """Append an audit dead-letter under the true owner without advancing state."""
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            bind_session_tenant(session, owner_tenant_id)
            await WorkerDeadLetterRepository(session, tenant_id=owner_tenant_id).record(
                task_name=task_name,
                entity_type=entity_type,
                entity_id=entity_id,
                celery_task_id=celery_task_id,
                retries=retries,
                error_code="TENANT_CONTEXT_MISMATCH",
                error_detail=(
                    f"Task tenant {presented_tenant_id} does not match "
                    f"persisted owner tenant {owner_tenant_id}."
                ),
                payload={
                    "celery_task_id": celery_task_id,
                    "presented_tenant_id": str(presented_tenant_id),
                },
            )
    except (SQLAlchemyError, OSError):
        LOGGER.exception(
            "failed to record TENANT_CONTEXT_MISMATCH dead letter",
            extra={
                "event": "worker_tenant_mismatch_dead_letter_failed",
                "task_name": task_name,
                "entity_type": entity_type,
                "entity_id": str(entity_id),
            },
        )
    finally:
        await engine.dispose()


def _execute_bounded_task(
    task: object,
    *,
    task_name: str,
    entity_type: Literal["job", "video_project", "viral_replication_job"],
    entity_id: UUID,
    tenant_id: str | None,
    runner: Callable[[], Coroutine[Any, Any, str | None]],
    shot_version_id: UUID | None = None,
) -> str | None:
    request = getattr(task, "request", None)
    retries = int(getattr(request, "retries", 0) or 0)
    celery_task_id = getattr(request, "id", None)
    max_retries = getattr(task, "max_retries", settings.celery_task_max_retries)
    timeout_code = "STEP_EXECUTION_TIMEOUT" if entity_type == "video_project" else "TASK_EXECUTION_TIMEOUT"
    exhausted_code = "STEP_RETRY_EXHAUSTED" if entity_type == "video_project" else "TASK_RETRY_EXHAUSTED"
    failed_code = "STEP_EXECUTION_FAILED" if entity_type == "video_project" else "TASK_EXECUTION_FAILED"

    if tenant_id is None or not str(tenant_id).strip():
        LOGGER.error(
            "worker task rejected: missing tenant_id",
            extra={
                "event": "worker_tenant_context_rejected",
                "error_code": "ACCOUNT_CONTEXT_REQUIRED",
                "task_name": task_name,
                "entity_type": entity_type,
                "entity_id": str(entity_id),
                "celery_task_id": celery_task_id,
            },
        )
        return None
    try:
        parsed_tenant_id = UUID(str(tenant_id).strip())
    except ValueError:
        LOGGER.error(
            "worker task rejected: invalid tenant_id",
            extra={
                "event": "worker_tenant_context_rejected",
                "error_code": "ACCOUNT_CONTEXT_REQUIRED",
                "task_name": task_name,
                "entity_type": entity_type,
                "entity_id": str(entity_id),
                "celery_task_id": celery_task_id,
            },
        )
        return None

    with tenant_scope(None):
        try:
            tenant_ok, owner_tenant_id = asyncio.run(
                _validate_worker_entity_tenant(
                    entity_type=entity_type,
                    entity_id=entity_id,
                    expected_tenant_id=parsed_tenant_id,
                )
            )
        except TRANSIENT_INFRASTRUCTURE_ERRORS:
            if max_retries is not None and retries >= int(max_retries):
                LOGGER.exception(
                    "worker task exhausted retries during tenant verification; dead-lettering",
                    extra={
                        "event": "worker_task_retry_exhausted",
                        "task_name": task_name,
                        "entity_type": entity_type,
                        "entity_id": str(entity_id),
                        "celery_task_id": celery_task_id,
                        "retries": retries,
                        "error_code": exhausted_code,
                    },
                )
                return None
            raise
        except Exception:
            LOGGER.exception(
                "worker task failed tenant ownership verification",
                extra={
                    "event": "worker_tenant_check_failed",
                    "task_name": task_name,
                    "entity_type": entity_type,
                    "entity_id": str(entity_id),
                },
            )
            return None
        if not tenant_ok and owner_tenant_id is not None:
            LOGGER.error(
                "worker task rejected: tenant mismatch",
                extra={
                    "event": "worker_tenant_context_rejected",
                    "error_code": "TENANT_CONTEXT_MISMATCH",
                    "task_name": task_name,
                    "entity_type": entity_type,
                    "entity_id": str(entity_id),
                    "presented_tenant_id": str(parsed_tenant_id),
                    "owner_tenant_id": str(owner_tenant_id),
                    "celery_task_id": celery_task_id,
                },
            )
            asyncio.run(
                _record_tenant_mismatch_dead_letter(
                    task_name=task_name,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    owner_tenant_id=owner_tenant_id,
                    presented_tenant_id=parsed_tenant_id,
                    celery_task_id=celery_task_id,
                    retries=retries,
                )
            )
            return None

    with tenant_scope(parsed_tenant_id):
        try:
            return asyncio.run(runner())
        except SoftTimeLimitExceeded:
            LOGGER.error(
                "worker task hit soft time limit; dead-lettering without retry",
                extra={
                    "event": "worker_task_timeout",
                    "task_name": task_name,
                    "entity_type": entity_type,
                    "entity_id": str(entity_id),
                    "celery_task_id": celery_task_id,
                    "retries": retries,
                    "error_code": timeout_code,
                },
            )
            asyncio.run(
                _dead_letter_and_fail(
                    task_name=task_name,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    celery_task_id=celery_task_id,
                    retries=retries,
                    error_code=timeout_code,
                    error_detail="Task exceeded soft time limit.",
                    shot_version_id=shot_version_id,
                )
            )
            return None
        except TRANSIENT_INFRASTRUCTURE_ERRORS as exc:
            if max_retries is not None and retries >= int(max_retries):
                LOGGER.exception(
                    "worker task exhausted retries; dead-lettering",
                    extra={
                        "event": "worker_task_retry_exhausted",
                        "task_name": task_name,
                        "entity_type": entity_type,
                        "entity_id": str(entity_id),
                        "celery_task_id": celery_task_id,
                        "retries": retries,
                        "error_code": exhausted_code,
                    },
                )
                asyncio.run(
                    _dead_letter_and_fail(
                        task_name=task_name,
                        entity_type=entity_type,
                        entity_id=entity_id,
                        celery_task_id=celery_task_id,
                        retries=retries,
                        error_code=exhausted_code,
                        error_detail=(
                            type(exc).__name__
                            if entity_type == "viral_replication_job"
                            else f"{type(exc).__name__}: {exc}"
                        ),
                        shot_version_id=shot_version_id,
                    )
                )
                return None
            raise
        except Exception as exc:
            LOGGER.exception(
                "worker task hit non-retryable failure; dead-lettering",
                extra={
                    "event": "worker_task_dead_lettered",
                    "task_name": task_name,
                    "entity_type": entity_type,
                    "entity_id": str(entity_id),
                    "celery_task_id": celery_task_id,
                    "retries": retries,
                    "error_code": failed_code,
                },
            )
            asyncio.run(
                _dead_letter_and_fail(
                    task_name=task_name,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    celery_task_id=celery_task_id,
                    retries=retries,
                    error_code=failed_code,
                    error_detail=(
                        type(exc).__name__
                        if entity_type == "viral_replication_job"
                        else f"{type(exc).__name__}: {exc}"
                    ),
                    shot_version_id=shot_version_id,
                )
            )
            return None


def _invoke_delay(
    dispatch: Callable[..., Any],
    entity_id: UUID,
    tenant_id: UUID,
) -> None:
    """Invoke Celery .delay(entity_id, tenant_id); keep 1-arg legacy test stubs working."""
    try:
        params = list(inspect.signature(dispatch).parameters.values())
    except (TypeError, ValueError):
        dispatch(str(entity_id), str(tenant_id))
        return
    accepts_var_pos = any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in params)
    positional_count = sum(
        1
        for p in params
        if p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    )
    if accepts_var_pos or positional_count >= 2:
        dispatch(str(entity_id), str(tenant_id))
    else:
        dispatch(str(entity_id))


def dispatch_job(task_name: str, job_id: UUID, tenant_id: UUID) -> None:
    if task_name == TASK_NAME_BY_JOB_TYPE[JobType.SCRIPT_GENERATION]:
        dispatch = generate_script.delay
    elif task_name == TASK_NAME_BY_JOB_TYPE[JobType.PRODUCT_IMPORT]:
        dispatch = import_product.delay
    else:
        raise ValueError(f"unsupported outbox task {task_name}")
    try:
        _invoke_delay(dispatch, job_id, tenant_id)
    except Exception as exc:
        raise OSError("Celery broker did not accept the task") from exc


def dispatch_video_project_step(
    task_name: str,
    project_id: UUID,
    tenant_id: UUID,
    *,
    shot_version_id: UUID | None = None,
    queue_name: str | None = None,
) -> None:
    if task_name != VIDEO_PROJECT_TASK_NAME:
        raise ValueError(f"unsupported video project outbox task {task_name}")
    try:
        if queue_name is not None:
            args = (
                (str(project_id), str(tenant_id), str(shot_version_id))
                if shot_version_id is not None
                else (str(project_id), str(tenant_id))
            )
            run_video_project_step.apply_async(args=args, queue=queue_name)
        elif shot_version_id is not None:
            run_video_project_step.delay(
                str(project_id), str(tenant_id), str(shot_version_id)
            )
        else:
            _invoke_delay(run_video_project_step.delay, project_id, tenant_id)
    except Exception as exc:
        raise OSError("Celery broker did not accept the task") from exc


def dispatch_viral_replication_task(task_name: str, job_id: UUID, tenant_id: UUID) -> None:
    if task_name == "app.worker.tasks.run_viral_replication_decompose":
        dispatch = run_viral_replication_decompose.delay
    elif task_name == "app.worker.tasks.run_viral_replication_adapt":
        dispatch = run_viral_replication_adapt.delay
    else:
        raise ValueError(f"unsupported viral replication outbox task {task_name}")
    try:
        _invoke_delay(dispatch, job_id, tenant_id)
    except Exception as exc:
        raise OSError("Celery broker did not accept the task") from exc


@celery_app.task(
    bind=True,
    name="app.worker.tasks.generate_script",
    autoretry_for=TRANSIENT_INFRASTRUCTURE_ERRORS,
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
    max_retries=settings.celery_task_max_retries,
    soft_time_limit=settings.celery_script_soft_time_limit,
    time_limit=settings.celery_script_time_limit,
)
def generate_script(task: object, job_id: str, tenant_id: str | None = None) -> str | None:
    parsed_id = UUID(job_id)
    allow_retry = _is_retry_or_redelivery(task)
    return _execute_bounded_task(
        task,
        task_name="app.worker.tasks.generate_script",
        entity_type="job",
        entity_id=parsed_id,
        tenant_id=tenant_id,
        runner=lambda: _run_generation(parsed_id, allow_retry=allow_retry),
    )


@celery_app.task(
    bind=True,
    name="app.worker.tasks.import_product",
    autoretry_for=TRANSIENT_INFRASTRUCTURE_ERRORS,
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
    max_retries=settings.celery_task_max_retries,
    soft_time_limit=settings.celery_import_soft_time_limit,
    time_limit=settings.celery_import_time_limit,
)
def import_product(task: object, job_id: str, tenant_id: str | None = None) -> str | None:
    parsed_id = UUID(job_id)
    allow_retry = _is_retry_or_redelivery(task)
    return _execute_bounded_task(
        task,
        task_name="app.worker.tasks.import_product",
        entity_type="job",
        entity_id=parsed_id,
        tenant_id=tenant_id,
        runner=lambda: _run_import(parsed_id, allow_retry=allow_retry),
    )


async def _run_video_project_step(
    project_id: UUID,
    *,
    shot_version_id: UUID | None = None,
) -> str | None:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            project = await VideoProjectRepository(session).get(project_id)
        if project is None:
            return None
        # B8 Items #10/#11: run deterministic local FFmpeg crop_reframe outside any tenant
        # ledger lock and without requiring paid provider credentials.
        if (
            shot_version_id is None
            and project.derivation_kind == "aspect_ratio"
            and project.derivation_mode == "crop_reframe"
            and bool(project.brief.get("aspect_reframe_async"))
        ):
            eff_tid = get_active_tenant_id()
            if eff_tid is None:
                return None
            from app.application.aspect_derivation import execute_aspect_reframe_project

            output_root = Path(settings.video_project_output_dir).resolve()
            object_store = build_object_store(
                output_root,
                bucket=settings.cos_bucket,
                region=settings.cos_region,
                secret_id=(
                    settings.cos_secret_id.get_secret_value()
                    if settings.cos_secret_id is not None
                    else ""
                ),
                secret_key=(
                    settings.cos_secret_key.get_secret_value()
                    if settings.cos_secret_key is not None
                    else ""
                ),
                prefix=settings.cos_prefix,
                legacy_read_prefixes=settings.parsed_cos_legacy_read_prefixes(),
            )
            await execute_aspect_reframe_project(
                factory,
                tenant_id=eff_tid,
                child_project_id=project_id,
                output_root=output_root,
                assembler=FfmpegMediaAssembler(),
                quality_probe=FfmpegQualityProbe(),
                object_store=object_store,
                lease_ttl_seconds=settings.video_project_execution_lease_seconds,
            )
            return str(project_id)
        try:
            async with factory() as session:
                credential_service = build_provider_credential_service(session)
                if isinstance(credential_service, ProviderCredentialService):
                    strict_managed = settings.platform_managed_credentials_enabled
                    text_candidates = await credential_service.resolve_route(
                        model_route("text.generate"),
                        allow_managed_fallback=True,
                        raise_if_managed_disabled=strict_managed,
                    )
                    video_credential = await credential_service.resolve(
                        ProviderKey.TOKENHUB,
                        allow_managed_fallback=True,
                        raise_if_managed_disabled=strict_managed,
                    )
                    tts_credential = await credential_service.resolve(
                        ProviderKey.TENCENT_MPS,
                        allow_managed_fallback=True,
                        raise_if_managed_disabled=strict_managed,
                    )
                    image_credential = await credential_service.resolve(
                        ProviderKey.TENCENT_VOD_AIGC,
                        allow_managed_fallback=True,
                        raise_if_managed_disabled=strict_managed,
                    )
                else:
                    text_candidates = await credential_service.resolve_route(
                        model_route("text.generate")
                    )
                    video_credential = await credential_service.resolve(ProviderKey.TOKENHUB)
                    tts_credential = await credential_service.resolve(ProviderKey.TENCENT_MPS)
                    image_credential = await credential_service.resolve(
                        ProviderKey.TENCENT_VOD_AIGC
                    )
        except CREDENTIAL_RESOLUTION_ERRORS as exc:
            error_code = (
                PLATFORM_CREDENTIALS_DISABLED_CODE
                if isinstance(exc, PlatformManagedCredentialsDisabledError)
                else CREDENTIAL_RESOLUTION_ERROR_CODE
            )
            async with factory() as session, session.begin():
                repository = VideoProjectRepository(session)
                current = await repository.get_for_update(project_id)
                if (
                    current is not None
                    and current.status is VideoProjectStatus.RUNNING
                    and current.current_step is not None
                    and current.current_step.status is VideoStepStatus.RUNNING
                ):
                    LOGGER.warning(
                        "video project credential resolution failed",
                        extra={
                            "event": "video_project_credential_resolution_failed",
                            "project_id": str(project_id),
                            "error_code": error_code,
                            "raw_error": redact_text(str(exc))[:1000],
                        },
                    )
                    failed = current.fail_current_step(
                        error_code=error_code,
                        error_message=seller_user_message(error_code),
                    )
                    await repository.save(failed)
                    await repository.append_event(
                        project_id,
                        "video.project.step_failed",
                        {"error_code": error_code},
                    )
            return str(project_id)
        if not text_candidates or video_credential is None:
            async with factory() as session, session.begin():
                repository = VideoProjectRepository(session)
                current = await repository.get_for_update(project_id)
                if (
                    current is not None
                    and current.status is VideoProjectStatus.RUNNING
                    and current.current_step is not None
                    and current.current_step.status is VideoStepStatus.RUNNING
                ):
                    failed = current.fail_current_step(
                        error_code="PROVIDER_MISCONFIGURED",
                        error_message=("No text or TokenHub video credential is configured."),
                    )
                    await repository.save(failed)
                    await repository.append_event(
                        project_id,
                        "video.project.step_failed",
                        {"error_code": "PROVIDER_MISCONFIGURED"},
                    )
            return str(project_id)
        async with httpx.AsyncClient(
            trust_env=False,
            timeout=httpx.Timeout(180, connect=10),
        ) as client:
            text_providers = [
                (
                    TokenHubTextProvider(
                        client=client,
                        base_url=credential.base_url,
                        api_key=credential.api_key,
                        json_mode=candidate.json_mode.value,
                        max_tokens=candidate.max_tokens,
                        temperature=candidate.temperature,
                        thinking=effective_candidate_thinking(
                            candidate, effective_candidate_model(candidate, credential)
                        ),
                    ),
                    effective_candidate_model(candidate, credential),
                )
                for candidate, credential in text_candidates
            ]
            text_provider = FallbackTextProvider(text_providers)
            video_adapter = TokenHubVideoProvider(
                client=client,
                base_url=video_credential.base_url,
                api_key=video_credential.api_key,
            )
            route = video_route(project.scene)
            video_provider = FallbackVideoProvider(
                [
                    (video_adapter, route.primary),
                    (video_adapter, route.fallback),
                ]
            )
            image_task_provider = None
            image_model = "OG:image2_high"
            if image_credential is not None:
                image_task_provider = TencentVodAigcImageProvider(
                    client=client,
                    base_url=image_credential.base_url,
                    secret=image_credential.api_key,
                )
                image_model = image_credential.model
            tts_provider = None
            tts_model = "tts-l1-v3"
            if tts_credential is not None:
                tts_provider = TencentMpsTtsProvider(
                    client=client,
                    base_url=tts_credential.base_url,
                    secret=tts_credential.api_key,
                    max_audio_bytes=settings.tts_max_audio_bytes,
                )
                tts_model = tts_credential.model
            from app.adapters.providers.b9_factory import build_english_tts_provider

            english_tts_provider = build_english_tts_provider(
                settings,
                client=client if settings.english_tts_provider == "tencent_cloud_tts" else None,
                secret=tts_credential.api_key if tts_credential is not None else None,
            )
            output_root = Path(settings.video_project_output_dir).resolve()
            object_store = build_object_store(
                output_root,
                bucket=settings.cos_bucket,
                region=settings.cos_region,
                secret_id=(
                    settings.cos_secret_id.get_secret_value()
                    if settings.cos_secret_id is not None
                    else ""
                ),
                secret_key=(
                    settings.cos_secret_key.get_secret_value()
                    if settings.cos_secret_key is not None
                    else ""
                ),
                prefix=settings.cos_prefix,
                legacy_read_prefixes=settings.parsed_cos_legacy_read_prefixes(),
                # Reuse the task-scoped client so COS calls share one
                # connection pool instead of a fresh TLS handshake each time.
                client=client,
            )
            async def _load_project_facts(target_project: object) -> object:
                from app.domain.video.projects import VideoProject

                assert isinstance(target_project, VideoProject)
                async with factory() as fact_session, fact_session.begin():
                    if target_project.fact_binding_mode.value == "bound":
                        return await verify_bound_facts_for_update(fact_session, target_project)
                    return await load_pending_product_confirmed_bundle(fact_session, target_project)

            async def _load_motion_preset_scope(object_key: str) -> str | None:
                from app.adapters.db.motion_reference_repository import (
                    MotionReferencePresetRepository,
                )

                async with factory() as preset_session:
                    preset = await MotionReferencePresetRepository(
                        preset_session
                    ).get_active_by_object_key(object_key)
                    return preset.storage_scope if preset is not None else None

            async def _validate_reused_asset(
                asset_id: UUID,
                role: str,
            ) -> tuple[bool, str | None]:
                from app.adapters.db.media_asset_repository import MediaAssetRepository
                from app.domain.video.media_assets import (
                    MediaAssetReuseRole,
                    check_asset_reusable,
                )

                async with factory() as reuse_session:
                    record = await MediaAssetRepository(reuse_session).get(asset_id)
                if record is None:
                    return False, "MEDIA_ASSET_NOT_FOUND"
                try:
                    reuse_role = MediaAssetReuseRole(role)
                except ValueError:
                    return False, "MEDIA_ASSET_REUSE_INCOMPATIBLE"
                return check_asset_reusable(
                    asset_kind=record.asset_kind,
                    storage_status=record.storage_status,
                    review_verdict=record.review_verdict,
                    rights_status=record.rights_status,
                    rights_expires_at=record.rights_expires_at,
                    archived_at=record.archived_at,
                    role=reuse_role,
                )

            executor = VideoProjectStepExecutor(
                text_provider=text_provider,
                video_provider=video_provider,
                image_task_provider=image_task_provider,
                image_model=image_model,
                tts_provider=tts_provider,
                tts_model=tts_model,
                default_voice_id=settings.tencent_mps_voice_id,
                english_tts_provider=english_tts_provider,
                default_english_voice_id=settings.tencent_cloud_tts_voice_id,
                intake=HttpMediaIntake(
                    client,
                    max_bytes=settings.media_download_max_bytes,
                    allow_private_urls=settings.private_provider_base_urls_allowed,
                ),
                probe=FfprobeMediaProbe(),
                assembler=FfmpegMediaAssembler(),
                frame_extractor=FfmpegFrameExtractor(),
                quality_probe=FfmpegQualityProbe(),
                budget_limits=settings.video_project_budget_limits(),
                journal=DbVideoProjectStepJournal(factory),
                output_root=output_root,
                object_store=object_store,
                poll_interval_seconds=settings.video_poll_interval_seconds,
                max_polls=settings.video_max_polls,
                requeue_on_poll_pending=True,
                max_polls_per_invocation=settings.video_polls_per_invocation,
                tenant_id=get_active_tenant_id(),
                require_tenant_for_paths=True,
                fact_loader=_load_project_facts,  # type: ignore[arg-type]
                motion_reference_presign_ttl_seconds=settings.cos_motion_reference_presign_ttl_seconds,
                motion_preset_scope_loader=_load_motion_preset_scope,
                reused_asset_validator=_validate_reused_asset,
            )
            # Override merge hook (B3 / Req #3): load the latest seller-confirmed
            # override from video_project_budget_overrides and merge with operator
            # global settings (preserving operator 0=forbidden kill-switch and 2x cap).
            from app.application.budget_overrides import (
                resolve_effective_project_budget_limits,
            )

            eff_target_dur = (
                int(project.target_duration_seconds)
                if project.target_duration_seconds in (15, 30)
                else 15
            )
            async with factory() as override_session:
                effective_budget_limits = await resolve_effective_project_budget_limits(
                    override_session,
                    project_id,
                    eff_target_dur,
                    operator_base_limits=settings.video_project_budget_limits(),
                )
            if shot_version_id is not None:
                from app.adapters.providers.b9_factory import (
                    build_avatar_provider,
                    build_dubbing_tts_provider,
                )
                from app.application.video_shot_executor import VideoShotExecutor

                avatar_provider = (
                    build_avatar_provider(settings)
                    if settings.studio_feature_avatar_dubbing
                    else None
                )
                dubbing_tts_provider = (
                    build_dubbing_tts_provider(settings)
                    if settings.studio_feature_avatar_dubbing
                    else None
                )
                await VideoShotExecutor(
                    session_factory=factory,
                    video_provider=video_provider,
                    image_task_provider=image_task_provider,
                    image_model=image_model,
                    tts_provider=tts_provider,
                    tts_model=tts_model,
                    default_voice_id=settings.tencent_mps_voice_id,
                    english_tts_provider=english_tts_provider,
                    default_english_voice_id=settings.tencent_cloud_tts_voice_id,
                    intake=HttpMediaIntake(
                        client,
                        max_bytes=settings.media_download_max_bytes,
                        allow_private_urls=settings.private_provider_base_urls_allowed,
                    ),
                    probe=FfprobeMediaProbe(),
                    assembler=FfmpegMediaAssembler(),
                    quality_probe=FfmpegQualityProbe(),
                    budget_limits=effective_budget_limits,
                    journal=DbVideoProjectStepJournal(factory),
                    output_root=output_root,
                    object_store=object_store,
                    poll_interval_seconds=settings.video_poll_interval_seconds,
                    max_polls=settings.video_max_polls,
                    max_polls_per_invocation=settings.video_polls_per_invocation,
                    requeue_on_poll_pending=True,
                    tenant_id=get_active_tenant_id(),
                    fact_loader=_load_project_facts,  # type: ignore[arg-type]
                    avatar_provider=avatar_provider,
                    dubbing_tts_provider=dubbing_tts_provider,
                ).execute_shot_version(project_id, shot_version_id)
            elif (
                project.current_step is not None
                and project.current_step.key.value == "assemble_final"
                and bool(project.brief.get("multishot_assemble"))
            ):
                from app.application.video_project_executor import StepExecutionFailed
                from app.application.video_shot_executor import VideoShotExecutor
                from app.domain.video.shots import ShotsIncompleteError, TransitionType
                from app.ports.media_assembly import MediaAssemblyError

                raw_trans = str(project.brief.get("transition_type") or "").strip().lower()
                trans_override: TransitionType | None = None
                if raw_trans:
                    try:
                        trans_override = TransitionType(raw_trans)
                    except ValueError:
                        trans_override = None
                from app.adapters.storage.tenant_paths import tenant_project_relative_prefix
                from app.domain.media.music_catalog import resolve_project_music_selection

                active_tid = get_active_tenant_id()
                project_music_dir = (
                    output_root / tenant_project_relative_prefix(active_tid, project_id)
                    if active_tid is not None
                    else output_root / str(project_id)
                )
                resolved_music_path, music_mix = resolve_project_music_selection(
                    brief=project.brief if isinstance(project.brief, dict) else {},
                    work_dir=project_music_dir,
                    duration_seconds=float(project.target_duration_seconds or 15.0),
                )
                try:
                    assemble_output = await VideoShotExecutor(
                        session_factory=factory,
                        video_provider=video_provider,
                        image_task_provider=image_task_provider,
                        image_model=image_model,
                        tts_provider=tts_provider,
                        tts_model=tts_model,
                        default_voice_id=settings.tencent_mps_voice_id,
                        english_tts_provider=english_tts_provider,
                        default_english_voice_id=settings.tencent_cloud_tts_voice_id,
                        intake=HttpMediaIntake(
                            client,
                            max_bytes=settings.media_download_max_bytes,
                            allow_private_urls=settings.private_provider_base_urls_allowed,
                        ),
                        probe=FfprobeMediaProbe(),
                        assembler=FfmpegMediaAssembler(),
                        quality_probe=FfmpegQualityProbe(),
                        budget_limits=effective_budget_limits,
                        journal=DbVideoProjectStepJournal(factory),
                        output_root=output_root,
                        object_store=object_store,
                        poll_interval_seconds=settings.video_poll_interval_seconds,
                        max_polls=settings.video_max_polls,
                        max_polls_per_invocation=settings.video_polls_per_invocation,
                        requeue_on_poll_pending=True,
                        tenant_id=get_active_tenant_id(),
                        fact_loader=_load_project_facts,  # type: ignore[arg-type]
                    ).assemble_multishot(
                        project_id,
                        music_path=resolved_music_path,
                        music_volume=music_mix.music_volume,
                        enable_music_ducking=music_mix.enable_music_ducking,
                        music_fade_in_seconds=music_mix.music_fade_in_seconds,
                        music_fade_out_seconds=music_mix.music_fade_out_seconds,
                        default_transition_override=trans_override,
                    )
                except (
                    StepBlocked,
                    StepExecutionFailed,
                    MediaAssemblyError,
                    ShotsIncompleteError,
                ) as exc:
                    err_code = str(getattr(exc, "code", "MEDIA_ASSEMBLY_ERROR"))[:64]
                    LOGGER.warning(
                        "multishot assembly failed",
                        extra={
                            "event": "multishot_assembly_failed",
                            "project_id": str(project_id),
                            "error_code": err_code,
                            "raw_error": redact_text(str(exc))[:1000],
                        },
                    )
                    async with factory() as fail_session, fail_session.begin():
                        p_repo = VideoProjectRepository(fail_session)
                        cur_proj = await p_repo.get_for_update(project_id)
                        if cur_proj is not None and cur_proj.status is VideoProjectStatus.RUNNING:
                            await p_repo.save(
                                cur_proj.fail_current_step(
                                    error_code=err_code,
                                    error_message=seller_user_message(
                                        err_code,
                                        default=GENERIC_ASSEMBLY_USER_MESSAGE,
                                    ),
                                )
                            )
                    return str(project_id)
                async with factory() as asm_session, asm_session.begin():
                    p_repo = VideoProjectRepository(asm_session)
                    cur_proj = await p_repo.get_for_update(project_id)
                    if cur_proj is not None and cur_proj.status is VideoProjectStatus.RUNNING:
                        assemble_step = cur_proj.current_step
                        updated_proj = cur_proj.complete_current_step(assemble_output)
                        await p_repo.save(updated_proj)
                        # ADR 0017 §3: register final artifact in media_assets atomically on step completion.
                        if assemble_step is not None:
                            from app.application.media_assets import MediaAssetService

                            await MediaAssetService(
                                asm_session,
                                output_root=output_root,
                                object_store=object_store,
                            ).register_from_step_output(updated_proj, assemble_step, assemble_output)
                        from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
                        from app.application.delivery_envelopes import DeliveryEnvelopeService
                        from app.application.video_project_reviews import VideoProjectReviewService
                        from app.domain.video.review import ReviewThresholds

                        rev_svc = VideoProjectReviewService(
                            asm_session,
                            output_root=output_root,
                            thresholds=ReviewThresholds(
                                max_duration_deviation_seconds=settings.review_max_duration_deviation_seconds,
                                warn_silence_ratio=settings.review_warn_silence_ratio,
                                max_silence_ratio=settings.review_max_silence_ratio,
                                max_peak_db=settings.review_max_peak_db,
                                max_black_seconds=settings.review_max_black_seconds,
                                min_subtitle_cues=settings.review_min_subtitle_cues,
                            ),
                            contact_sheet=FfmpegContactSheet(
                                timeout_seconds=settings.media_contact_sheet_timeout_seconds
                            ),
                            object_store=object_store,
                        )
                        await DeliveryEnvelopeService(
                            asm_session,
                            output_root=output_root,
                            review_service=rev_svc,
                            object_store=object_store,
                            tenant_id=get_active_tenant_id(),
                        ).mint_if_review_passed(project_id)
            else:
                await VideoProjectWorker(
                    factory,
                    executor,
                    lease_ttl_seconds=settings.video_project_execution_lease_seconds,
                    output_root=output_root,
                    object_store=object_store,
                ).execute_current(project_id)
        return str(project_id)
    finally:
        await engine.dispose()


@celery_app.task(
    bind=True,
    name="app.worker.tasks.run_video_project_step",
    autoretry_for=TRANSIENT_INFRASTRUCTURE_ERRORS,
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
    max_retries=settings.celery_task_max_retries,
    soft_time_limit=settings.celery_video_soft_time_limit,
    time_limit=settings.celery_video_time_limit,
)
def run_video_project_step(
    task: object,
    project_id: str,
    tenant_id: str | None = None,
    shot_version_id: str | None = None,
) -> str | None:
    parsed_id = UUID(project_id)
    parsed_shot_version_id = UUID(shot_version_id) if shot_version_id else None
    return _execute_bounded_task(
        task,
        task_name="app.worker.tasks.run_video_project_step",
        entity_type="video_project",
        entity_id=parsed_id,
        tenant_id=tenant_id,
        shot_version_id=parsed_shot_version_id,
        runner=lambda: _run_video_project_step(
            parsed_id, shot_version_id=parsed_shot_version_id
        ),
    )


async def _run_viral_replication_stage(job_id: UUID, tenant_id: UUID, stage: str) -> str:
    from app.adapters.db.tenant_guard import tenant_scope
    from app.application.viral_replication_executor import ViralReplicationExecutor

    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with tenant_scope(tenant_id):
            async with session_factory() as session, session.begin():
                executor = ViralReplicationExecutor(session, tenant_id=tenant_id)
                if stage == "decompose":
                    return await executor.execute_decompose(job_id)
                return await executor.execute_adapt(job_id)
    finally:
        await engine.dispose()


@celery_app.task(
    bind=True,
    name="app.worker.tasks.run_viral_replication_decompose",
    autoretry_for=TRANSIENT_INFRASTRUCTURE_ERRORS,
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
    max_retries=settings.celery_task_max_retries,
    soft_time_limit=settings.celery_video_soft_time_limit,
    time_limit=settings.celery_video_time_limit,
)
def run_viral_replication_decompose(
    task: object,
    job_id: str,
    tenant_id: str,
) -> str | None:
    parsed_job = UUID(job_id)
    parsed_tenant = UUID(tenant_id)
    return _execute_bounded_task(
        task,
        task_name="app.worker.tasks.run_viral_replication_decompose",
        entity_type="viral_replication_job",
        entity_id=parsed_job,
        tenant_id=tenant_id,
        runner=lambda: _run_viral_replication_stage(parsed_job, parsed_tenant, "decompose"),
    )


@celery_app.task(
    bind=True,
    name="app.worker.tasks.run_viral_replication_adapt",
    autoretry_for=TRANSIENT_INFRASTRUCTURE_ERRORS,
    retry_backoff=True,
    retry_backoff_max=60,
    retry_jitter=True,
    max_retries=settings.celery_task_max_retries,
    soft_time_limit=settings.celery_script_soft_time_limit,
    time_limit=settings.celery_script_time_limit,
)
def run_viral_replication_adapt(
    task: object,
    job_id: str,
    tenant_id: str,
) -> str | None:
    parsed_job = UUID(job_id)
    parsed_tenant = UUID(tenant_id)
    return _execute_bounded_task(
        task,
        task_name="app.worker.tasks.run_viral_replication_adapt",
        entity_type="viral_replication_job",
        entity_id=parsed_job,
        tenant_id=tenant_id,
        runner=lambda: _run_viral_replication_stage(parsed_job, parsed_tenant, "adapt"),
    )
