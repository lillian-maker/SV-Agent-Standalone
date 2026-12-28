"""Local PostgreSQL points ledger adapter (zero outbound network calls)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.ports.points_ledger import (
    CreditBalanceSnapshot,
    InsufficientCreditsError,
    LedgerReleaseRequest,
    LedgerReserveRequest,
    LedgerReserveResponse,
    LedgerSettleRequest,
    LedgerTerminalResponse,
)


class LocalPointsLedgerAdapter:
    """Default zero-egress adapter backed by local PostgreSQL tables."""

    adapter_kind: str = "local"

    def __init__(
        self,
        session_getter: Callable[[], AsyncSession] | None = None,
        *,
        default_limit: int = 0,
    ) -> None:
        self._session_getter = session_getter
        self._default_limit = default_limit

    async def get_balance(
        self,
        *,
        tenant_id: UUID,
        billing_account_id: UUID | None = None,
    ) -> CreditBalanceSnapshot:
        del billing_account_id
        if self._session_getter is None:
            return CreditBalanceSnapshot(
                available_credits=self._default_limit,
                reserved_credits=0,
                reconciling_credits=0,
                updated_at=datetime.now(UTC),
                source="local",
            )
        repo = PointsLedgerRepository(self._session_getter(), tenant_id=tenant_id)
        bal, in_flight_hold, effective_available, _limit = (
            await repo.get_effective_balance_breakdown(default_limit=self._default_limit)
        )
        return CreditBalanceSnapshot(
            available_credits=effective_available,
            reserved_credits=int(bal.reserved_credits) + in_flight_hold,
            reconciling_credits=int(bal.reconciling_credits),
            updated_at=bal.updated_at,
            source=bal.source,
        )

    async def reserve(self, request: LedgerReserveRequest) -> LedgerReserveResponse:
        if self._session_getter is None:
            if request.credits > self._default_limit:
                raise InsufficientCreditsError("Insufficient local credits.")
            return LedgerReserveResponse(
                external_reservation_id=None,
                status="reserved",
                available_credits=self._default_limit - request.credits,
            )
        repo = PointsLedgerRepository(self._session_getter(), tenant_id=request.tenant_id)
        bal, in_flight_hold_after, _effective, _limit = (
            await repo.get_effective_balance_breakdown(
                default_limit=self._default_limit,
                pending_project_id=request.project_id,
                pending_reserve_credits=request.credits,
            )
        )
        effective_after = int(bal.available_credits) - int(request.credits) - in_flight_hold_after
        if request.credits > 0 and effective_after < 0:
            raise InsufficientCreditsError(
                f"Available credits {max(0, int(bal.available_credits) - in_flight_hold_after)} "
                f"< required {request.credits}."
            )
        return LedgerReserveResponse(
            external_reservation_id=None,
            status="reserved",
            available_credits=max(0, effective_after),
        )

    async def settle(self, request: LedgerSettleRequest) -> LedgerTerminalResponse:
        return LedgerTerminalResponse(
            external_entry_id=None,
            status="settled",
            available_credits=None,
        )

    async def release(self, request: LedgerReleaseRequest) -> LedgerTerminalResponse:
        return LedgerTerminalResponse(
            external_entry_id=None,
            status="released",
            available_credits=None,
        )
