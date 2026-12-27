"""TDD unit tests for StoreHttpPointsLedgerAdapter, FakeStoreLedgerServer, and zero-egress lock."""

from __future__ import annotations

import socket
from uuid import uuid4

import httpx
import pytest

from app.adapters.billing.local_ledger import LocalPointsLedgerAdapter
from app.adapters.billing.store_ledger import (
    STORE_LEDGER_CONTRACT_STATUS,
    FakeStoreLedgerServer,
    StoreHttpPointsLedgerAdapter,
    build_points_ledger_port,
)
from app.domain.billing.price_card import LiveChargeLockedError
from app.ports.points_ledger import (
    InsufficientCreditsError,
    LedgerConflictError,
    LedgerOutcomeUnknownError,
    LedgerReserveRequest,
    LedgerUnavailableError,
)
from app.settings import Settings


async def test_fault_injection_insufficient_timeout_unknown_and_duplicate() -> None:
    assert STORE_LEDGER_CONTRACT_STATUS == "provisional"
    tenant_id = uuid4()
    billing_id = uuid4()
    fake = FakeStoreLedgerServer(initial_balances={billing_id: 150})
    client = httpx.AsyncClient(transport=fake.transport(), base_url="https://fake-store.local")
    adapter = StoreHttpPointsLedgerAdapter(
        base_url="https://fake-store.local",
        auth_token="fake-token",
        client=client,
        live_charge_enabled=True,
        live_adapter_registered=True,
    )
    try:
        bal = await adapter.get_balance(tenant_id=tenant_id, billing_account_id=billing_id)
        assert bal.available_credits == 150
        assert bal.reserved_credits == 0

        # 1. Duplicate idempotent reserve replays same external_reservation_id
        res_id = uuid4()
        req = LedgerReserveRequest(
            reservation_id=res_id,
            idempotency_key="idem-store-1",
            tenant_id=tenant_id,
            billing_account_id=billing_id,
            project_id=uuid4(),
            credits=100,
            price_card_version="sell-provisional-v1",
            spec_key="shot:standard:4s",
        )
        r1 = await adapter.reserve(req)
        r2 = await adapter.reserve(req)
        assert r1.external_reservation_id == r2.external_reservation_id
        assert r2.available_credits == 50

        # Same idempotency key with different payload -> 409 conflict
        req_conflict = LedgerReserveRequest(
            reservation_id=res_id,
            idempotency_key="idem-store-1",
            tenant_id=tenant_id,
            billing_account_id=billing_id,
            project_id=req.project_id,
            credits=120,
            price_card_version="sell-provisional-v1",
            spec_key="shot:standard:4s",
        )
        with pytest.raises(LedgerConflictError):
            await adapter.reserve(req_conflict)

        # 2. Insufficient balance -> 409 INSUFFICIENT_CREDITS
        with pytest.raises(InsufficientCreditsError) as exc_ins:
            await adapter.reserve(
                LedgerReserveRequest(
                    reservation_id=uuid4(),
                    idempotency_key="idem-store-too-much",
                    tenant_id=tenant_id,
                    billing_account_id=billing_id,
                    project_id=req.project_id,
                    credits=100,
                    price_card_version="sell-provisional-v1",
                    spec_key="shot:standard:4s",
                )
            )
        assert exc_ins.value.code == "INSUFFICIENT_CREDITS"

        # 3. Injected timeout -> LedgerOutcomeUnknownError (MUST NOT retry!)
        fake.inject_next("reserve", "timeout")
        calls_before = fake.call_count("reserve")
        with pytest.raises(LedgerOutcomeUnknownError):
            await adapter.reserve(
                LedgerReserveRequest(
                    reservation_id=uuid4(),
                    idempotency_key="idem-store-timeout",
                    tenant_id=tenant_id,
                    billing_account_id=billing_id,
                    project_id=req.project_id,
                    credits=10,
                    price_card_version="sell-provisional-v1",
                    spec_key="shot:standard:4s",
                )
            )
        assert fake.call_count("reserve") == calls_before + 1

        # 4. Injected 500 -> LedgerOutcomeUnknownError (unknown outcome)
        fake.inject_next("reserve", "server_error")
        with pytest.raises(LedgerOutcomeUnknownError):
            await adapter.reserve(
                LedgerReserveRequest(
                    reservation_id=uuid4(),
                    idempotency_key="idem-store-500",
                    tenant_id=tenant_id,
                    billing_account_id=billing_id,
                    project_id=req.project_id,
                    credits=10,
                    price_card_version="sell-provisional-v1",
                    spec_key="shot:standard:4s",
                )
            )

        # 5. Injected balance unavailable -> LedgerUnavailableError
        fake.inject_next("balance", "connect_error")
        with pytest.raises(LedgerUnavailableError):
            await adapter.get_balance(tenant_id=tenant_id, billing_account_id=billing_id)
    finally:
        await client.aclose()


async def test_no_egress_when_lock_closed_or_url_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    outbound_calls: list[str] = []

    async def _blocked_send(self: object, request: object, **kwargs: object) -> httpx.Response:
        outbound_calls.append(str(request))
        raise AssertionError(f"Unexpected outbound HTTP call: {request}")

    def _blocked_socket(*args: object, **kwargs: object) -> socket.socket:
        outbound_calls.append(f"socket:{args}")
        raise AssertionError(f"Unexpected outbound socket call: {args}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _blocked_send)
    monkeypatch.setattr(socket, "create_connection", _blocked_socket)

    # Case 1: lock closed even when base_url IS configured -> returns local adapter, zero egress
    cfg_locked = Settings(
        _env_file=None,  # type: ignore[call-arg]
        store_workflow_live_charge_enabled=False,
        store_ledger_base_url="https://should-never-be-called.invalid",
        store_ledger_auth_token="fake-secret",  # type: ignore[arg-type]
    )
    port1 = build_points_ledger_port(cfg_locked, local_adapter=LocalPointsLedgerAdapter())
    assert isinstance(port1, LocalPointsLedgerAdapter)

    # Case 2: base_url unset -> returns local adapter, zero egress
    cfg_empty = Settings(
        _env_file=None,  # type: ignore[call-arg]
        store_workflow_live_charge_enabled=False,
        store_ledger_base_url="",
    )
    port2 = build_points_ledger_port(cfg_empty, local_adapter=LocalPointsLedgerAdapter())
    assert isinstance(port2, LocalPointsLedgerAdapter)

    # Case 3: direct StoreHttpPointsLedgerAdapter call while lock closed fails closed BEFORE send
    direct_adapter = StoreHttpPointsLedgerAdapter(
        base_url="https://should-never-be-called.invalid",
        auth_token="fake-secret",
        live_charge_enabled=False,
        live_adapter_registered=False,
    )
    with pytest.raises(LiveChargeLockedError):
        await direct_adapter.get_balance(tenant_id=uuid4(), billing_account_id=uuid4())

    assert outbound_calls == []
