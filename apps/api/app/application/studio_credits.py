"""Seller-facing credit estimation aligned with B2 provider-rounded durations (B3 / Req #2)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.billing.price_card import get_default_price_card_registry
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
from app.settings import settings

_TTS_DEFAULT_MODEL = "tts-l1-v3"
_RESOLUTION_BY_QUALITY_TIER: dict[str, str] = {
    "standard": "768P",
    "high": "2K",
}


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
    provisional: bool = True
    available_credits: int | None = None
    sufficient_balance: bool | None = None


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
) -> CreditEstimateResult:
    """Compute integer credit estimate using provider-rounded seconds matching B2."""
    del aspect_ratio  # Same unit pricing across allowed Studio aspect ratios.
    durations = resolve_estimate_shot_durations(
        target_duration_seconds=target_duration_seconds,
        shot_count=shot_count,
        shot_durations=shot_durations,
    )
    resolution = _RESOLUTION_BY_QUALITY_TIER.get(quality_tier)
    if resolution is None:
        raise PriceSpecNotFoundError(f"Unsupported quality tier: {quality_tier}.")

    model_id = video_route(SceneKey.S1_PRODUCT_DIRECT).primary
    registry = get_default_price_card_registry()
    version = settings.price_card_version

    video_credits = 0
    for dur in durations:
        # Exact same rounding rule used by VideoShotExecutor._execute_shot_video.
        rounded_seconds = resolve_provider_duration(model_id, float(dur))
        quote = registry.quote(
            operation="video",
            model=model_id,
            resolution=resolution,
            units={"seconds": float(rounded_seconds)},
            version=version,
        )
        video_credits += quote.credits

    breakdown: list[EstimateBreakdownItem] = [
        EstimateBreakdownItem(
            item_key="shots",
            label=f"{shot_count} 个镜头生成",
            credits=video_credits,
        )
    ]
    total_credits = video_credits
    if include_voiceover:
        tts_credits = 0
        for dur in durations:
            est_chars = max(1, dur * 4)
            tts_quote = registry.quote(
                operation="tts",
                model=_TTS_DEFAULT_MODEL,
                units={"characters": est_chars},
                version=version,
            )
            tts_credits += tts_quote.credits
        breakdown.append(
            EstimateBreakdownItem(
                item_key="assembly_voiceover",
                label="合成与配音字幕",
                credits=tts_credits,
            )
        )
        total_credits += tts_credits

    return CreditEstimateResult(
        estimated_credits=total_credits,
        breakdown=tuple(breakdown),
        price_card_version=version,
        provisional=True,
        available_credits=None,
        sufficient_balance=None,
    )
