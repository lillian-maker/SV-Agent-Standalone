"""Unified tenant quota policy, timezone window accounting, and enforcement (B8 / AD-11)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.batch_quota_models import (
    TenantQuotaAuditEventRecord,
    TenantQuotaPolicyRecord,
)
from app.adapters.db.points_ledger_repository import PointsLedgerRepository
from app.adapters.db.tenant_quota_repository import TenantQuotaRepository
from app.observability.metrics import METRICS_REGISTRY
from app.ports.tenant_quota import (
    EffectiveTenantQuota,
    QuotaExceededError,
    QuotaUsageSnapshot,
    TenantQuotaOverrideCommand,
)
from app.settings import settings


def _resolve_timezone(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise ValueError(f"Unknown quota timezone: {tz_name!r}") from exc


def compute_daily_window(
    now_utc: datetime, tz_name: str
) -> tuple[datetime, datetime, int]:
    """Return (start_utc, end_utc, retry_after_seconds) for the local calendar day."""
    tz = _resolve_timezone(tz_name)
    ref = now_utc.astimezone(UTC) if now_utc.tzinfo else now_utc.replace(tzinfo=UTC)
    local_now = ref.astimezone(tz)
    local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    local_end = local_start + timedelta(days=1)
    start_utc = local_start.astimezone(UTC)
    end_utc = local_end.astimezone(UTC)
    retry_after = max(1, math.ceil((end_utc - ref).total_seconds()))
    return start_utc, end_utc, retry_after


def compute_monthly_window(
    now_utc: datetime, tz_name: str
) -> tuple[datetime, datetime, int]:
    """Return (start_utc, end_utc, retry_after_seconds) for the local calendar month."""
    tz = _resolve_timezone(tz_name)
    ref = now_utc.astimezone(UTC) if now_utc.tzinfo else now_utc.replace(tzinfo=UTC)
    local_now = ref.astimezone(tz)
    local_start = local_now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if local_start.month == 12:
        local_end = local_start.replace(year=local_start.year + 1, month=1)
    else:
        local_end = local_start.replace(month=local_start.month + 1)
    start_utc = local_start.astimezone(UTC)
    end_utc = local_end.astimezone(UTC)
    retry_after = max(1, math.ceil((end_utc - ref).total_seconds()))
    return start_utc, end_utc, retry_after


def _policy_to_dict(record: TenantQuotaPolicyRecord | None) -> dict[str, Any] | None:
    if record is None:
        return None
    return {
        "policy_id": str(record.id),
        "sequence": record.sequence,
        "quota_timezone": record.quota_timezone,
        "daily_credit_limit": record.daily_credit_limit,
        "monthly_credit_limit": record.monthly_credit_limit,
        "single_run_credit_limit": record.single_run_credit_limit,
        "batch_credit_limit": record.batch_credit_limit,
        "max_variants_per_batch": record.max_variants_per_batch,
        "max_concurrent_projects": record.max_concurrent_projects,
        "max_concurrent_shots": record.max_concurrent_shots,
        "source": record.source,
        "updated_by": record.updated_by,
        "reason": record.reason,
        "created_at": record.created_at.isoformat(),
    }


def _record_quota_reject(reason: str, channel: str) -> None:
    METRICS_REGISTRY.inc_quota_rejected(reason=reason, channel=channel)


class TenantQuotaService:
    def __init__(self, session: AsyncSession, *, tenant_id: UUID) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._repo = TenantQuotaRepository(session, tenant_id=tenant_id)

    async def get_effective_quota(self) -> EffectiveTenantQuota:
        latest = await self._repo.get_latest_policy()
        tz = (
            latest.quota_timezone
            if latest is not None and latest.quota_timezone
            else settings.quota_timezone
        )
        return EffectiveTenantQuota(
            tenant_id=self._tenant_id,
            quota_timezone=tz,
            daily_credit_limit=(
                latest.daily_credit_limit
                if latest is not None and latest.daily_credit_limit is not None
                else settings.quota_default_daily_credits
            ),
            monthly_credit_limit=(
                latest.monthly_credit_limit
                if latest is not None and latest.monthly_credit_limit is not None
                else settings.quota_default_monthly_credits
            ),
            single_run_credit_limit=(
                latest.single_run_credit_limit
                if latest is not None and latest.single_run_credit_limit is not None
                else settings.quota_default_single_run_credits
            ),
            batch_credit_limit=(
                latest.batch_credit_limit
                if latest is not None and latest.batch_credit_limit is not None
                else settings.quota_default_batch_credits
            ),
            max_variants_per_batch=(
                latest.max_variants_per_batch
                if latest is not None and latest.max_variants_per_batch is not None
                else settings.quota_default_max_variants_per_batch
            ),
            max_concurrent_projects=(
                latest.max_concurrent_projects
                if latest is not None and latest.max_concurrent_projects is not None
                else settings.quota_default_max_concurrent_projects
            ),
            max_concurrent_shots=(
                latest.max_concurrent_shots
                if latest is not None and latest.max_concurrent_shots is not None
                else settings.quota_default_max_concurrent_shots
            ),
            source="tenant_override" if latest is not None else "default",
            policy_sequence=latest.sequence if latest is not None else 0,
            policy_id=latest.id if latest is not None else None,
            updated_by=latest.updated_by if latest is not None else None,
            updated_at=latest.created_at if latest is not None else None,
        )

    async def get_usage_snapshot(
        self,
        *,
        now: datetime | None = None,
        pricing_kind: str | None = None,
    ) -> QuotaUsageSnapshot:
        current = now or datetime.now(UTC)
        effective = await self.get_effective_quota()
        d_start, d_end, d_retry = compute_daily_window(current, effective.quota_timezone)
        m_start, m_end, m_retry = compute_monthly_window(current, effective.quota_timezone)
        d_active, d_settled = await self._repo.get_window_credit_usage(
            window_start=d_start, window_end=d_end, pricing_kind=pricing_kind
        )
        m_active, m_settled = await self._repo.get_window_credit_usage(
            window_start=m_start, window_end=m_end, pricing_kind=pricing_kind
        )
        active_projects = await self._repo.count_active_projects()
        active_shots = await self._repo.count_active_shots()
        return QuotaUsageSnapshot(
            effective=effective,
            daily_used_credits=d_active + d_settled,
            daily_window_start=d_start,
            daily_window_end=d_end,
            daily_retry_after_seconds=d_retry,
            monthly_used_credits=m_active + m_settled,
            monthly_window_start=m_start,
            monthly_window_end=m_end,
            monthly_retry_after_seconds=m_retry,
            active_projects=active_projects,
            active_shots=active_shots,
        )

    async def enforce_credit_quotas(
        self,
        *,
        required_credits: int,
        project_id: UUID | None = None,
        is_batch: bool = False,
        channel: str = "studio",
        now: datetime | None = None,
        pricing_kind: str | None = None,
        single_run_override_used: int | None = None,
    ) -> QuotaUsageSnapshot:
        """Enforce single-run, daily, and monthly credit quotas.

        Caller MUST hold the tenant points account row lock (`lock_tenant_account()`)
        for atomic check-and-reserve under concurrent requests.
        """
        current = now or datetime.now(UTC)
        effective = await self.get_effective_quota()
        d_start, d_end, d_retry = compute_daily_window(current, effective.quota_timezone)
        m_start, m_end, m_retry = compute_monthly_window(current, effective.quota_timezone)
        d_active, d_settled = await self._repo.get_window_credit_usage(
            window_start=d_start, window_end=d_end, pricing_kind=pricing_kind
        )
        m_active, m_settled = await self._repo.get_window_credit_usage(
            window_start=m_start, window_end=m_end, pricing_kind=pricing_kind
        )
        daily_used = d_active + d_settled
        monthly_used = m_active + m_settled

        if required_credits > 0:
            if is_batch:
                if required_credits > effective.batch_credit_limit:
                    _record_quota_reject("batch_credits", channel)
                    raise QuotaExceededError(
                        "QUOTA_BATCH_CREDITS_EXCEEDED",
                        (
                            f"Batch requires {required_credits} credits, exceeding "
                            f"tenant batch limit {effective.batch_credit_limit}."
                        ),
                        http_status=429,
                        limit=effective.batch_credit_limit,
                        used=0,
                        requested=required_credits,
                        window_timezone=effective.quota_timezone,
                    )
            else:
                proj_used = (
                    single_run_override_used
                    if single_run_override_used is not None
                    else (
                        await self._repo.get_project_credit_usage(project_id)
                        if project_id is not None
                        else 0
                    )
                )
                if proj_used + required_credits > effective.single_run_credit_limit:
                    _record_quota_reject("single_run_credits", channel)
                    raise QuotaExceededError(
                        "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED",
                        (
                            f"Single run credits {proj_used + required_credits} exceed "
                            f"tenant single-run limit {effective.single_run_credit_limit}."
                        ),
                        http_status=429,
                        limit=effective.single_run_credit_limit,
                        used=proj_used,
                        requested=required_credits,
                        window_timezone=effective.quota_timezone,
                    )

            if daily_used + required_credits > effective.daily_credit_limit:
                _record_quota_reject("daily_credits", channel)
                raise QuotaExceededError(
                    "QUOTA_DAILY_CREDITS_EXCEEDED",
                    (
                        f"Daily credits {daily_used + required_credits} exceed "
                        f"limit {effective.daily_credit_limit} ({effective.quota_timezone})."
                    ),
                    http_status=429,
                    retry_after_seconds=d_retry,
                    limit=effective.daily_credit_limit,
                    used=daily_used,
                    requested=required_credits,
                    window_timezone=effective.quota_timezone,
                    window_resets_at=d_end,
                )

            if monthly_used + required_credits > effective.monthly_credit_limit:
                _record_quota_reject("monthly_credits", channel)
                raise QuotaExceededError(
                    "QUOTA_MONTHLY_CREDITS_EXCEEDED",
                    (
                        f"Monthly credits {monthly_used + required_credits} exceed "
                        f"limit {effective.monthly_credit_limit} ({effective.quota_timezone})."
                    ),
                    http_status=429,
                    retry_after_seconds=m_retry,
                    limit=effective.monthly_credit_limit,
                    used=monthly_used,
                    requested=required_credits,
                    window_timezone=effective.quota_timezone,
                    window_resets_at=m_end,
                )

        active_projects = await self._repo.count_active_projects()
        active_shots = await self._repo.count_active_shots()
        return QuotaUsageSnapshot(
            effective=effective,
            daily_used_credits=daily_used,
            daily_window_start=d_start,
            daily_window_end=d_end,
            daily_retry_after_seconds=d_retry,
            monthly_used_credits=monthly_used,
            monthly_window_start=m_start,
            monthly_window_end=m_end,
            monthly_retry_after_seconds=m_retry,
            active_projects=active_projects,
            active_shots=active_shots,
        )

    async def enforce_included_operation_quota(
        self,
        *,
        project_id: UUID | None = None,
        channel: str = "studio",
        now: datetime | None = None,
        pricing_kind: str | None = None,
    ) -> QuotaUsageSnapshot:
        """Block 0-credit :included operations when B8 credit quotas are 0 or exhausted.

        In B8 semantics (test_b8_quotas_and_concurrency.py / tenant_quotas.py),
        limit=0 strictly means FORBIDDEN (never unlimited).
        Caller MUST hold the tenant points account row lock (`lock_tenant_account()`).
        """
        current = now or datetime.now(UTC)
        effective = await self.get_effective_quota()
        d_start, d_end, d_retry = compute_daily_window(current, effective.quota_timezone)
        m_start, m_end, m_retry = compute_monthly_window(current, effective.quota_timezone)
        d_active, d_settled = await self._repo.get_window_credit_usage(
            window_start=d_start, window_end=d_end, pricing_kind=pricing_kind
        )
        m_active, m_settled = await self._repo.get_window_credit_usage(
            window_start=m_start, window_end=m_end, pricing_kind=pricing_kind
        )
        daily_used = d_active + d_settled
        monthly_used = m_active + m_settled

        if effective.single_run_credit_limit == 0:
            _record_quota_reject("single_run_credits", channel)
            raise QuotaExceededError(
                "QUOTA_SINGLE_RUN_CREDITS_EXCEEDED",
                "Tenant single-run credit limit is 0; generation is disabled.",
                http_status=429,
                limit=0,
                used=0,
                requested=0,
                window_timezone=effective.quota_timezone,
            )
        if effective.daily_credit_limit == 0 or daily_used >= effective.daily_credit_limit:
            _record_quota_reject("daily_credits", channel)
            raise QuotaExceededError(
                "QUOTA_DAILY_CREDITS_EXCEEDED",
                (
                    f"Daily credits {daily_used} have reached tenant limit "
                    f"{effective.daily_credit_limit} ({effective.quota_timezone})."
                ),
                http_status=429,
                retry_after_seconds=d_retry,
                limit=effective.daily_credit_limit,
                used=daily_used,
                requested=0,
                window_timezone=effective.quota_timezone,
                window_resets_at=d_end,
            )
        if effective.monthly_credit_limit == 0 or monthly_used >= effective.monthly_credit_limit:
            _record_quota_reject("monthly_credits", channel)
            raise QuotaExceededError(
                "QUOTA_MONTHLY_CREDITS_EXCEEDED",
                (
                    f"Monthly credits {monthly_used} have reached tenant limit "
                    f"{effective.monthly_credit_limit} ({effective.quota_timezone})."
                ),
                http_status=429,
                retry_after_seconds=m_retry,
                limit=effective.monthly_credit_limit,
                used=monthly_used,
                requested=0,
                window_timezone=effective.quota_timezone,
                window_resets_at=m_end,
            )

        active_projects = await self._repo.count_active_projects()
        active_shots = await self._repo.count_active_shots()
        return QuotaUsageSnapshot(
            effective=effective,
            daily_used_credits=daily_used,
            daily_window_start=d_start,
            daily_window_end=d_end,
            daily_retry_after_seconds=d_retry,
            monthly_used_credits=monthly_used,
            monthly_window_start=m_start,
            monthly_window_end=m_end,
            monthly_retry_after_seconds=m_retry,
            active_projects=active_projects,
            active_shots=active_shots,
        )

    async def enforce_batch_variant_limit(
        self, variant_count: int, *, channel: str = "studio"
    ) -> EffectiveTenantQuota:
        effective = await self.get_effective_quota()
        if variant_count > effective.max_variants_per_batch:
            _record_quota_reject("batch_variants", channel)
            raise QuotaExceededError(
                "QUOTA_BATCH_VARIANTS_EXCEEDED",
                (
                    f"Batch requests {variant_count} variants, exceeding "
                    f"limit {effective.max_variants_per_batch}."
                ),
                http_status=422,
                limit=effective.max_variants_per_batch,
                used=0,
                requested=variant_count,
            )
        return effective

    async def enforce_concurrent_projects(
        self,
        *,
        additional: int = 1,
        exclude_project_id: UUID | None = None,
        channel: str = "studio",
    ) -> int:
        effective = await self.get_effective_quota()
        active = await self._repo.count_active_projects(exclude_project_id=exclude_project_id)
        if active + additional > effective.max_concurrent_projects:
            _record_quota_reject("concurrent_projects", channel)
            raise QuotaExceededError(
                "CONCURRENT_PROJECT_LIMIT_REACHED",
                (
                    f"Tenant has {active} active projects; adding {additional} exceeds "
                    f"limit {effective.max_concurrent_projects}."
                ),
                http_status=429,
                retry_after_seconds=10,
                limit=effective.max_concurrent_projects,
                used=active,
                requested=additional,
            )
        return active

    async def enforce_concurrent_shots(
        self,
        *,
        additional: int = 1,
        exclude_shot_version_id: UUID | None = None,
        channel: str = "studio",
    ) -> int:
        effective = await self.get_effective_quota()
        active = await self._repo.count_active_shots(
            exclude_shot_version_id=exclude_shot_version_id
        )
        if active + additional > effective.max_concurrent_shots:
            _record_quota_reject("concurrent_shots", channel)
            raise QuotaExceededError(
                "QUOTA_CONCURRENT_SHOTS_EXCEEDED",
                (
                    f"Tenant has {active} active shots; adding {additional} exceeds "
                    f"limit {effective.max_concurrent_shots}."
                ),
                http_status=429,
                retry_after_seconds=5,
                limit=effective.max_concurrent_shots,
                used=active,
                requested=additional,
            )
        return active

    async def enforce_mcp_monthly_budget(
        self,
        *,
        tenant_monthly_budget: int,
        required_credits: int,
        now: datetime | None = None,
    ) -> None:
        """Enforce MCP principal.monthly_credit_budget against MCP-channel monthly usage only.

        Per-key budget is checked separately via `mcp_key_monthly_usage`.
        Full-channel tenant daily/monthly limits are checked via `enforce_credit_quotas`.
        """
        current = now or datetime.now(UTC)
        effective = await self.get_effective_quota()
        m_start, m_end, m_retry = compute_monthly_window(current, effective.quota_timezone)
        utc_month = current.astimezone(UTC).strftime("%Y-%m")
        monthly_used = await self._repo.get_mcp_channel_monthly_usage(
            window_start=m_start,
            window_end=m_end,
            utc_month=utc_month,
        )
        cap = tenant_monthly_budget
        if required_credits > 0 and monthly_used + required_credits > cap:
            _record_quota_reject("mcp_monthly_budget", "mcp")
            raise QuotaExceededError(
                "TENANT_MONTHLY_CREDIT_QUOTA_EXCEEDED",
                (
                    f"MCP monthly credits {monthly_used + required_credits} exceed "
                    f"MCP monthly budget {cap} ({effective.quota_timezone})."
                ),
                http_status=409,
                retry_after_seconds=m_retry,
                limit=cap,
                used=monthly_used,
                requested=required_credits,
                window_timezone=effective.quota_timezone,
                window_resets_at=m_end,
            )

    async def set_tenant_quota_override(
        self,
        command: TenantQuotaOverrideCommand,
        *,
        actor_id: str,
        actor_channel: str,
        now: datetime | None = None,
    ) -> tuple[EffectiveTenantQuota, TenantQuotaAuditEventRecord]:
        """Append a new immutable quota policy version and record an audit event."""
        if command.quota_timezone is not None:
            _resolve_timezone(command.quota_timezone)
        for field_name, val, min_val in (
            ("daily_credit_limit", command.daily_credit_limit, 0),
            ("monthly_credit_limit", command.monthly_credit_limit, 0),
            ("single_run_credit_limit", command.single_run_credit_limit, 0),
            ("batch_credit_limit", command.batch_credit_limit, 0),
            ("max_variants_per_batch", command.max_variants_per_batch, 1),
            ("max_concurrent_projects", command.max_concurrent_projects, 1),
            ("max_concurrent_shots", command.max_concurrent_shots, 1),
        ):
            if val is not None and (isinstance(val, bool) or val < min_val):
                raise ValueError(f"{field_name} must be an integer >= {min_val}.")

        current = now or datetime.now(UTC)
        # Serialize overrides via the tenant points account row lock.
        await PointsLedgerRepository(
            self._session, tenant_id=self._tenant_id
        ).lock_tenant_account()
        prev = await self._repo.get_latest_policy()
        next_seq = (prev.sequence + 1) if prev is not None else 1
        policy = TenantQuotaPolicyRecord(
            id=uuid4(),
            tenant_id=self._tenant_id,
            sequence=next_seq,
            quota_timezone=(
                command.quota_timezone
                if command.quota_timezone is not None
                else (prev.quota_timezone if prev is not None else None)
            ),
            daily_credit_limit=(
                command.daily_credit_limit
                if command.daily_credit_limit is not None
                else (prev.daily_credit_limit if prev is not None else None)
            ),
            monthly_credit_limit=(
                command.monthly_credit_limit
                if command.monthly_credit_limit is not None
                else (prev.monthly_credit_limit if prev is not None else None)
            ),
            single_run_credit_limit=(
                command.single_run_credit_limit
                if command.single_run_credit_limit is not None
                else (prev.single_run_credit_limit if prev is not None else None)
            ),
            batch_credit_limit=(
                command.batch_credit_limit
                if command.batch_credit_limit is not None
                else (prev.batch_credit_limit if prev is not None else None)
            ),
            max_variants_per_batch=(
                command.max_variants_per_batch
                if command.max_variants_per_batch is not None
                else (prev.max_variants_per_batch if prev is not None else None)
            ),
            max_concurrent_projects=(
                command.max_concurrent_projects
                if command.max_concurrent_projects is not None
                else (prev.max_concurrent_projects if prev is not None else None)
            ),
            max_concurrent_shots=(
                command.max_concurrent_shots
                if command.max_concurrent_shots is not None
                else (prev.max_concurrent_shots if prev is not None else None)
            ),
            source="tenant_override",
            updated_by=actor_id[:128],
            reason=command.reason.strip()[:1000],
            created_at=current,
        )
        await self._repo.append_policy(policy)
        audit = TenantQuotaAuditEventRecord(
            id=uuid4(),
            tenant_id=self._tenant_id,
            policy_id=policy.id,
            actor_id=actor_id[:128],
            actor_channel=actor_channel[:32],
            action="tenant_quota_policy_updated",
            previous_policy=_policy_to_dict(prev),
            new_policy=_policy_to_dict(policy) or {},
            reason=command.reason.strip()[:1000],
            created_at=current,
        )
        await self._repo.append_audit_event(audit)
        effective = await self.get_effective_quota()
        return effective, audit
