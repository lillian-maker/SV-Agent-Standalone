"""Tenant-scoped in-memory edge state for `/mcp/v1` (zero DB migration)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

IDEMPOTENCY_WINDOW = timedelta(hours=24)
APPEAL_WINDOW = timedelta(days=7)
MAX_SINGLE_RUN_CREDIT_CAP = 50


@dataclass(slots=True)
class StoredFile:
    file_id: str
    tenant_id: UUID
    filename: str
    mime_type: str
    purpose: str
    size_bytes: int
    sha256: str
    created_at: datetime


@dataclass(slots=True)
class StoredQuote:
    quote_id: str
    tenant_id: UUID
    workflow: str
    inputs: dict[str, Any]
    file_ids: list[str]
    estimated_credits: int
    credit_ceiling: int
    expires_at: datetime
    created_at: datetime


@dataclass(slots=True)
class StoredAppeal:
    appeal_id: str
    run_id: str
    reason: str
    units: list[str]
    item: str | None
    file_ids: list[str]
    status: str
    created_at: datetime


@dataclass(slots=True)
class StoredRun:
    run_id: str
    tenant_id: UUID
    quote_id: str
    workflow: str
    initiator_actor_id: str
    status: str
    credits_charged: int
    deliverables: dict[str, Any]
    appeal_deadline: datetime
    accepted: bool = False
    appeal: StoredAppeal | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(slots=True)
class IdempotencyRecord:
    quote_id: str
    run_id: str
    created_at: datetime


class McpEdgeStore:
    """Tenant-isolated edge store enforcing the 24h `sage_run` idempotency window."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._files: dict[str, StoredFile] = {}
        self._quotes: dict[str, StoredQuote] = {}
        self._runs: dict[str, StoredRun] = {}
        self._idempotency: dict[tuple[UUID, str], IdempotencyRecord] = {}

    def now(self) -> datetime:
        return self._clock()

    def save_file(
        self,
        *,
        tenant_id: UUID,
        filename: str,
        mime_type: str,
        purpose: str,
        size_bytes: int,
        sha256: str,
    ) -> StoredFile:
        record = StoredFile(
            file_id=f"file-{uuid4().hex[:16]}",
            tenant_id=tenant_id,
            filename=filename,
            mime_type=mime_type,
            purpose=purpose,
            size_bytes=size_bytes,
            sha256=sha256,
            created_at=self.now(),
        )
        self._files[record.file_id] = record
        return record

    def get_file(self, *, tenant_id: UUID, file_id: str) -> StoredFile | None:
        record = self._files.get(file_id)
        if record is None or record.tenant_id != tenant_id:
            return None
        return record

    def save_quote(
        self,
        *,
        tenant_id: UUID,
        workflow: str,
        inputs: dict[str, Any],
        file_ids: list[str],
        estimated_credits: int,
    ) -> StoredQuote:
        ts = self.now()
        record = StoredQuote(
            quote_id=f"qt-{uuid4().hex[:16]}",
            tenant_id=tenant_id,
            workflow=workflow,
            inputs=dict(inputs),
            file_ids=list(file_ids),
            estimated_credits=estimated_credits,
            credit_ceiling=max(estimated_credits, MAX_SINGLE_RUN_CREDIT_CAP),
            expires_at=ts + timedelta(hours=1),
            created_at=ts,
        )
        self._quotes[record.quote_id] = record
        return record

    def get_quote(self, *, tenant_id: UUID, quote_id: str) -> StoredQuote | None:
        record = self._quotes.get(quote_id)
        if record is None or record.tenant_id != tenant_id:
            return None
        return record

    def lookup_idempotency(
        self,
        *,
        tenant_id: UUID,
        idempotency_key: str,
    ) -> IdempotencyRecord | None:
        key = (tenant_id, idempotency_key)
        entry = self._idempotency.get(key)
        if entry is None:
            return None
        if self.now() - entry.created_at >= IDEMPOTENCY_WINDOW:
            del self._idempotency[key]
            return None
        return entry

    def create_run(
        self,
        *,
        tenant_id: UUID,
        quote: StoredQuote,
        idempotency_key: str,
        initiator_actor_id: str,
        status: str,
        credits_charged: int,
        deliverables: dict[str, Any],
    ) -> StoredRun:
        ts = self.now()
        run = StoredRun(
            run_id=f"run-{uuid4().hex[:16]}",
            tenant_id=tenant_id,
            quote_id=quote.quote_id,
            workflow=quote.workflow,
            initiator_actor_id=initiator_actor_id,
            status=status,
            credits_charged=credits_charged,
            deliverables=deliverables,
            appeal_deadline=ts + APPEAL_WINDOW,
            created_at=ts,
        )
        self._runs[run.run_id] = run
        self._idempotency[(tenant_id, idempotency_key)] = IdempotencyRecord(
            quote_id=quote.quote_id,
            run_id=run.run_id,
            created_at=ts,
        )
        return run

    def get_run(self, *, tenant_id: UUID, run_id: str) -> StoredRun | None:
        run = self._runs.get(run_id)
        if run is None or run.tenant_id != tenant_id:
            return None
        return run

    def create_appeal(
        self,
        *,
        run: StoredRun,
        reason: str,
        units: list[str],
        item: str | None,
        file_ids: list[str],
    ) -> StoredAppeal:
        appeal = StoredAppeal(
            appeal_id=f"apl-{uuid4().hex[:16]}",
            run_id=run.run_id,
            reason=reason,
            units=list(units),
            item=item,
            file_ids=list(file_ids),
            status="open",
            created_at=self.now(),
        )
        run.appeal = appeal
        return appeal
