"""Versioned seller-facing sell price card loader, validator, and quoting (B4 / AD-6).

All prices live in JSON (or external REM_SELL_PRICE_CARD_PATH), NEVER hardcoded in Python.
All money/credit calculations use integer credits or Decimal fixed-point arithmetic (zero floats).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from app.domain.billing.price_card import (
    DEFAULT_MAX_COST_PER_CREDIT_CNY,
    CostCapExceeded,
    PriceCardError,
)

DEFAULT_SELL_PRICE_CARD_VERSION = "sell-provisional-v1"
DEFAULT_B8_SELL_PRICE_CARD_VERSION = "sell-provisional-v2"
DEFAULT_B9_SELL_PRICE_CARD_VERSION = "sell-provisional-v3"
DEFAULT_INCLUDED_OPERATION_MAX_COST_CNY_PER_PROJECT = Decimal("9.00")
_DEFAULT_CATALOG_PATH = Path(__file__).with_name("sell_price_cards.json")
_ZERO = Decimal(0)


class SellPriceSpecNotFound(PriceCardError):
    code = "PRICE_SPEC_NOT_FOUND"


def _parse_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise PriceCardError(f"{field_name} must be a non-negative integer, got {value!r}.")
    return value


def _parse_decimal(value: object, field_name: str) -> Decimal:
    if isinstance(value, (bool, float)) or value is None:
        raise PriceCardError(
            f"{field_name} must be a decimal string or int (floats forbidden), got {value!r}."
        )
    try:
        parsed = Decimal(str(value))
    except Exception as exc:
        raise PriceCardError(f"Invalid decimal for {field_name}: {value!r}") from exc
    if not parsed.is_finite() or parsed <= _ZERO:
        raise PriceCardError(f"{field_name} must be a positive finite decimal, got {value!r}.")
    return parsed


def _parse_iso_dt(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise PriceCardError("Sell price card effective_from must be an ISO-8601 string.")
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise PriceCardError(f"Invalid effective_from timestamp: {value!r}") from exc


@dataclass(frozen=True, slots=True)
class SellPriceCard:
    version: str
    effective_from: datetime
    provisional: bool
    storyboard_credits: int
    tts_assembly_credits_per_shot: int
    video_credits_per_request_second: dict[str, int]
    allowed_aspect_ratios: frozenset[str]
    mcp_workflow_credits: dict[str, int]
    max_variable_cost_per_credit_cny: Decimal = DEFAULT_MAX_COST_PER_CREDIT_CNY
    included_operation_max_cost_cny_per_project: Decimal = (
        DEFAULT_INCLUDED_OPERATION_MAX_COST_CNY_PER_PROJECT
    )
    aspect_reframe_credits_per_export: int | None = None
    viral_replication_decompose_credits: int | None = None
    viral_replication_adapt_credits: int | None = None
    avatar_video_credits_per_request_second: dict[str, int] | None = None
    lip_sync_credits_per_request_second: int | None = None
    dubbing_tts_credits_per_shot: int | None = None
    translation_credits_per_project_locale: int | None = None

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise PriceCardError("Sell price card version must be non-empty.")
        if not self.video_credits_per_request_second:
            raise PriceCardError("video_credits_per_request_second must not be empty.")
        if not self.allowed_aspect_ratios:
            raise PriceCardError("allowed_aspect_ratios must not be empty.")
        if (
            not self.max_variable_cost_per_credit_cny.is_finite()
            or self.max_variable_cost_per_credit_cny <= _ZERO
        ):
            raise PriceCardError(
                "max_variable_cost_per_credit_cny must be a positive finite decimal."
            )
        if (
            not self.included_operation_max_cost_cny_per_project.is_finite()
            or self.included_operation_max_cost_cny_per_project <= _ZERO
        ):
            raise PriceCardError(
                "included_operation_max_cost_cny_per_project must be a positive finite decimal."
            )


@dataclass(frozen=True, slots=True)
class SellQuote:
    version: str
    provisional: bool
    spec_key: str
    credits: int
    video_credits: int = 0
    tts_assembly_credits: int = 0


def parse_sell_price_card(payload: Mapping[str, Any]) -> SellPriceCard:
    if not isinstance(payload.get("provisional"), bool):
        raise PriceCardError("Sell price card must explicitly declare boolean 'provisional'.")
    tiers_raw = payload.get("video_credits_per_request_second")
    if not isinstance(tiers_raw, Mapping) or not tiers_raw:
        raise PriceCardError("video_credits_per_request_second must be a non-empty object.")
    tiers: dict[str, int] = {
        str(k).strip().lower(): _parse_int(v, f"video_credits_per_request_second.{k}")
        for k, v in tiers_raw.items()
    }
    ratios_raw = payload.get("allowed_aspect_ratios")
    if not isinstance(ratios_raw, list) or not ratios_raw:
        raise PriceCardError("allowed_aspect_ratios must be a non-empty list.")
    ratios = frozenset(str(r).strip() for r in ratios_raw if str(r).strip())

    mcp_raw = payload.get("mcp_workflow_credits") or {}
    if not isinstance(mcp_raw, Mapping):
        raise PriceCardError("mcp_workflow_credits must be an object.")
    mcp_map: dict[str, int] = {
        str(k).strip(): _parse_int(v, f"mcp_workflow_credits.{k}")
        for k, v in mcp_raw.items()
    }
    raw_reframe = payload.get("aspect_reframe_credits_per_export")
    aspect_reframe_credits = (
        _parse_int(raw_reframe, "aspect_reframe_credits_per_export")
        if raw_reframe is not None
        else None
    )
    raw_avatar_tiers = payload.get("avatar_video_credits_per_request_second")
    avatar_tiers: dict[str, int] | None = None
    if raw_avatar_tiers is not None:
        if not isinstance(raw_avatar_tiers, Mapping) or not raw_avatar_tiers:
            raise PriceCardError(
                "avatar_video_credits_per_request_second must be a non-empty object."
            )
        avatar_tiers = {
            str(k).strip().lower(): _parse_int(
                v, f"avatar_video_credits_per_request_second.{k}"
            )
            for k, v in raw_avatar_tiers.items()
        }
    return SellPriceCard(
        version=str(payload.get("version") or "").strip(),
        effective_from=_parse_iso_dt(payload.get("effective_from")),
        provisional=bool(payload["provisional"]),
        storyboard_credits=_parse_int(payload.get("storyboard_credits"), "storyboard_credits"),
        tts_assembly_credits_per_shot=_parse_int(
            payload.get("tts_assembly_credits_per_shot"), "tts_assembly_credits_per_shot"
        ),
        video_credits_per_request_second=tiers,
        allowed_aspect_ratios=ratios,
        mcp_workflow_credits=mcp_map,
        max_variable_cost_per_credit_cny=_parse_decimal(
            payload.get("max_variable_cost_per_credit_cny", str(DEFAULT_MAX_COST_PER_CREDIT_CNY)),
            "max_variable_cost_per_credit_cny",
        ),
        included_operation_max_cost_cny_per_project=_parse_decimal(
            payload.get(
                "included_operation_max_cost_cny_per_project",
                str(DEFAULT_INCLUDED_OPERATION_MAX_COST_CNY_PER_PROJECT),
            ),
            "included_operation_max_cost_cny_per_project",
        ),
        aspect_reframe_credits_per_export=aspect_reframe_credits,
        viral_replication_decompose_credits=(
            _parse_int(
                payload["viral_replication_decompose_credits"],
                "viral_replication_decompose_credits",
            )
            if payload.get("viral_replication_decompose_credits") is not None
            else None
        ),
        viral_replication_adapt_credits=(
            _parse_int(
                payload["viral_replication_adapt_credits"],
                "viral_replication_adapt_credits",
            )
            if payload.get("viral_replication_adapt_credits") is not None
            else None
        ),
        avatar_video_credits_per_request_second=avatar_tiers,
        lip_sync_credits_per_request_second=(
            _parse_int(
                payload["lip_sync_credits_per_request_second"],
                "lip_sync_credits_per_request_second",
            )
            if payload.get("lip_sync_credits_per_request_second") is not None
            else None
        ),
        dubbing_tts_credits_per_shot=(
            _parse_int(
                payload["dubbing_tts_credits_per_shot"],
                "dubbing_tts_credits_per_shot",
            )
            if payload.get("dubbing_tts_credits_per_shot") is not None
            else None
        ),
        translation_credits_per_project_locale=(
            _parse_int(
                payload["translation_credits_per_project_locale"],
                "translation_credits_per_project_locale",
            )
            if payload.get("translation_credits_per_project_locale") is not None
            else None
        ),
    )


class SellPriceCardRegistry:
    """Immutable versioned sell price card registry (never mutates historical versions)."""

    def __init__(
        self,
        cards: Mapping[str, SellPriceCard],
        *,
        default_version: str,
    ) -> None:
        if default_version not in cards:
            raise PriceCardError(f"Default sell price card version {default_version!r} is missing.")
        self._cards = dict(cards)
        self._default_version = default_version

    @property
    def default_version(self) -> str:
        return self._default_version

    def versions(self) -> tuple[str, ...]:
        return tuple(self._cards.keys())

    def get_card(self, version: str | None = None) -> SellPriceCard:
        target = version or self._default_version
        card = self._cards.get(target)
        if card is None:
            raise PriceCardError(f"Unknown sell price card version: {target!r}")
        return card

    def with_card(self, card: SellPriceCard, *, make_default: bool = False) -> SellPriceCardRegistry:
        cards = dict(self._cards)
        cards[card.version] = card
        return SellPriceCardRegistry(
            cards,
            default_version=card.version if make_default else self._default_version,
        )

    def quote_storyboard(self, *, version: str | None = None) -> SellQuote:
        card = self.get_card(version)
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key="storyboard",
            credits=card.storyboard_credits,
        )

    def quote_viral_replication_decompose(self, *, version: str | None = None) -> SellQuote:
        card = self.get_card(version)
        if card.viral_replication_decompose_credits is None:
            raise SellPriceSpecNotFound(
                f"viral_replication_decompose_credits is not priced in sell price card {card.version}."
            )
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key="viral_replication:decompose",
            credits=card.viral_replication_decompose_credits,
        )

    def quote_viral_replication_adapt(self, *, version: str | None = None) -> SellQuote:
        card = self.get_card(version)
        if card.viral_replication_adapt_credits is None:
            raise SellPriceSpecNotFound(
                f"viral_replication_adapt_credits is not priced in sell price card {card.version}."
            )
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key="viral_replication:adapt",
            credits=card.viral_replication_adapt_credits,
        )

    def quote_shot_video(
        self,
        *,
        provider_duration_seconds: int,
        quality_tier: str = "standard",
        aspect_ratio: str = "9:16",
        version: str | None = None,
    ) -> SellQuote:
        card = self.get_card(version)
        if isinstance(provider_duration_seconds, bool) or provider_duration_seconds < 1:
            raise SellPriceSpecNotFound(
                f"Invalid provider duration: {provider_duration_seconds!r}."
            )
        tier_key = quality_tier.strip().lower()
        per_sec = card.video_credits_per_request_second.get(tier_key)
        if per_sec is None:
            raise SellPriceSpecNotFound(
                f"Quality tier {quality_tier!r} is not present in sell price card {card.version}."
            )
        ratio = aspect_ratio.strip()
        if ratio not in card.allowed_aspect_ratios:
            raise SellPriceSpecNotFound(
                f"Aspect ratio {aspect_ratio!r} is not supported in sell price card {card.version}."
            )
        credits = int(provider_duration_seconds) * int(per_sec)
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key=f"shot:{tier_key}:{int(provider_duration_seconds)}s:{ratio}",
            credits=credits,
            video_credits=credits,
        )

    def quote_shot_tts_assembly(self, *, version: str | None = None) -> SellQuote:
        card = self.get_card(version)
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key="shot:tts_assembly",
            credits=card.tts_assembly_credits_per_shot,
            tts_assembly_credits=card.tts_assembly_credits_per_shot,
        )

    def quote_aspect_reframe(
        self,
        *,
        aspect_ratio: str,
        version: str | None = None,
    ) -> SellQuote:
        card = self.get_card(version)
        ratio = aspect_ratio.strip()
        if ratio not in card.allowed_aspect_ratios:
            raise SellPriceSpecNotFound(
                f"Aspect ratio {aspect_ratio!r} is not supported in sell price card {card.version}."
            )
        if card.aspect_reframe_credits_per_export is None:
            raise SellPriceSpecNotFound(
                f"aspect_reframe_credits_per_export is not configured in sell price card {card.version}."
            )
        credits = int(card.aspect_reframe_credits_per_export)
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key=f"aspect_reframe:{ratio}",
            credits=credits,
        )

    def quote_avatar_video(
        self,
        *,
        provider_duration_seconds: int,
        quality_tier: str = "standard",
        aspect_ratio: str = "9:16",
        version: str | None = None,
    ) -> SellQuote:
        card = self.get_card(version)
        if isinstance(provider_duration_seconds, bool) or provider_duration_seconds < 1:
            raise SellPriceSpecNotFound(
                f"Invalid provider duration: {provider_duration_seconds!r}."
            )
        if not card.avatar_video_credits_per_request_second:
            raise SellPriceSpecNotFound(
                f"avatar_video_credits_per_request_second is not priced in sell price card {card.version}."
            )
        tier_key = quality_tier.strip().lower()
        per_sec = card.avatar_video_credits_per_request_second.get(tier_key)
        if per_sec is None:
            raise SellPriceSpecNotFound(
                f"Avatar quality tier {quality_tier!r} is not present in sell price card {card.version}."
            )
        ratio = aspect_ratio.strip()
        if ratio not in card.allowed_aspect_ratios:
            raise SellPriceSpecNotFound(
                f"Aspect ratio {aspect_ratio!r} is not supported in sell price card {card.version}."
            )
        credits = int(provider_duration_seconds) * int(per_sec)
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key=f"avatar_video:{tier_key}:{int(provider_duration_seconds)}s:{ratio}",
            credits=credits,
            video_credits=credits,
        )

    def quote_lip_sync(
        self,
        *,
        provider_duration_seconds: int,
        version: str | None = None,
    ) -> SellQuote:
        card = self.get_card(version)
        if isinstance(provider_duration_seconds, bool) or provider_duration_seconds < 1:
            raise SellPriceSpecNotFound(
                f"Invalid provider duration: {provider_duration_seconds!r}."
            )
        if card.lip_sync_credits_per_request_second is None:
            raise SellPriceSpecNotFound(
                f"lip_sync_credits_per_request_second is not priced in sell price card {card.version}."
            )
        credits = int(provider_duration_seconds) * int(card.lip_sync_credits_per_request_second)
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key=f"lip_sync:{int(provider_duration_seconds)}s",
            credits=credits,
        )

    def quote_dubbing_tts(self, *, version: str | None = None) -> SellQuote:
        card = self.get_card(version)
        if card.dubbing_tts_credits_per_shot is None:
            raise SellPriceSpecNotFound(
                f"dubbing_tts_credits_per_shot is not priced in sell price card {card.version}."
            )
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key="dubbing_tts:shot",
            credits=int(card.dubbing_tts_credits_per_shot),
            tts_assembly_credits=int(card.dubbing_tts_credits_per_shot),
        )

    def quote_translation(
        self,
        *,
        target_locale: str = "en-US",
        version: str | None = None,
    ) -> SellQuote:
        card = self.get_card(version)
        if card.translation_credits_per_project_locale is None:
            raise SellPriceSpecNotFound(
                f"translation_credits_per_project_locale is not priced in sell price card {card.version}."
            )
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key=f"translation:{target_locale.strip()}",
            credits=int(card.translation_credits_per_project_locale),
        )

    def quote_video_project(
        self,
        *,
        shot_provider_durations: Sequence[int],
        aspect_ratio: str,
        quality_tier: str = "standard",
        include_voiceover: bool = True,
        version: str | None = None,
    ) -> SellQuote:
        if not shot_provider_durations:
            raise SellPriceSpecNotFound("At least one shot duration is required for quoting.")
        card = self.get_card(version)
        video_total = 0
        for req_sec in shot_provider_durations:
            q = self.quote_shot_video(
                provider_duration_seconds=int(req_sec),
                quality_tier=quality_tier,
                aspect_ratio=aspect_ratio,
                version=card.version,
            )
            video_total += q.credits
        tts_total = (
            card.tts_assembly_credits_per_shot * len(shot_provider_durations)
            if include_voiceover
            else 0
        )
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key=(
                f"video:{quality_tier.strip().lower()}:{sum(shot_provider_durations)}s:"
                f"{aspect_ratio.strip()}:vo={int(include_voiceover)}"
            ),
            credits=video_total + tts_total,
            video_credits=video_total,
            tts_assembly_credits=tts_total,
        )

    def quote_mcp_workflow(
        self,
        *,
        workflow: str,
        version: str | None = None,
    ) -> SellQuote:
        card = self.get_card(version)
        credits = card.mcp_workflow_credits.get(workflow.strip())
        if credits is None:
            raise SellPriceSpecNotFound(
                f"MCP workflow {workflow!r} is not priced in sell price card {card.version}."
            )
        return SellQuote(
            version=card.version,
            provisional=card.provisional,
            spec_key=f"mcp:{workflow.strip()}",
            credits=credits,
        )

    def assert_cost_within_cap(
        self,
        *,
        sell_credits: int,
        estimated_cost_cny: Decimal,
        version: str | None = None,
    ) -> None:
        card = self.get_card(version)
        if estimated_cost_cny <= _ZERO:
            return
        max_allowed = Decimal(sell_credits) * card.max_variable_cost_per_credit_cny
        if sell_credits <= 0 or estimated_cost_cny > max_allowed:
            raise CostCapExceeded(
                f"Estimated cost ¥{estimated_cost_cny} exceeds D-75 cap "
                f"¥{max_allowed} ({sell_credits} credits × ¥{card.max_variable_cost_per_credit_cny})."
            )

    def assert_included_cost_within_cap(
        self,
        *,
        projected_project_included_cost_cny: Decimal,
        version: str | None = None,
    ) -> Decimal:
        """Enforce D-75 per-project cumulative cost cap for ':included' sell operations."""
        card = self.get_card(version)
        cap = card.included_operation_max_cost_cny_per_project
        if projected_project_included_cost_cny > cap:
            raise CostCapExceeded(
                f"Projected included operation cost ¥{projected_project_included_cost_cny} "
                f"exceeds per-project D-75 cap ¥{cap} (version {card.version})."
            )
        return cap

    def quality_tier_for_resolution(self, resolution: str | None) -> str:
        norm = (resolution or "").strip().lower()
        if norm in {"2k", "4k", "1080p", "high"}:
            return "high"
        return "standard"


def load_sell_price_card_registry(
    path: Path | None = None,
    *,
    default_version_override: str | None = None,
) -> SellPriceCardRegistry:
    target_path = path or _DEFAULT_CATALOG_PATH
    raw = json.loads(target_path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise PriceCardError("Sell price card catalog must be a JSON object.")
    cards_raw = raw.get("cards")
    if not isinstance(cards_raw, list) or not cards_raw:
        raise PriceCardError("Sell price card catalog must contain a non-empty cards list.")
    cards: dict[str, SellPriceCard] = {}
    for entry in cards_raw:
        if not isinstance(entry, Mapping):
            raise PriceCardError("Each sell price card entry must be an object.")
        card = parse_sell_price_card(entry)
        if card.version in cards:
            raise PriceCardError(f"Duplicate sell price card version: {card.version}")
        cards[card.version] = card
    default_version = default_version_override or str(
        raw.get("default_version") or DEFAULT_SELL_PRICE_CARD_VERSION
    )
    return SellPriceCardRegistry(cards, default_version=default_version)


_DEFAULT_SELL_REGISTRY: SellPriceCardRegistry | None = None
_DEFAULT_SELL_REGISTRY_PATH: str | None = None


def get_default_sell_price_card_registry(
    *,
    version_override: str | None = None,
    catalog_path_override: str | None = None,
) -> SellPriceCardRegistry:
    global _DEFAULT_SELL_REGISTRY, _DEFAULT_SELL_REGISTRY_PATH
    from app.settings import settings

    configured_path = (
        catalog_path_override
        if catalog_path_override is not None
        else settings.sell_price_card_path
    ).strip()
    target_path = Path(configured_path) if configured_path else _DEFAULT_CATALOG_PATH
    if _DEFAULT_SELL_REGISTRY is None or _DEFAULT_SELL_REGISTRY_PATH != str(target_path):
        _DEFAULT_SELL_REGISTRY = load_sell_price_card_registry(target_path)
        _DEFAULT_SELL_REGISTRY_PATH = str(target_path)
    default_ver = version_override or settings.sell_price_card_version
    if default_ver and default_ver != _DEFAULT_SELL_REGISTRY.default_version:
        return SellPriceCardRegistry(
            {v: _DEFAULT_SELL_REGISTRY.get_card(v) for v in _DEFAULT_SELL_REGISTRY.versions()},
            default_version=default_ver,
        )
    return _DEFAULT_SELL_REGISTRY


def quote_mcp_workflow_with_confirmation(
    *,
    workflow: str,
    single_run_cap: int,
    confirmation_base_url: str = "",
    version: str | None = None,
    registry: SellPriceCardRegistry | None = None,
) -> dict[str, Any]:
    """Reusable MCP quoting helper for B6 (includes confirmation_url when over cap)."""
    reg = registry or get_default_sell_price_card_registry(version_override=version)
    quote = reg.quote_mcp_workflow(workflow=workflow, version=version)
    exceeds_cap = quote.credits > single_run_cap
    confirmation_url: str | None = None
    if exceeds_cap and confirmation_base_url.strip():
        base = confirmation_base_url.strip().rstrip("/")
        qs = urlencode(
            {
                "workflow": workflow,
                "credits": str(quote.credits),
                "price_card_version": quote.version,
            }
        )
        confirmation_url = f"{base}/credits/confirm?{qs}"
    return {
        "workflow": workflow,
        "estimated_credits": quote.credits,
        "credit_ceiling": single_run_cap,
        "price_card_version": quote.version,
        "provisional": quote.provisional,
        "requires_user_confirmation": quote.credits > 0,
        "exceeds_single_run_cap": exceeds_cap,
        "confirmation_url": confirmation_url,
    }
