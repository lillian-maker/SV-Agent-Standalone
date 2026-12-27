from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import JobRecord
from app.adapters.db.repositories import JobRepository, OutboxRepository, ProductRepository
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.application.outbox import task_name_for
from app.domain.common.canonical import canonical_digest
from app.domain.jobs.entities import JobType


class ImportIdempotencyConflictError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class QueuedImport:
    id: UUID
    state: str
    source_id: UUID
    created: bool


class ProductImportService:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID | None = None) -> None:
        self.session = session
        self._explicit_tenant_id = tenant_id

    async def queue(self, *, url: str, idempotency_key: str) -> QueuedImport:
        tenant_id = resolve_session_tenant(self.session, self._explicit_tenant_id)
        input_digest = canonical_digest({"url": url})
        job_id = uuid4()
        async with (
            self.session.begin_nested()
            if self.session.in_transaction()
            else self.session.begin()
        ):
            products = ProductRepository(self.session, tenant_id=tenant_id)
            source = await products.get_or_create_url_source(url)
            inserted_id = await self.session.scalar(
                insert(JobRecord)
                .values(
                    id=job_id,
                    tenant_id=tenant_id,
                    job_type="product_import",
                    idempotency_key=idempotency_key,
                    state="queued",
                    input_digest=input_digest,
                    attempt_count=0,
                    result_id=source.id,
                )
                .on_conflict_do_nothing(constraint="uq_job_tenant_idempotency")
                .returning(JobRecord.id)
            )
            if inserted_id is not None:
                jobs = JobRepository(self.session, tenant_id=tenant_id)
                job = await jobs.get(inserted_id)
                if job is None:
                    raise RuntimeError("created product import job cannot be loaded")
                await jobs.append_event(job, event_type="job_created")
                await OutboxRepository(self.session, tenant_id=tenant_id).add_dispatch(
                    job, task_name=task_name_for(JobType.PRODUCT_IMPORT)
                )
                return QueuedImport(
                    id=inserted_id,
                    state="queued",
                    source_id=source.id,
                    created=True,
                )

            existing = await self.session.scalar(
                select(JobRecord).where(
                    JobRecord.tenant_id == tenant_id,
                    JobRecord.job_type == "product_import",
                    JobRecord.idempotency_key == idempotency_key,
                )
            )
            if existing is None:
                raise RuntimeError("idempotency insert returned no job")
            if existing.input_digest != input_digest:
                raise ImportIdempotencyConflictError(idempotency_key)
            if existing.result_id is None:
                raise RuntimeError("product import job has no source")
            return QueuedImport(
                id=existing.id,
                state=existing.state,
                source_id=existing.result_id,
                created=False,
            )
