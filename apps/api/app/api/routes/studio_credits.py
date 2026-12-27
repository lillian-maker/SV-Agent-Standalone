"""Seller-facing credits routes matching OpenAPI 3.1 contract (B4 / AD-6)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.billing.local_ledger import LocalPointsLedgerAdapter
from app.adapters.billing.store_ledger import build_points_ledger_port
from app.adapters.db.points_ledger_models import CreditWaiverEntryRecord
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_repository import TenantRepository
from app.api.account_context import AccountContext, get_account_context
from app.api.problems import ApiProblem
from app.domain.studio.cursors import (
    StudioCursorInvalidError,
    decode_cursor,
    encode_cursor,
)
from app.ports.points_ledger import PointsLedgerPortError
from app.settings import settings

router = APIRouter(tags=["credits"])

SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]
AccountContextDependency = Annotated[AccountContext, Depends(get_account_context)]


def _utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


class CreditBalanceOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available_credits: int = Field(ge=0)
    reserved_credits: int = Field(ge=0)
    reconciling_credits: int = Field(ge=0)
    unit_note: str
    manage_url: str | None
    updated_at: str


class ProjectCreditUsageItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    project_title: str
    credits_reserved: int = Field(ge=0)
    credits_settled: int = Field(ge=0)
    credits_released: int = Field(ge=0)
    price_card_version: str | None
    provisional: bool
    is_legacy_unpriced: bool
    last_entry_at: str | None


class ProjectCreditUsagePage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ProjectCreditUsageItem]
    next_cursor: str | None
    has_more: bool


class CreditLedgerEntryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    sequence: int = Field(ge=1)
    project_id: UUID | None
    project_title: str | None
    entry_type: Literal["reserve", "settle", "release"]
    status_label: str
    credits: int = Field(ge=0)
    price_card_version: str
    provisional: bool
    reason_code: str | None
    created_at: str


class CreditLedgerPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CreditLedgerEntryItem]
    next_cursor: str | None
    has_more: bool


@router.get("/api/v1/credits/balance", response_model=CreditBalanceOutput)
async def get_credits_balance(
    session: SessionDependency,
    account_context: AccountContextDependency,
) -> CreditBalanceOutput:
    tenant = await TenantRepository(session).get_tenant(account_context.tenant_id)
    billing_account_id = tenant.billing_account_id if tenant is not None else None
    port = build_points_ledger_port(
        settings,
        local_adapter=LocalPointsLedgerAdapter(
            lambda: session,
            default_limit=settings.local_ledger_default_available_credits,
        ),
    )
    try:
        snapshot = await port.get_balance(
            tenant_id=account_context.tenant_id,
            billing_account_id=billing_account_id,
        )
    except PointsLedgerPortError as exc:
        raise ApiProblem(
            status=503,
            code="CREDITS_LEDGER_UNAVAILABLE",
            title="Credits balance unavailable",
            detail="Unable to retrieve balance right now. Please try again shortly.",
        ) from exc

    manage_url = settings.studio_billing_manage_url.strip() or None
    return CreditBalanceOutput(
        available_credits=int(snapshot.available_credits),
        reserved_credits=int(snapshot.reserved_credits),
        reconciling_credits=int(snapshot.reconciling_credits),
        unit_note="1 点 = ¥0.1（整数点数口径）",
        manage_url=manage_url,
        updated_at=_utc_iso(snapshot.updated_at) or "",
    )


@router.get("/api/v1/credits/projects-usage", response_model=ProjectCreditUsagePage)
async def list_credits_projects_usage(
    session: SessionDependency,
    account_context: AccountContextDependency,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")] = None,
) -> ProjectCreditUsagePage:
    offset_key: str | None = None
    if cursor:
        try:
            payload = decode_cursor(cursor)
            raw_pid = payload.get("project_id")
            if isinstance(raw_pid, str) and raw_pid:
                offset_key = raw_pid
        except StudioCursorInvalidError as exc:
            raise ApiProblem(
                status=422,
                code="CURSOR_INVALID",
                title="Invalid cursor",
                detail=str(exc),
            ) from exc

    repo = PointsLedgerRepository(session, tenant_id=account_context.tenant_id)
    rows = await repo.list_tenant_project_usage(month=month)
    # Subtract waived & frozen_daily_cap credits from seller-facing settled counts.
    waivers_by_project: dict[UUID, tuple[int, int]] = {}
    for w in await session.scalars(
        select(CreditWaiverEntryRecord).where(
            CreditWaiverEntryRecord.tenant_id == account_context.tenant_id
        )
    ):
        if w.project_id is None:
            continue
        wv, fr = waivers_by_project.get(w.project_id, (0, 0))
        if w.waiver_status == "waived":
            wv += int(w.credits)
        elif w.waiver_status == "frozen_daily_cap":
            fr += int(w.credits)
        waivers_by_project[w.project_id] = (wv, fr)

    if offset_key is not None:
        idx = next(
            (i for i, item in enumerate(rows) if str(item.project_id) == offset_key),
            None,
        )
        rows = rows[idx + 1 :] if idx is not None else []

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items: list[ProjectCreditUsageItem] = []
    for row in page_rows:
        wv_credits, fr_credits = waivers_by_project.get(row.project_id, (0, 0))
        net_settled = max(0, int(row.credits_settled) - wv_credits - fr_credits)
        released_total = int(row.credits_released) + wv_credits
        reserved_total = int(row.credits_reserved_active) + fr_credits
        version = row.price_card_versions[-1] if row.price_card_versions else None
        is_provisional = bool(
            version is not None
            and version.startswith(("sell-provisional", "synthetic-"))
        )
        items.append(
            ProjectCreditUsageItem(
                project_id=row.project_id,
                project_title=row.project_title,
                credits_reserved=reserved_total,
                credits_settled=net_settled,
                credits_released=released_total,
                price_card_version=version,
                provisional=False if row.is_legacy_unpriced else is_provisional,
                is_legacy_unpriced=row.is_legacy_unpriced,
                last_entry_at=_utc_iso(row.last_entry_at),
            )
        )
    next_cursor = (
        encode_cursor({"project_id": str(page_rows[-1].project_id)})
        if has_more and page_rows
        else None
    )
    return ProjectCreditUsagePage(items=items, next_cursor=next_cursor, has_more=has_more)


@router.get("/api/v1/credits/ledger", response_model=CreditLedgerPage)
async def list_credits_ledger(
    session: SessionDependency,
    account_context: AccountContextDependency,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    project_id: Annotated[UUID | None, Query()] = None,
    entry_type: Annotated[Literal["reserve", "settle", "release"] | None, Query()] = None,
) -> CreditLedgerPage:
    after_seq: int | None = None
    if cursor:
        try:
            payload = decode_cursor(cursor)
            raw_seq = payload.get("sequence")
            if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) and raw_seq >= 1:
                after_seq = raw_seq
            else:
                raise StudioCursorInvalidError("Cursor missing integer sequence.")
        except StudioCursorInvalidError as exc:
            raise ApiProblem(
                status=422,
                code="CURSOR_INVALID",
                title="Invalid cursor",
                detail=str(exc),
            ) from exc

    repo = PointsLedgerRepository(session, tenant_id=account_context.tenant_id)
    rows = await repo.list_seller_ledger_entries(
        project_id=project_id,
        entry_type=entry_type,
        after_sequence=after_seq,
        limit=limit,
    )
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    items = [
        CreditLedgerEntryItem(
            id=item["id"],
            sequence=int(item["sequence"]),
            project_id=item["project_id"],
            project_title=item["project_title"],
            entry_type=item["entry_type"],
            status_label=item["status_label"],
            credits=int(item["credits"]),
            price_card_version=str(item["price_card_version"]),
            provisional=bool(item["provisional"]),
            reason_code=item["reason_code"],
            created_at=_utc_iso(item["created_at"]) or "",
        )
        for item in page_rows
    ]
    next_cursor = (
        encode_cursor({"sequence": int(page_rows[-1]["sequence"])})
        if has_more and page_rows
        else None
    )
    return CreditLedgerPage(items=items, next_cursor=next_cursor, has_more=has_more)
