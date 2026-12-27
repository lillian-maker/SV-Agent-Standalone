"""Seller-facing credit estimation using sell price card & provider-rounded seconds (B4 / AD-6)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.billing.local_ledger import LocalPointsLedgerAdapter
from app.adapters.billing.store_ledger import build_points_ledger_port
from app.domain.billing.price_card import PriceCardError
from app.domain.billing.sell_price_card import (
    SellPriceSpecNotFound,
    get_default_sell_price_card_registry,
)
from app.domain.video.budget import MAX_SHOTS_BY_TARGET_DURATION
from app.domain.video.consistency import resolve_provider_duration
from app.domain.video.contracts import video_route
from app.domain.video.scenes import SceneKey
from app.domain.video.shots import (
    MAX_SHOT_DURATION_SECONDS,
    MIN_SHOT_DURATION_SECONDS,
    ShotDurationInvalidError,
    ShotDurationSumMismatchError,
)
from app.ports.points_ledger import PointsLedgerPort, PointsLedgerPortError
from app.settings import settings


class PriceSpecNotFoundError(ValueError):
    code = "PRICE_SPEC_NOT_FOUND"


@dataclass(frozen=True, slots=True)
class EstimateBreakdownItem:
    item_key: str
    label: str
    credits: int


@dataclass(frozen=True, slots=True)
class CreditEstimateResult:
    estimated_credits: int
    breakdown: tuple[EstimateBreakdownItem, ...]
    price_card_version: str
    provisional: bool
    available_credits: int | None
    sufficient_balance: bool | None


def resolve_estimate_shot_durations(
    *,
    target_duration_seconds: int,
    shot_count: int,
    shot_durations: Sequence[int] | None,
) -> list[int]:
    if target_duration_seconds not in MAX_SHOTS_BY_TARGET_DURATION:
        raise PriceSpecNotFoundError(
            f"Unsupported target duration: {target_duration_seconds}s."
        )
    max_shots = MAX_SHOTS_BY_TARGET_DURATION[target_duration_seconds]
    if shot_count < 1 or shot_count > max_shots:
        raise PriceSpecNotFoundError(
            f"shot_count must be between 1 and {max_shots} for {target_duration_seconds}s video."
        )

    if shot_durations is not None:
        if len(shot_durations) != shot_count:
            raise ShotDurationInvalidError(
                f"shot_durations length ({len(shot_durations)}) must equal shot_count ({shot_count})."
            )
        for dur in shot_durations:
            if (
                isinstance(dur, bool)
                or not isinstance(dur, int)
                or not (MIN_SHOT_DURATION_SECONDS <= dur <= MAX_SHOT_DURATION_SECONDS)
            ):
                raise ShotDurationInvalidError(
                    f"Each shot duration must be an integer between "
                    f"{MIN_SHOT_DURATION_SECONDS} and {MAX_SHOT_DURATION_SECONDS} seconds."
                )
        total = sum(shot_durations)
        if total != target_duration_seconds:
            raise ShotDurationSumMismatchError(
                f"Sum of shot_durations ({total}s) must equal "
                f"target_duration_seconds ({target_duration_seconds}s)."
            )
        return list(shot_durations)

    base, rem = divmod(target_duration_seconds, shot_count)
    return [base + (1 if idx < rem else 0) for idx in range(shot_count)]


def estimate_studio_credits(
    *,
    target_duration_seconds: int,
    aspect_ratio: str,
    shot_count: int,
    quality_tier: str = "standard",
    include_voiceover: bool = True,
    shot_durations: Sequence[int] | None = None,
    price_card_version: str | None = None,
) -> CreditEstimateResult:
    """Compute integer credit estimate using sell price card and B2 provider-rounded seconds."""
    durations = resolve_estimate_shot_durations(
        target_duration_seconds=target_duration_seconds,
        shot_count=shot_count,
        shot_durations=shot_durations,
    )
    model_id = video_route(SceneKey.S1_PRODUCT_DIRECT).primary
    rounded_durations = [
        int(resolve_provider_duration(model_id, float(dur))) for dur in durations
    ]
    registry = get_default_sell_price_card_registry(version_override=price_card_version)
    try:
        quote = registry.quote_video_project(
            shot_provider_durations=rounded_durations,
            aspect_ratio=aspect_ratio,
            quality_tier=quality_tier,
            include_voiceover=include_voiceover,
            version=price_card_version,
        )
    except (SellPriceSpecNotFound, PriceCardError) as exc:
        raise PriceSpecNotFoundError(str(exc)) from exc

    breakdown: list[EstimateBreakdownItem] = [
        EstimateBreakdownItem(
            item_key="shots",
            label=f"{shot_count} 个镜头生成",
            credits=quote.video_credits,
        )
    ]
    if include_voiceover:
        breakdown.append(
            EstimateBreakdownItem(
                item_key="assembly_voiceover",
                label="合成与配音字幕",
                credits=quote.tts_assembly_credits,
            )
        )

    return CreditEstimateResult(
        estimated_credits=quote.credits,
        breakdown=tuple(breakdown),
        price_card_version=quote.version,
        provisional=quote.provisional,
        available_credits=None,
        sufficient_balance=None,
    )


async def estimate_studio_credits_with_balance(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    billing_account_id: UUID | None = None,
    target_duration_seconds: int,
    aspect_ratio: str,
    shot_count: int,
    quality_tier: str = "standard",
    include_voiceover: bool = True,
    shot_durations: Sequence[int] | None = None,
    price_card_version: str | None = None,
    ledger_port: PointsLedgerPort | None = None,
) -> CreditEstimateResult:
    """Estimate sell credits and attach live balance (degrades balance fields to None on outage)."""
    base = estimate_studio_credits(
        target_duration_seconds=target_duration_seconds,
        aspect_ratio=aspect_ratio,
        shot_count=shot_count,
        quality_tier=quality_tier,
        include_voiceover=include_voiceover,
        shot_durations=shot_durations,
        price_card_version=price_card_version,
    )
    port = ledger_port or build_points_ledger_port(
        settings,
        local_adapter=LocalPointsLedgerAdapter(
            lambda: session,
            default_limit=settings.local_ledger_default_available_credits,
        ),
    )
    available: int | None = None
    sufficient: bool | None = None
    try:
        bal = await port.get_balance(
            tenant_id=tenant_id,
            billing_account_id=billing_account_id,
        )
        available = int(bal.available_credits)
        sufficient = available >= base.estimated_credits
    except PointsLedgerPortError:
        # Coordinator approval Q5=A: keep accurate estimate, degrade balance fields to None.
        available = None
        sufficient = None

    return CreditEstimateResult(
        estimated_credits=base.estimated_credits,
        breakdown=base.breakdown,
        price_card_version=base.price_card_version,
        provisional=base.provisional,
        available_credits=available,
        sufficient_balance=sufficient,
    )
