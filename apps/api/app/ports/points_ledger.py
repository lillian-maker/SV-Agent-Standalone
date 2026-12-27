"""Pure port abstraction for authoritative credit ledger operations (B4 / AD-6).

Supports both local PostgreSQL ledger (default, zero egress) and the provisional
Sage Store unified ledger HTTP adapter (locked behind Wave-4 live charge flag).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID


class PointsLedgerPortError(Exception):
    code = "CREDITS_LEDGER_UNAVAILABLE"


class InsufficientCreditsError(PointsLedgerPortError):
    code = "INSUFFICIENT_CREDITS"


class LedgerUnavailableError(PointsLedgerPortError):
    code = "CREDITS_LEDGER_UNAVAILABLE"


class LedgerOutcomeUnknownError(PointsLedgerPortError):
    code = "LEDGER_RESERVE_UNKNOWN"


class LedgerConflictError(PointsLedgerPortError):
    code = "IDEMPOTENCY_CONFLICT"


@dataclass(frozen=True, slots=True)
class CreditBalanceSnapshot:
    available_credits: int
    reserved_credits: int
    reconciling_credits: int
    updated_at: datetime
    source: str = "local"


@dataclass(frozen=True, slots=True)
class LedgerReserveRequest:
    reservation_id: UUID
    idempotency_key: str
    tenant_id: UUID
    billing_account_id: UUID | None
    project_id: UUID | None
    credits: int
    price_card_version: str
    spec_key: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LedgerReserveResponse:
    external_reservation_id: str | None
    status: str
    available_credits: int | None = None


@dataclass(frozen=True, slots=True)
class LedgerSettleRequest:
    reservation_id: UUID
    external_reservation_id: str | None
    idempotency_key: str
    tenant_id: UUID
    actual_credits: int
    outcome: str
    reason_code: str | None = None


@dataclass(frozen=True, slots=True)
class LedgerReleaseRequest:
    reservation_id: UUID
    external_reservation_id: str | None
    idempotency_key: str
    tenant_id: UUID
    credits: int
    outcome: str
    reason_code: str | None = None


@dataclass(frozen=True, slots=True)
class LedgerTerminalResponse:
    external_entry_id: str | None
    status: str
    available_credits: int | None = None


class PointsLedgerPort(Protocol):
    """Port abstracting balance query, reserve, settle, and release."""

    @property
    def adapter_kind(self) -> str: ...

    async def get_balance(
        self,
        *,
        tenant_id: UUID,
        billing_account_id: UUID | None = None,
    ) -> CreditBalanceSnapshot: ...

    async def reserve(self, request: LedgerReserveRequest) -> LedgerReserveResponse: ...

    async def settle(self, request: LedgerSettleRequest) -> LedgerTerminalResponse: ...

    async def release(self, request: LedgerReleaseRequest) -> LedgerTerminalResponse: ...
