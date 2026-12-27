"""Seller-confirmed monotonic project budget overrides (B3 / Q2-A / Req #3).

Override resolution order (shared by BOTH VideoShotService preflight AND
worker/tasks.py executor construction):
1. Start from operator ``base_limits`` (``settings.video_project_budget_limits()``).
2. Derive baseline multi-shot hard caps via ``BudgetLimits.for_multi_shot(target_duration_seconds, base=base_limits)``.
3. Read the latest append-only row from ``video_project_budget_overrides``
   (``ORDER BY created_at DESC, id DESC LIMIT 1``).
4. For each overridden dimension (``max_video_seconds``, ``max_credits``,
   ``max_paid_submits``):
   - If the operator base dimension is strictly ``0`` (forbidden kill-switch),
     keep ``0`` unconditionally — seller overrides can NEVER bypass ``0=forbidden``.
   - Otherwise take ``min(2 * derived_cap, max(derived_cap, latest_override_val))``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.studio_models import VideoProjectBudgetOverrideRecord
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.application.video_projects import VideoProjectNotFound
from app.domain.video.budget import BudgetLimits
from app.domain.video.projects import ProjectCancelledError, VideoProjectStatus

SAFETY_CEILING_MULTIPLIER = 2


class BudgetOverrideError(Exception):
    def __init__(self, code: str, status: int, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.status = status
        self.detail = detail


async def get_latest_budget_override(
    session: AsyncSession,
    project_id: UUID,
) -> VideoProjectBudgetOverrideRecord | None:
    return await session.scalar(
        select(VideoProjectBudgetOverrideRecord)
        .where(VideoProjectBudgetOverrideRecord.project_id == project_id)
        .order_by(
            VideoProjectBudgetOverrideRecord.created_at.desc(),
            VideoProjectBudgetOverrideRecord.id.desc(),
        )
        .limit(1)
    )


async def resolve_effective_project_budget_limits(
    session: AsyncSession,
    project_id: UUID,
    target_duration_seconds: int,
    *,
    operator_base_limits: BudgetLimits,
) -> BudgetLimits:
    """Merge operator global limits, derived multi-shot caps, and latest seller override.

    See module docstring for the exact 4-step precedence order.
    """
    derived = (
        BudgetLimits.for_multi_shot(
            target_duration_seconds=target_duration_seconds,
            base=operator_base_limits,
        )
        if target_duration_seconds in (15, 30)
        else operator_base_limits
    )
    latest = await get_latest_budget_override(session, project_id)
    if latest is None:
        return derived

    # Preserve operator 0=forbidden semantics unconditionally and clamp at 2x derived ceiling.
    eff_video = (
        0.0
        if operator_base_limits.max_video_seconds == 0
        else min(
            derived.max_video_seconds * SAFETY_CEILING_MULTIPLIER,
            max(derived.max_video_seconds, float(latest.new_max_video_seconds)),
        )
    )
    eff_credits = (
        0
        if operator_base_limits.max_credits == 0
        else min(
            derived.max_credits * SAFETY_CEILING_MULTIPLIER,
            max(derived.max_credits, int(latest.new_max_credits)),
        )
    )
    eff_submits = (
        0
        if operator_base_limits.max_paid_submits == 0
        else min(
            derived.max_paid_submits * SAFETY_CEILING_MULTIPLIER,
            max(derived.max_paid_submits, int(latest.new_max_paid_submits)),
        )
    )
    return replace(
        derived,
        max_video_seconds=eff_video,
        max_credits=eff_credits,
        max_paid_submits=eff_submits,
    )


async def apply_budget_override(
    session: AsyncSession,
    *,
    project_id: UUID,
    confirmed: bool,
    additional_video_seconds: int,
    additional_credits: int,
    additional_paid_submits: int,
    reason: str,
    confirmed_by_user_id: str,
    confirmed_by_role: str,
    idempotency_key: str,
    operator_base_limits: BudgetLimits,
    now: datetime | None = None,
) -> VideoProjectBudgetOverrideRecord:
    """Validate and append an immutable seller cap-widening confirmation."""
    if not confirmed:
        raise BudgetOverrideError(
            "BUDGET_OVERRIDE_NOT_CONFIRMED",
            422,
            "Explicit seller confirmation is required to widen project limits.",
        )
    project = await VideoProjectRepository(session).get_for_update(project_id)
    if project is None:
        raise VideoProjectNotFound(str(project_id))
    if project.cancelled_at is not None or project.cancel_requested_at is not None:
        raise ProjectCancelledError("Cannot override limits for a cancelled project.")
    if project.status is VideoProjectStatus.COMPLETED:
        raise BudgetOverrideError(
            "RUN_FINISHED",
            409,
            "Cannot override limits for a completed project.",
        )

    existing = await session.scalar(
        select(VideoProjectBudgetOverrideRecord).where(
            VideoProjectBudgetOverrideRecord.project_id == project_id,
            VideoProjectBudgetOverrideRecord.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return existing

    target_duration = (
        int(project.target_duration_seconds)
        if project.target_duration_seconds in (15, 30)
        else 15
    )
    derived = BudgetLimits.for_multi_shot(
        target_duration_seconds=target_duration,
        base=operator_base_limits,
    )
    current = await resolve_effective_project_budget_limits(
        session,
        project_id,
        target_duration,
        operator_base_limits=operator_base_limits,
    )

    # Reject any attempt to override an operator 0=forbidden category.
    if (
        (additional_video_seconds > 0 and operator_base_limits.max_video_seconds == 0)
        or (additional_credits > 0 and operator_base_limits.max_credits == 0)
        or (additional_paid_submits > 0 and operator_base_limits.max_paid_submits == 0)
    ):
        raise BudgetOverrideError(
            "BUDGET_OVERRIDE_FORBIDDEN_BY_ZERO_CAP",
            403,
            "Cannot widen a category disabled (set to 0) by workspace policy.",
        )

    if (
        additional_video_seconds < 0
        or additional_credits < 0
        or additional_paid_submits < 0
        or (
            additional_video_seconds == 0
            and additional_credits == 0
            and additional_paid_submits == 0
        )
    ):
        raise BudgetOverrideError(
            "BUDGET_OVERRIDE_CANNOT_TIGHTEN",
            422,
            "Overrides may only widen at least one project limit and can never tighten limits.",
        )

    new_video = current.max_video_seconds + float(additional_video_seconds)
    new_credits = current.max_credits + int(additional_credits)
    new_submits = current.max_paid_submits + int(additional_paid_submits)

    max_video_ceiling = derived.max_video_seconds * SAFETY_CEILING_MULTIPLIER
    max_credits_ceiling = derived.max_credits * SAFETY_CEILING_MULTIPLIER
    max_submits_ceiling = derived.max_paid_submits * SAFETY_CEILING_MULTIPLIER

    if (
        (additional_video_seconds > 0 and new_video > max_video_ceiling)
        or (additional_credits > 0 and new_credits > max_credits_ceiling)
        or (additional_paid_submits > 0 and new_submits > max_submits_ceiling)
    ):
        raise BudgetOverrideError(
            "BUDGET_OVERRIDE_EXCEEDS_SAFETY_CAP",
            422,
            "Requested limit exceeds the 2x safety ceiling for this project.",
        )

    timestamp = now or datetime.now(UTC)
    # B4 / Q3 / Req #6: compute estimated_additional_credits from sell price card when video seconds added.
    estimated_additional = int(additional_credits)
    if additional_video_seconds > 0:
        from app.domain.billing.sell_price_card import get_default_sell_price_card_registry

        sell_reg = get_default_sell_price_card_registry(
            version_override=project.sell_price_card_version
        )
        estimated_additional = sell_reg.quote_shot_video(
            provider_duration_seconds=int(additional_video_seconds),
            quality_tier="standard",
            aspect_ratio=str(project.brief.get("aspect_ratio") or "9:16"),
            version=project.sell_price_card_version,
        ).credits
    record = VideoProjectBudgetOverrideRecord(
        id=uuid4(),
        project_id=project_id,
        confirmed_by_user_id=confirmed_by_user_id,
        confirmed_by_role=confirmed_by_role,
        previous_max_video_seconds=current.max_video_seconds,
        new_max_video_seconds=new_video,
        previous_max_credits=current.max_credits,
        new_max_credits=new_credits,
        previous_max_paid_submits=current.max_paid_submits,
        new_max_paid_submits=new_submits,
        estimated_additional_credits=estimated_additional,
        reason=reason.strip()[:500],
        idempotency_key=idempotency_key,
        created_at=timestamp,
    )
    session.add(record)
    await session.flush()
    return record
