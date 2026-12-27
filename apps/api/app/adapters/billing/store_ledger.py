"""Provisional Sage Store unified ledger HTTP adapter and in-process test fake (B4 / AD-6).

CONTRACT STATUS: ``provisional`` — Sage-Native-soul @ 04204b9a has NO locked HTTP/RPC
schema for the Store unified ledger (see w0-readiness.md §5 #4). Endpoints and fields
below are provisional assumptions isolated to this adapter module.

EGRESS GUARD:
- ``build_points_ledger_port`` ALWAYS returns ``LocalPointsLedgerAdapter`` when
  ``store_workflow_live_charge_enabled`` is False OR ``store_ledger_base_url`` is empty.
- ``StoreHttpPointsLedgerAdapter._send`` ALSO enforces the Wave-4 lock and non-empty
  base_url on every single call before touching httpx.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx

from app.adapters.billing.local_ledger import LocalPointsLedgerAdapter
from app.domain.billing.ledger import assert_live_charge_disabled_or_approved
from app.domain.billing.price_card import LiveChargeLockedError
from app.ports.points_ledger import (
    CreditBalanceSnapshot,
    InsufficientCreditsError,
    LedgerConflictError,
    LedgerOutcomeUnknownError,
    LedgerReleaseRequest,
    LedgerReserveRequest,
    LedgerReserveResponse,
    LedgerSettleRequest,
    LedgerTerminalResponse,
    LedgerUnavailableError,
    PointsLedgerPort,
)
from app.settings import Settings

STORE_LEDGER_CONTRACT_STATUS = "provisional"


class StoreHttpPointsLedgerAdapter:
    """Provisional HTTP adapter for Sage Store unified credit ledger (Wave-4 locked)."""

    adapter_kind: str = "store_http_provisional"

    def __init__(
        self,
        *,
        base_url: str,
        auth_token: str = "",
        timeout_seconds: float = 5.0,
        client: httpx.AsyncClient | None = None,
        live_charge_enabled: bool = False,
        live_adapter_registered: bool = False,
    ) -> None:
        self._base_url = base_url.strip().rstrip("/")
        self._auth_token = auth_token.strip()
        self._timeout_seconds = timeout_seconds
        self._client = client
        self._live_charge_enabled = live_charge_enabled
        self._live_adapter_registered = live_adapter_registered

    def _guard_egress(self) -> None:
        if not self._live_charge_enabled:
            raise LiveChargeLockedError(
                "REM_STORE_WORKFLOW_LIVE_CHARGE_ENABLED is false; "
                "StoreHttpPointsLedgerAdapter outbound egress is strictly blocked."
            )
        assert_live_charge_disabled_or_approved(
            live_charge_enabled=self._live_charge_enabled,
            live_adapter_registered=self._live_adapter_registered,
        )
        if not self._base_url:
            raise LedgerUnavailableError("REM_STORE_LEDGER_BASE_URL is not configured.")

    def _headers(self, *, tenant_id: UUID, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Tenant-Id": str(tenant_id),
        }
        if self._auth_token:
            headers["Authorization"] = f"Bearer {self._auth_token}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def _send(
        self,
        method: str,
        path: str,
        *,
        tenant_id: UUID,
        idempotency_key: str | None = None,
        json_body: dict[str, Any] | None = None,
        write_op: bool = False,
    ) -> dict[str, Any]:
        self._guard_egress()
        url = f"{self._base_url}{path}"
        headers = self._headers(tenant_id=tenant_id, idempotency_key=idempotency_key)
        owns_client = self._client is None
        client = (
            self._client
            if self._client is not None
            else httpx.AsyncClient(timeout=self._timeout_seconds, trust_env=False)
        )
        try:
            resp = await client.request(method, url, headers=headers, json=json_body)
        except httpx.TimeoutException as exc:
            if write_op:
                raise LedgerOutcomeUnknownError(
                    "Store ledger request timed out; outcome is unknown."
                ) from exc
            raise LedgerUnavailableError("Store ledger balance query timed out.") from exc
        except httpx.RequestError as exc:
            if write_op:
                raise LedgerOutcomeUnknownError(
                    "Store ledger network error; outcome is unknown."
                ) from exc
            raise LedgerUnavailableError("Store ledger is unreachable.") from exc
        finally:
            if owns_client:
                await client.aclose()

        if resp.status_code >= 500:
            if write_op:
                raise LedgerOutcomeUnknownError(
                    f"Store ledger returned HTTP {resp.status_code}; outcome is unknown."
                )
            raise LedgerUnavailableError(f"Store ledger returned HTTP {resp.status_code}.")

        try:
            data = resp.json()
        except ValueError as exc:
            if write_op:
                raise LedgerOutcomeUnknownError(
                    "Store ledger returned non-JSON response; outcome is unknown."
                ) from exc
            raise LedgerUnavailableError("Store ledger returned malformed response.") from exc

        if not isinstance(data, dict):
            if write_op:
                raise LedgerOutcomeUnknownError("Store ledger returned unexpected JSON shape.")
            raise LedgerUnavailableError("Store ledger returned unexpected JSON shape.")

        if resp.status_code == 409:
            code = str(data.get("code") or "")
            if code == "INSUFFICIENT_CREDITS":
                raise InsufficientCreditsError(
                    str(data.get("detail") or "Insufficient credits in Store ledger.")
                )
            raise LedgerConflictError(
                str(data.get("detail") or "Store ledger idempotency conflict.")
            )
        if resp.status_code == 402:
            raise InsufficientCreditsError(
                str(data.get("detail") or "Insufficient credits in Store ledger.")
            )
        if resp.status_code >= 400:
            raise LedgerUnavailableError(
                f"Store ledger rejected request with HTTP {resp.status_code}."
            )
        return data

    async def get_balance(
        self,
        *,
        tenant_id: UUID,
        billing_account_id: UUID | None = None,
    ) -> CreditBalanceSnapshot:
        account_ref = str(billing_account_id or tenant_id)
        data = await self._send(
            "GET",
            f"/v1/accounts/{account_ref}/balance",
            tenant_id=tenant_id,
            write_op=False,
        )
        raw_updated = data.get("updated_at")
        updated_at = (
            datetime.fromisoformat(str(raw_updated))
            if raw_updated
            else datetime.now(UTC)
        )
        return CreditBalanceSnapshot(
            available_credits=int(data["available_credits"]),
            reserved_credits=int(data.get("reserved_credits", 0)),
            reconciling_credits=int(data.get("reconciling_credits", 0)),
            updated_at=updated_at,
            source="store_http_provisional",
        )

    async def reserve(self, request: LedgerReserveRequest) -> LedgerReserveResponse:
        data = await self._send(
            "POST",
            "/v1/reservations",
            tenant_id=request.tenant_id,
            idempotency_key=request.idempotency_key,
            json_body={
                "reservation_id": str(request.reservation_id),
                "tenant_id": str(request.tenant_id),
                "billing_account_id": (
                    str(request.billing_account_id) if request.billing_account_id else None
                ),
                "project_id": str(request.project_id) if request.project_id else None,
                "credits": int(request.credits),
                "price_card_version": request.price_card_version,
                "spec_key": request.spec_key,
                "metadata": request.metadata,
            },
            write_op=True,
        )
        return LedgerReserveResponse(
            external_reservation_id=str(data["external_reservation_id"]),
            status=str(data.get("status") or "reserved"),
            available_credits=(
                int(data["available_credits"]) if data.get("available_credits") is not None else None
            ),
        )

    async def settle(self, request: LedgerSettleRequest) -> LedgerTerminalResponse:
        ext_id = request.external_reservation_id or str(request.reservation_id)
        data = await self._send(
            "POST",
            f"/v1/reservations/{ext_id}/settle",
            tenant_id=request.tenant_id,
            idempotency_key=request.idempotency_key,
            json_body={
                "actual_credits": int(request.actual_credits),
                "outcome": request.outcome,
                "reason_code": request.reason_code,
            },
            write_op=True,
        )
        return LedgerTerminalResponse(
            external_entry_id=str(data.get("external_entry_id") or ""),
            status=str(data.get("status") or "settled"),
            available_credits=(
                int(data["available_credits"]) if data.get("available_credits") is not None else None
            ),
        )

    async def release(self, request: LedgerReleaseRequest) -> LedgerTerminalResponse:
        ext_id = request.external_reservation_id or str(request.reservation_id)
        data = await self._send(
            "POST",
            f"/v1/reservations/{ext_id}/release",
            tenant_id=request.tenant_id,
            idempotency_key=request.idempotency_key,
            json_body={
                "credits": int(request.credits),
                "outcome": request.outcome,
                "reason_code": request.reason_code,
            },
            write_op=True,
        )
        return LedgerTerminalResponse(
            external_entry_id=str(data.get("external_entry_id") or ""),
            status=str(data.get("status") or "released"),
            available_credits=(
                int(data["available_credits"]) if data.get("available_credits") is not None else None
            ),
        )


def build_points_ledger_port(
    cfg: Settings,
    *,
    local_adapter: LocalPointsLedgerAdapter,
) -> PointsLedgerPort:
    """Factory guaranteeing zero outbound HTTP when Wave-4 lock is closed or URL is blank."""
    if not cfg.store_workflow_live_charge_enabled or not cfg.store_ledger_base_url.strip():
        return local_adapter
    return StoreHttpPointsLedgerAdapter(
        base_url=cfg.store_ledger_base_url,
        auth_token=(
            cfg.store_ledger_auth_token.get_secret_value()
            if cfg.store_ledger_auth_token is not None
            else ""
        ),
        timeout_seconds=cfg.store_ledger_timeout_seconds,
        live_charge_enabled=cfg.store_workflow_live_charge_enabled,
        live_adapter_registered=False,
    )


class FakeStoreLedgerServer:
    """In-process fake Store ledger with fault injection (zero external network)."""

    def __init__(self, *, initial_balances: dict[UUID, int] | None = None) -> None:
        self._balances: dict[str, int] = {
            str(k): int(v) for k, v in (initial_balances or {}).items()
        }
        self._reserved: dict[str, int] = defaultdict(int)
        self._idempotency: dict[str, tuple[str, dict[str, Any]]] = {}
        self._reservations: dict[str, dict[str, Any]] = {}
        self._faults: dict[str, deque[str]] = defaultdict(deque)
        self._calls: dict[str, int] = defaultdict(int)

    def inject_next(self, op: str, fault: str) -> None:
        """Queue a fault ('timeout' | 'connect_error' | 'server_error' | 'bad_json') for op."""
        self._faults[op].append(fault)

    def call_count(self, op: str) -> int:
        return self._calls[op]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/balance"):
            op = "balance"
            self._calls[op] += 1
            fault_resp = self._maybe_fault(op, request)
            if fault_resp is not None:
                return fault_resp
            acct = path.split("/")[-2]
            return httpx.Response(
                200,
                json={
                    "available_credits": self._balances.get(acct, 0),
                    "reserved_credits": self._reserved.get(acct, 0),
                    "reconciling_credits": 0,
                    "updated_at": datetime.now(UTC).isoformat(),
                },
            )

        if request.method == "POST" and path == "/v1/reservations":
            op = "reserve"
            self._calls[op] += 1
            fault_resp = self._maybe_fault(op, request)
            if fault_resp is not None:
                return fault_resp
            raw_body = request.content.decode("utf-8")
            payload = json.loads(raw_body)
            idem = request.headers.get("Idempotency-Key", "")
            if idem in self._idempotency:
                prev_raw, prev_resp = self._idempotency[idem]
                if prev_raw != raw_body:
                    return httpx.Response(
                        409,
                        json={"code": "IDEMPOTENCY_CONFLICT", "detail": "Payload mismatch."},
                    )
                return httpx.Response(200, json=prev_resp)
            acct = str(payload.get("billing_account_id") or payload["tenant_id"])
            credits = int(payload["credits"])
            avail = self._balances.get(acct, 0)
            if credits > avail:
                return httpx.Response(
                    409,
                    json={"code": "INSUFFICIENT_CREDITS", "detail": "Not enough credits."},
                )
            ext_id = f"store-res-{uuid4().hex[:16]}"
            self._balances[acct] = avail - credits
            self._reserved[acct] += credits
            self._reservations[ext_id] = {
                "acct": acct,
                "credits": credits,
                "status": "reserved",
            }
            resp_body = {
                "external_reservation_id": ext_id,
                "status": "reserved",
                "available_credits": self._balances[acct],
            }
            if idem:
                self._idempotency[idem] = (raw_body, resp_body)
            return httpx.Response(200, json=resp_body)

        if request.method == "POST" and path.endswith("/settle"):
            op = "settle"
            self._calls[op] += 1
            fault_resp = self._maybe_fault(op, request)
            if fault_resp is not None:
                return fault_resp
            ext_id = path.split("/")[-2]
            payload = json.loads(request.content.decode("utf-8"))
            res = self._reservations.get(ext_id)
            if res is None:
                return httpx.Response(404, json={"code": "NOT_FOUND", "detail": "Unknown reservation."})
            if res["status"] == "reserved":
                acct = res["acct"]
                actual = int(payload["actual_credits"])
                diff = res["credits"] - actual
                self._reserved[acct] = max(0, self._reserved[acct] - res["credits"])
                self._balances[acct] = self._balances.get(acct, 0) + diff
                res["status"] = "settled"
            return httpx.Response(
                200,
                json={
                    "external_entry_id": f"store-ent-{uuid4().hex[:16]}",
                    "status": "settled",
                    "available_credits": self._balances.get(res["acct"], 0),
                },
            )

        if request.method == "POST" and path.endswith("/release"):
            op = "release"
            self._calls[op] += 1
            fault_resp = self._maybe_fault(op, request)
            if fault_resp is not None:
                return fault_resp
            ext_id = path.split("/")[-2]
            res = self._reservations.get(ext_id)
            if res is None:
                return httpx.Response(404, json={"code": "NOT_FOUND", "detail": "Unknown reservation."})
            if res["status"] == "reserved":
                acct = res["acct"]
                self._reserved[acct] = max(0, self._reserved[acct] - res["credits"])
                self._balances[acct] = self._balances.get(acct, 0) + res["credits"]
                res["status"] = "released"
            return httpx.Response(
                200,
                json={
                    "external_entry_id": f"store-ent-{uuid4().hex[:16]}",
                    "status": "released",
                    "available_credits": self._balances.get(res["acct"], 0),
                },
            )

        return httpx.Response(404, json={"code": "NOT_FOUND", "detail": "Unknown endpoint."})

    def _maybe_fault(self, op: str, request: httpx.Request) -> httpx.Response | None:
        if not self._faults[op]:
            return None
        fault = self._faults[op].popleft()
        if fault == "timeout":
            raise httpx.ReadTimeout("Injected timeout", request=request)
        if fault == "connect_error":
            raise httpx.ConnectError("Injected connect error", request=request)
        if fault == "server_error":
            return httpx.Response(500, json={"code": "INTERNAL_ERROR", "detail": "Injected 500."})
        if fault == "bad_json":
            return httpx.Response(200, content=b"{invalid json")
        return None
