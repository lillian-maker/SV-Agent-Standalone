"""Tenant quota read route (web) and governance override route (desktop/ops only) (B8 / AD-11)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.api.account_context import AccountContextDependency
from app.api.problems import ApiProblem
from app.application.tenant_quotas import TenantQuotaService
from app.ports.tenant_quota import TenantQuotaOverrideCommand

router = APIRouter(tags=["credits"])


class TenantQuotaStatusOutput(BaseModel):
    """Matches docs/product/studio/api-contract.openapi.yaml TenantQuotaStatusOutput."""

    model_config = ConfigDict(extra="forbid")

    quota_timezone: str
    daily_credit_limit: int = Field(ge=0)
    daily_credits_used: int = Field(ge=0)
    monthly_credit_limit: int = Field(ge=0)
    monthly_credits_used: int = Field(ge=0)
    single_run_credit_limit: int = Field(ge=0)
    batch_credit_limit: int = Field(ge=0)
    max_variants_per_batch: int = Field(ge=1)
    max_concurrent_projects: int = Field(ge=1)
    active_concurrent_projects: int = Field(ge=0)
    max_concurrent_shots: int = Field(ge=1)
    active_concurrent_shots: int = Field(ge=0)
    policy_source: str


class QuotaLimitsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    daily_credits: int
    monthly_credits: int
    single_run_credits: int
    batch_credits: int
    max_variants_per_batch: int
    max_concurrent_projects: int
    max_concurrent_shots: int


class TenantQuotaOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
    quota_timezone: str | None = Field(default=None, max_length=64)
    daily_credit_limit: int | None = Field(default=None, ge=0, le=100_000_000)
    monthly_credit_limit: int | None = Field(default=None, ge=0, le=1_000_000_000)
    single_run_credit_limit: int | None = Field(default=None, ge=0, le=100_000_000)
    batch_credit_limit: int | None = Field(default=None, ge=0, le=100_000_000)
    max_variants_per_batch: int | None = Field(default=None, ge=1, le=100)
    max_concurrent_projects: int | None = Field(default=None, ge=1, le=100)
    max_concurrent_shots: int | None = Field(default=None, ge=1, le=200)
    reason: str = Field(default="", max_length=1000)


class TenantQuotaOverrideResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    policy_id: str
    policy_sequence: int
    audit_event_id: str
    policy_source: str
    timezone: str
    limits: QuotaLimitsOut


@router.get(
    "/api/v1/studio/quotas",
    response_model=TenantQuotaStatusOutput,
)
async def get_studio_quotas(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> TenantQuotaStatusOutput:
    snapshot = await TenantQuotaService(
        session, tenant_id=account_context.tenant_id
    ).get_usage_snapshot()
    eff = snapshot.effective
    return TenantQuotaStatusOutput(
        quota_timezone=eff.quota_timezone,
        daily_credit_limit=eff.daily_credit_limit,
        daily_credits_used=snapshot.daily_used_credits,
        monthly_credit_limit=eff.monthly_credit_limit,
        monthly_credits_used=snapshot.monthly_used_credits,
        single_run_credit_limit=eff.single_run_credit_limit,
        batch_credit_limit=eff.batch_credit_limit,
        max_variants_per_batch=eff.max_variants_per_batch,
        max_concurrent_projects=eff.max_concurrent_projects,
        active_concurrent_projects=snapshot.active_projects,
        max_concurrent_shots=eff.max_concurrent_shots,
        active_concurrent_shots=snapshot.active_shots,
        policy_source=eff.source,
    )


@router.put(
    "/api/v1/governance/tenants/quotas",
    response_model=TenantQuotaOverrideResponse,
)
async def update_tenant_quota_policy(
    payload: TenantQuotaOverrideRequest,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    account_context: AccountContextDependency,
) -> TenantQuotaOverrideResponse:
    """Governance-only append-only tenant quota override (desktop bearer + governance role).

    HTTP callers may ONLY update their own tenant (cross-tenant -> 404) and may ONLY tighten
    limits to <= platform defaults (raising above defaults requires ops CLI -> 403).
    """
    from app.settings import settings

    principal = getattr(request.state, "auth_principal", None)
    channel = str(getattr(principal, "channel", "") or "").strip()
    actor_id = str(
        getattr(principal, "actor_id", None)
        or getattr(principal, "user_id", None)
        or "governance"
    )
    if channel == "web_cookie":
        raise ApiProblem(
            status=403,
            code="ROLE_FORBIDDEN",
            title="Channel forbidden",
            detail="Tenant quota overrides cannot be performed via web cookie session.",
        )
    if payload.tenant_id != account_context.tenant_id:
        raise ApiProblem(
            status=404,
            code="NOT_FOUND",
            title="Tenant not found",
            detail="Tenant quota policy not found.",
        )

    # Round 2 M-3: HTTP governance route may NOT change quota_timezone.
    if payload.quota_timezone is not None:
        raise ApiProblem(
            status=403,
            code="ROLE_FORBIDDEN",
            title="Timezone override requires ops CLI",
            detail="quota_timezone cannot be modified via HTTP governance route; use reconciler set-tenant-quota CLI.",
        )

    try:
        async with session.begin():
            with tenant_scope(account_context.tenant_id):
                q_svc = TenantQuotaService(session, tenant_id=account_context.tenant_id)
                # Round 2 M-3: tighten relative to min(current_effective, platform_default) so ops
                # overrides stricter than defaults can NEVER be loosened via HTTP.
                current_eff = await q_svc.get_effective_quota()
                tighten_bounds = (
                    (
                        "daily_credit_limit",
                        payload.daily_credit_limit,
                        min(current_eff.daily_credit_limit, settings.quota_default_daily_credits),
                    ),
                    (
                        "monthly_credit_limit",
                        payload.monthly_credit_limit,
                        min(
                            current_eff.monthly_credit_limit,
                            settings.quota_default_monthly_credits,
                        ),
                    ),
                    (
                        "single_run_credit_limit",
                        payload.single_run_credit_limit,
                        min(
                            current_eff.single_run_credit_limit,
                            settings.quota_default_single_run_credits,
                        ),
                    ),
                    (
                        "batch_credit_limit",
                        payload.batch_credit_limit,
                        min(current_eff.batch_credit_limit, settings.quota_default_batch_credits),
                    ),
                    (
                        "max_variants_per_batch",
                        payload.max_variants_per_batch,
                        min(
                            current_eff.max_variants_per_batch,
                            settings.quota_default_max_variants_per_batch,
                        ),
                    ),
                    (
                        "max_concurrent_projects",
                        payload.max_concurrent_projects,
                        min(
                            current_eff.max_concurrent_projects,
                            settings.quota_default_max_concurrent_projects,
                        ),
                    ),
                    (
                        "max_concurrent_shots",
                        payload.max_concurrent_shots,
                        min(
                            current_eff.max_concurrent_shots,
                            settings.quota_default_max_concurrent_shots,
                        ),
                    ),
                )
                exceeded_fields = [
                    f"{name} ({val} > allowed {allowed_val})"
                    for name, val, allowed_val in tighten_bounds
                    if val is not None and val > allowed_val
                ]
                if exceeded_fields:
                    raise ApiProblem(
                        status=403,
                        code="ROLE_FORBIDDEN",
                        title="Quota increase requires ops CLI",
                        detail=(
                            "HTTP governance route may only tighten limits relative to current effective "
                            "policy and platform defaults; use reconciler set-tenant-quota CLI to raise: "
                            + ", ".join(exceeded_fields)
                        ),
                    )
                cmd = TenantQuotaOverrideCommand(
                    quota_timezone=payload.quota_timezone,
                    daily_credit_limit=payload.daily_credit_limit,
                    monthly_credit_limit=payload.monthly_credit_limit,
                    single_run_credit_limit=payload.single_run_credit_limit,
                    batch_credit_limit=payload.batch_credit_limit,
                    max_variants_per_batch=payload.max_variants_per_batch,
                    max_concurrent_projects=payload.max_concurrent_projects,
                    max_concurrent_shots=payload.max_concurrent_shots,
                    reason=payload.reason,
                )
                effective, audit = await q_svc.set_tenant_quota_override(
                    cmd,
                    actor_id=actor_id,
                    actor_channel=channel or "desktop_bearer",
                )
    except ValueError as exc:
        raise ApiProblem(
            status=422,
            code="INVALID_REQUEST",
            title="Invalid quota override",
            detail=str(exc),
        ) from exc

    return TenantQuotaOverrideResponse(
        tenant_id=str(account_context.tenant_id),
        policy_id=str(effective.policy_id),
        policy_sequence=effective.policy_sequence,
        audit_event_id=str(audit.id),
        policy_source=effective.source,
        timezone=effective.quota_timezone,
        limits=QuotaLimitsOut(
            daily_credits=effective.daily_credit_limit,
            monthly_credits=effective.monthly_credit_limit,
            single_run_credits=effective.single_run_credit_limit,
            batch_credits=effective.batch_credit_limit,
            max_variants_per_batch=effective.max_variants_per_batch,
            max_concurrent_projects=effective.max_concurrent_projects,
            max_concurrent_shots=effective.max_concurrent_shots,
        ),
    )
