"""Ports, value objects, and errors for unified tenant quotas (B8 / AD-11)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID


class QuotaExceededError(Exception):
    """Raised when a tenant or caller exceeds a configured credit, batch, or concurrency quota."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 429,
        retry_after_seconds: int | None = None,
        limit: int | None = None,
        used: int | None = None,
        requested: int | None = None,
        window_timezone: str | None = None,
        window_resets_at: datetime | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.retry_after_seconds = retry_after_seconds
        self.limit = limit
        self.used = used
        self.requested = requested
        self.window_timezone = window_timezone
        self.window_resets_at = window_resets_at

    def to_details(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "limit": self.limit,
            "used": self.used,
            "requested": self.requested,
        }
        if self.retry_after_seconds is not None:
            payload["retry_after_seconds"] = self.retry_after_seconds
        if self.window_timezone:
            payload["window_timezone"] = self.window_timezone
        if self.window_resets_at is not None:
            payload["window_resets_at"] = self.window_resets_at.isoformat()
        return payload


@dataclass(frozen=True, slots=True)
class EffectiveTenantQuota:
    tenant_id: UUID
    quota_timezone: str
    daily_credit_limit: int
    monthly_credit_limit: int
    single_run_credit_limit: int
    batch_credit_limit: int
    max_variants_per_batch: int
    max_concurrent_projects: int
    max_concurrent_shots: int
    source: str  # "default" | "tenant_override"
    policy_sequence: int = 0
    policy_id: UUID | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class QuotaUsageSnapshot:
    effective: EffectiveTenantQuota
    daily_used_credits: int
    daily_window_start: datetime
    daily_window_end: datetime
    daily_retry_after_seconds: int
    monthly_used_credits: int
    monthly_window_start: datetime
    monthly_window_end: datetime
    monthly_retry_after_seconds: int
    active_projects: int
    active_shots: int

    def to_dict(self) -> dict[str, Any]:
        eff = self.effective
        return {
            "timezone": eff.quota_timezone,
            "policy_source": eff.source,
            "policy_sequence": eff.policy_sequence,
            "limits": {
                "daily_credits": eff.daily_credit_limit,
                "monthly_credits": eff.monthly_credit_limit,
                "single_run_credits": eff.single_run_credit_limit,
                "batch_credits": eff.batch_credit_limit,
                "max_variants_per_batch": eff.max_variants_per_batch,
                "max_concurrent_projects": eff.max_concurrent_projects,
                "max_concurrent_shots": eff.max_concurrent_shots,
            },
            "usage": {
                "daily_credits_used": self.daily_used_credits,
                "daily_credits_remaining": max(
                    0, eff.daily_credit_limit - self.daily_used_credits
                ),
                "daily_window_start": self.daily_window_start.isoformat(),
                "daily_window_resets_at": self.daily_window_end.isoformat(),
                "daily_retry_after_seconds": self.daily_retry_after_seconds,
                "monthly_credits_used": self.monthly_used_credits,
                "monthly_credits_remaining": max(
                    0, eff.monthly_credit_limit - self.monthly_used_credits
                ),
                "monthly_window_start": self.monthly_window_start.isoformat(),
                "monthly_window_resets_at": self.monthly_window_end.isoformat(),
                "monthly_retry_after_seconds": self.monthly_retry_after_seconds,
                "active_projects": self.active_projects,
                "active_shots": self.active_shots,
            },
        }


@dataclass(frozen=True, slots=True)
class TenantQuotaOverrideCommand:
    quota_timezone: str | None = None
    daily_credit_limit: int | None = None
    monthly_credit_limit: int | None = None
    single_run_credit_limit: int | None = None
    batch_credit_limit: int | None = None
    max_variants_per_batch: int | None = None
    max_concurrent_projects: int | None = None
    max_concurrent_shots: int | None = None
    reason: str = ""
