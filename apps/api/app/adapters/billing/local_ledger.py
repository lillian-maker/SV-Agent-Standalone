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
        return await repo.get_tenant_balance_breakdown(default_limit=self._default_limit)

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
        bal = await repo.get_tenant_balance_breakdown(default_limit=self._default_limit)
        if request.credits > 0 and bal.available_credits < request.credits:
            raise InsufficientCreditsError(
                f"Available credits {bal.available_credits} < required {request.credits}."
            )
        return LedgerReserveResponse(
            external_reservation_id=None,
            status="reserved",
            available_credits=bal.available_credits - request.credits,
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
