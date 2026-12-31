"""Seller-facing credit estimation using sell price card & provider-rounded seconds (B4 / AD-6)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.billing.local_ledger import LocalPointsLedgerAdapter
from app.adapters.billing.store_ledger import build_points_ledger_port
from app.domain.billing.price_card import PriceCardError
from app.domain.billing.sell_price_card import (
    SellPriceCardRegistry,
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


@dataclass(frozen=True, slots=True)
class ShotEstimateSpec:
    duration_seconds: int
    shot_kind: Literal["standard_gen", "avatar_talking_head", "product_holding_live"] = (
        "standard_gen"
    )
    lip_sync_enabled: bool = False
    include_voiceover: bool = True
    use_dubbing_tts: bool = False
    reuse_source_clip: bool = False


@dataclass(frozen=True, slots=True)
class ShotSpecsQuoteResult:
    total_credits: int
    standard_credits: int
    avatar_talking_head_credits: int
    product_holding_live_credits: int
    voiceover_credits: int
    dubbing_tts_credits: int
    lip_sync_credits: int
    price_card_version: str
    provisional: bool


def quote_shot_specs(
    specs: Sequence[ShotEstimateSpec],
    *,
    aspect_ratio: str,
    quality_tier: str = "standard",
    model_id: str | None = None,
    registry: SellPriceCardRegistry | None = None,
    version: str | None = None,
) -> ShotSpecsQuoteResult:
    """Single source-of-truth per-shot quoting matching ledger reserve_sell calls."""
    if not specs:
        raise SellPriceSpecNotFound("At least one shot spec is required for quoting.")
    reg = registry or get_default_sell_price_card_registry(version_override=version)
    card = reg.get_card(version)
    eff_model = model_id or video_route(SceneKey.S1_PRODUCT_DIRECT).primary
    std_cr = 0
    av_cr = 0
    ph_cr = 0
    vo_cr = 0
    dub_cr = 0
    ls_cr = 0
    for spec in specs:
        dur = int(spec.duration_seconds)
        if isinstance(spec.duration_seconds, bool) or not (
            MIN_SHOT_DURATION_SECONDS <= dur <= MAX_SHOT_DURATION_SECONDS
        ):
            raise ShotDurationInvalidError(
                f"Each shot duration must be an integer between "
                f"{MIN_SHOT_DURATION_SECONDS} and {MAX_SHOT_DURATION_SECONDS} seconds."
            )
        if not spec.reuse_source_clip:
            if spec.shot_kind == "avatar_talking_head":
                av_cr += int(
                    reg.quote_avatar_video(
                        provider_duration_seconds=max(1, dur),
                        quality_tier=quality_tier,
                        aspect_ratio=aspect_ratio,
                        version=card.version,
                    ).credits
                )
            elif spec.shot_kind == "product_holding_live":
                ph_cr += int(
                    reg.quote_avatar_video(
                        provider_duration_seconds=max(1, dur),
                        quality_tier=quality_tier,
                        aspect_ratio=aspect_ratio,
                        version=card.version,
                    ).credits
                )
            else:
                req_sec = int(resolve_provider_duration(eff_model, float(dur)))
                std_cr += int(
                    reg.quote_shot_video(
                        provider_duration_seconds=req_sec,
                        quality_tier=quality_tier,
                        aspect_ratio=aspect_ratio,
                        version=card.version,
                    ).credits
                )
        if spec.include_voiceover:
            if spec.use_dubbing_tts:
                dub_cr += int(reg.quote_dubbing_tts(version=card.version).credits)
            else:
                vo_cr += int(reg.quote_shot_tts_assembly(version=card.version).credits)
        if spec.lip_sync_enabled:
            ls_cr += int(
                reg.quote_lip_sync(
                    provider_duration_seconds=max(1, dur),
                    version=card.version,
                ).credits
            )
    total = std_cr + av_cr + ph_cr + vo_cr + dub_cr + ls_cr
    return ShotSpecsQuoteResult(
        total_credits=total,
        standard_credits=std_cr,
        avatar_talking_head_credits=av_cr,
        product_holding_live_credits=ph_cr,
        voiceover_credits=vo_cr,
        dubbing_tts_credits=dub_cr,
        lip_sync_credits=ls_cr,
        price_card_version=card.version,
        provisional=card.provisional,
    )


def estimate_studio_credits(
    *,
    target_duration_seconds: int,
    aspect_ratio: str,
    shot_count: int,
    quality_tier: str = "standard",
    include_voiceover: bool = True,
    shot_durations: Sequence[int] | None = None,
    shot_specs: Sequence[ShotEstimateSpec] | None = None,
    price_card_version: str | None = None,
    scope: Literal["project", "shots"] = "project",
) -> CreditEstimateResult:
    """Compute integer credit estimate using sell price card and B2/B9 rules."""
    model_id = video_route(SceneKey.S1_PRODUCT_DIRECT).primary
    if scope == "shots":
        if shot_specs is None or len(shot_specs) == 0:
            raise ShotDurationInvalidError("shot_specs is required when scope='shots'.")
        if shot_count < 1 or shot_count > 12:
            raise ShotDurationInvalidError("shot_count must be between 1 and 12 when scope='shots'.")
        if len(shot_specs) != shot_count:
            raise ShotDurationInvalidError(
                f"shot_specs length ({len(shot_specs)}) must equal shot_count ({shot_count})."
            )
        for spec in shot_specs:
            if (
                isinstance(spec.duration_seconds, bool)
                or not isinstance(spec.duration_seconds, int)
                or not (
                    MIN_SHOT_DURATION_SECONDS
                    <= spec.duration_seconds
                    <= MAX_SHOT_DURATION_SECONDS
                )
            ):
                raise ShotDurationInvalidError(
                    f"Each shot duration must be an integer between "
                    f"{MIN_SHOT_DURATION_SECONDS} and {MAX_SHOT_DURATION_SECONDS} seconds."
                )
    elif shot_specs is not None:
        if target_duration_seconds not in MAX_SHOTS_BY_TARGET_DURATION:
            raise PriceSpecNotFoundError(
                f"Unsupported target duration: {target_duration_seconds}s."
            )
        max_shots = MAX_SHOTS_BY_TARGET_DURATION[target_duration_seconds]
        if shot_count < 1 or shot_count > max_shots:
            raise PriceSpecNotFoundError(
                f"shot_count must be between 1 and {max_shots} for {target_duration_seconds}s video."
            )
        if len(shot_specs) != shot_count:
            raise ShotDurationInvalidError(
                f"shot_specs length ({len(shot_specs)}) must equal shot_count ({shot_count})."
            )
        for spec in shot_specs:
            if (
                isinstance(spec.duration_seconds, bool)
                or not isinstance(spec.duration_seconds, int)
                or not (
                    MIN_SHOT_DURATION_SECONDS
                    <= spec.duration_seconds
                    <= MAX_SHOT_DURATION_SECONDS
                )
            ):
                raise ShotDurationInvalidError(
                    f"Each shot duration must be an integer between "
                    f"{MIN_SHOT_DURATION_SECONDS} and {MAX_SHOT_DURATION_SECONDS} seconds."
                )
        total_dur = sum(spec.duration_seconds for spec in shot_specs)
        if total_dur != target_duration_seconds:
            raise ShotDurationSumMismatchError(
                f"Sum of shot_specs durations ({total_dur}s) must equal "
                f"target_duration_seconds ({target_duration_seconds}s)."
            )
    if shot_specs is not None:
        has_b9 = any(
            spec.shot_kind != "standard_gen"
            or spec.lip_sync_enabled
            or spec.use_dubbing_tts
            for spec in shot_specs
        )
        eff_version = price_card_version or (
            settings.avatar_dubbing_sell_price_card_version
            if has_b9
            else settings.sell_price_card_version
        )
        norm_specs = [
            ShotEstimateSpec(
                duration_seconds=s.duration_seconds,
                shot_kind=s.shot_kind,
                lip_sync_enabled=s.lip_sync_enabled,
                include_voiceover=include_voiceover and s.include_voiceover,
                use_dubbing_tts=(
                    s.use_dubbing_tts
                    or s.shot_kind != "standard_gen"
                    or s.lip_sync_enabled
                ),
                reuse_source_clip=s.reuse_source_clip,
            )
            for s in shot_specs
        ]
        registry = get_default_sell_price_card_registry(version_override=eff_version)
        try:
            sq = quote_shot_specs(
                norm_specs,
                aspect_ratio=aspect_ratio,
                quality_tier=quality_tier,
                model_id=model_id,
                registry=registry,
                version=eff_version,
            )
        except (SellPriceSpecNotFound, PriceCardError) as exc:
            raise PriceSpecNotFoundError(str(exc)) from exc

        breakdown: list[EstimateBreakdownItem] = []
        std_count = sum(1 for s in norm_specs if s.shot_kind == "standard_gen" and not s.reuse_source_clip)
        av_count = sum(1 for s in norm_specs if s.shot_kind == "avatar_talking_head" and not s.reuse_source_clip)
        ph_count = sum(1 for s in norm_specs if s.shot_kind == "product_holding_live" and not s.reuse_source_clip)
        ls_count = sum(1 for s in norm_specs if s.lip_sync_enabled)
        if std_count and sq.standard_credits > 0:
            breakdown.append(
                EstimateBreakdownItem(
                    item_key="standard_shots",
                    label=f"{std_count} 个标准镜头生成",
                    credits=sq.standard_credits,
                )
            )
        if av_count and sq.avatar_talking_head_credits > 0:
            breakdown.append(
                EstimateBreakdownItem(
                    item_key="avatar_talking_head_shots",
                    label=f"{av_count} 个数字人口播镜头",
                    credits=sq.avatar_talking_head_credits,
                )
            )
        if ph_count and sq.product_holding_live_credits > 0:
            breakdown.append(
                EstimateBreakdownItem(
                    item_key="product_holding_live_shots",
                    label=f"{ph_count} 个真人手持展示镜头",
                    credits=sq.product_holding_live_credits,
                )
            )
        if ls_count and sq.lip_sync_credits > 0:
            breakdown.append(
                EstimateBreakdownItem(
                    item_key="lip_sync",
                    label=f"{ls_count} 个口型同步",
                    credits=sq.lip_sync_credits,
                )
            )
        if sq.voiceover_credits > 0:
            breakdown.append(
                EstimateBreakdownItem(
                    item_key="assembly_voiceover",
                    label="合成与配音字幕",
                    credits=sq.voiceover_credits,
                )
            )
        if sq.dubbing_tts_credits > 0:
            breakdown.append(
                EstimateBreakdownItem(
                    item_key="dubbing_tts",
                    label="多语言配音合成",
                    credits=sq.dubbing_tts_credits,
                )
            )
        return CreditEstimateResult(
            estimated_credits=sq.total_credits,
            breakdown=tuple(breakdown),
            price_card_version=sq.price_card_version,
            provisional=sq.provisional,
            available_credits=None,
            sufficient_balance=None,
        )

    durations = resolve_estimate_shot_durations(
        target_duration_seconds=target_duration_seconds,
        shot_count=shot_count,
        shot_durations=shot_durations,
    )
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

    breakdown_legacy: list[EstimateBreakdownItem] = [
        EstimateBreakdownItem(
            item_key="shots",
            label=f"{shot_count} 个镜头生成",
            credits=quote.video_credits,
        )
    ]
    if include_voiceover:
        breakdown_legacy.append(
            EstimateBreakdownItem(
                item_key="assembly_voiceover",
                label="合成与配音字幕",
                credits=quote.tts_assembly_credits,
            )
        )

    return CreditEstimateResult(
        estimated_credits=quote.credits,
        breakdown=tuple(breakdown_legacy),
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
    shot_specs: Sequence[ShotEstimateSpec] | None = None,
    price_card_version: str | None = None,
    scope: Literal["project", "shots"] = "project",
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
        shot_specs=shot_specs,
        price_card_version=price_card_version,
        scope=scope,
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
