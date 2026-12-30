"""Versioned synthetic price card schema, loader, and D-75 cost-cap evaluator."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal

BillingOperation = Literal[
    "text",
    "image",
    "video",
    "tts",
    "avatar_video",
    "lip_sync",
    "dubbing_tts",
    "translation",
]
_TOKEN_PRICED_OPERATIONS: frozenset[str] = frozenset({"text", "translation"})
_ALLOWED_BILLING_OPERATIONS: frozenset[str] = frozenset(
    {"text", "image", "video", "tts", "avatar_video", "lip_sync", "dubbing_tts", "translation"}
)
BillingCurrency = Literal["CNY", "USD"]

DEFAULT_FX_USD_CNY = Decimal("7.30")
DEFAULT_MAX_COST_PER_CREDIT_CNY = Decimal("0.025")
DEFAULT_TARGET_COST_PER_CREDIT_CNY = Decimal("0.020")
DEFAULT_PRICE_CARD_VERSION = "synthetic-2026-12-v1"
COST_QUANTIZE = Decimal("0.000001")
_ZERO = Decimal(0)
_ONE_THOUSAND = Decimal(1000)
_SIZE_PATTERN = re.compile(r"^\s*(\d+)\s*[xX]\s*(\d+)\s*$")
_SYNTHETIC_CATALOG_PATH = Path(__file__).with_name("synthetic_price_cards.json")
_EXEMPT_ZERO_COST_MODELS = frozenset({"deterministic-v1"})


class PriceCardError(Exception):
    code = "PRICE_CARD_INVALID"


class PriceCardModelUnpriced(PriceCardError):
    code = "PRICE_CARD_MODEL_UNPRICED"


class CostCapExceeded(PriceCardError):
    code = "COST_CAP_EXCEEDED"


class LiveChargeLockedError(Exception):
    code = "LIVE_CHARGE_LOCKED"


@dataclass(frozen=True, slots=True)
class PriceCardRule:
    operation: BillingOperation
    model: str
    currency: BillingCurrency
    unit: Literal["second", "image", "1k_chars", "1k_tokens"]
    resolution: str | None = None
    unit_price: Decimal | None = None
    input_unit_price: Decimal | None = None
    output_unit_price: Decimal | None = None
    credits_per_unit: Decimal | None = None

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise PriceCardError("Price card rule model must be non-empty.")
        if self.operation in _TOKEN_PRICED_OPERATIONS:
            if self.input_unit_price is None or self.output_unit_price is None:
                raise PriceCardError(
                    f"{self.operation.capitalize()} rule for {self.model} requires "
                    "input_unit_price and output_unit_price."
                )
            if self.input_unit_price < _ZERO or self.output_unit_price < _ZERO:
                raise PriceCardError(
                    f"{self.operation.capitalize()} rule prices for {self.model} must be non-negative."
                )
        else:
            if self.unit_price is None or self.unit_price < _ZERO:
                raise PriceCardError(
                    f"Rule unit_price for {self.operation}:{self.model} must be non-negative."
                )
        if self.credits_per_unit is not None and self.credits_per_unit <= _ZERO:
            raise PriceCardError(
                f"Rule credits_per_unit for {self.operation}:{self.model} must be positive."
            )


@dataclass(frozen=True, slots=True)
class PriceCard:
    version: str
    effective_from: datetime
    is_synthetic: bool
    rules: tuple[PriceCardRule, ...]
    fx_usd_cny: Decimal = DEFAULT_FX_USD_CNY
    max_variable_cost_per_credit_cny: Decimal = DEFAULT_MAX_COST_PER_CREDIT_CNY
    target_cost_per_credit_cny: Decimal = DEFAULT_TARGET_COST_PER_CREDIT_CNY
    rounding_rule: Literal["ceil_to_integer_credit"] = "ceil_to_integer_credit"

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise PriceCardError("Price card version must be non-empty.")
        if self.fx_usd_cny <= _ZERO:
            raise PriceCardError("fx_usd_cny must be positive.")
        if self.max_variable_cost_per_credit_cny <= _ZERO:
            raise PriceCardError("max_variable_cost_per_credit_cny must be positive.")
        if self.target_cost_per_credit_cny <= _ZERO:
            raise PriceCardError("target_cost_per_credit_cny must be positive.")
        if self.rounding_rule != "ceil_to_integer_credit":
            raise PriceCardError(f"Unsupported rounding_rule: {self.rounding_rule}")


@dataclass(frozen=True, slots=True)
class PricingQuote:
    price_card_version: str
    pricing_mode: Literal["synthetic", "live"]
    cost_basis: Literal["synthetic_price_card", "deterministic_exempt"]
    operation: BillingOperation
    model: str
    resolution: str | None
    units: dict[str, Any]
    credits: int
    estimated_cost_cny: Decimal
    cost_per_credit_cny: Decimal
    currency: BillingCurrency = "CNY"
    cost_cap_breach_post_hoc: bool = False
    usage_estimated: bool = False

    def to_receipt_fields(self) -> dict[str, Any]:
        return {
            "price_card_version": self.price_card_version,
            "pricing_mode": self.pricing_mode,
            "cost_basis": self.cost_basis,
            "currency": self.currency,
            "credits": self.credits,
            "estimated_cost": float(self.estimated_cost_cny),
            "estimated_cost_cny": str(self.estimated_cost_cny),
            "cost_per_credit_cny": str(self.cost_per_credit_cny),
            "cost_cap_breach_post_hoc": self.cost_cap_breach_post_hoc,
            "usage_estimated": self.usage_estimated,
            "live_charge_applied": False,
        }


def _to_decimal(value: object, field_name: str) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or value is None:
        raise PriceCardError(f"Invalid decimal value for {field_name}.")
    try:
        parsed = Decimal(str(value))
    except Exception as exc:
        raise PriceCardError(f"Invalid decimal value for {field_name}: {value!r}") from exc
    if not parsed.is_finite():
        raise PriceCardError(f"Non-finite decimal value for {field_name}: {value!r}")
    return parsed


def _parse_iso_datetime(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise PriceCardError("Price card effective_from must be an ISO-8601 string.")
    normalized = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise PriceCardError(f"Invalid effective_from timestamp: {value!r}") from exc


def parse_price_card(payload: Mapping[str, Any]) -> PriceCard:
    rules_raw = payload.get("rules")
    if not isinstance(rules_raw, list) or not rules_raw:
        raise PriceCardError("Price card rules must be a non-empty list.")
    rules: list[PriceCardRule] = []
    for raw in rules_raw:
        if not isinstance(raw, Mapping):
            raise PriceCardError("Each price card rule must be an object.")
        op = raw.get("operation")
        if op not in _ALLOWED_BILLING_OPERATIONS:
            raise PriceCardError(f"Unsupported operation in price card: {op!r}")
        currency = raw.get("currency", "CNY")
        if currency not in {"CNY", "USD"}:
            raise PriceCardError(f"Unsupported currency in price card: {currency!r}")
        unit = raw.get("unit")
        if unit not in {"second", "image", "1k_chars", "1k_tokens"}:
            raise PriceCardError(f"Unsupported unit in price card: {unit!r}")
        resolution_raw = raw.get("resolution")
        resolution = str(resolution_raw).strip() if resolution_raw is not None else None
        rules.append(
            PriceCardRule(
                operation=op,
                model=str(raw.get("model") or "").strip(),
                resolution=resolution or None,
                currency=currency,
                unit=unit,
                unit_price=(
                    _to_decimal(raw["unit_price"], "unit_price")
                    if raw.get("unit_price") is not None
                    else None
                ),
                input_unit_price=(
                    _to_decimal(raw["input_unit_price"], "input_unit_price")
                    if raw.get("input_unit_price") is not None
                    else None
                ),
                output_unit_price=(
                    _to_decimal(raw["output_unit_price"], "output_unit_price")
                    if raw.get("output_unit_price") is not None
                    else None
                ),
                credits_per_unit=(
                    _to_decimal(raw["credits_per_unit"], "credits_per_unit")
                    if raw.get("credits_per_unit") is not None
                    else None
                ),
            )
        )
    return PriceCard(
        version=str(payload.get("version") or "").strip(),
        effective_from=_parse_iso_datetime(payload.get("effective_from")),
        is_synthetic=bool(payload.get("is_synthetic", False)),
        fx_usd_cny=_to_decimal(payload.get("fx_usd_cny", DEFAULT_FX_USD_CNY), "fx_usd_cny"),
        max_variable_cost_per_credit_cny=_to_decimal(
            payload.get("max_variable_cost_per_credit_cny", DEFAULT_MAX_COST_PER_CREDIT_CNY),
            "max_variable_cost_per_credit_cny",
        ),
        target_cost_per_credit_cny=_to_decimal(
            payload.get("target_cost_per_credit_cny", DEFAULT_TARGET_COST_PER_CREDIT_CNY),
            "target_cost_per_credit_cny",
        ),
        rounding_rule=payload.get("rounding_rule", "ceil_to_integer_credit"),
        rules=tuple(rules),
    )


def normalize_image_resolution(size_or_resolution: str | None) -> str:
    if not size_or_resolution:
        return "1K"
    raw = size_or_resolution.strip()
    upper = raw.upper()
    if upper in {"1K", "2K", "4K"}:
        return upper
    match = _SIZE_PATTERN.fullmatch(raw)
    if match is None:
        return "1K"
    long_edge = max(int(match.group(1)), int(match.group(2)))
    if long_edge >= 3000:
        return "4K"
    if long_edge >= 1500:
        return "2K"
    return "1K"


def estimate_text_tokens(text: str, *, max_output_tokens: int = 2500) -> tuple[int, int]:
    """Conservative deterministic token estimate for reservation (UTF-8 aware)."""
    stripped = text.strip()
    if not stripped:
        return 1, max(1, max_output_tokens)
    # Roughly 1 token per 2.5 chars mixes Chinese/English safely without external tokenizers.
    prompt_tokens = max(1, math.ceil(len(stripped) / 2.5))
    return prompt_tokens, max(1, max_output_tokens)


def extract_text_usage_tokens(
    usage: Mapping[str, Any] | None,
    *,
    prompt_text: str = "",
    output_text: str = "",
) -> tuple[int, int, bool]:
    """Extract (prompt_tokens, completion_tokens, estimated) from provider usage dict."""
    if isinstance(usage, Mapping):
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        if prompt is None:
            prompt = usage.get("input_tokens")
        if completion is None:
            completion = usage.get("output_tokens")
        if isinstance(prompt, int) and not isinstance(prompt, bool) and prompt >= 0 and (
            isinstance(completion, int) and not isinstance(completion, bool) and completion >= 0
        ):
            return prompt, completion, False
    est_prompt = max(1, math.ceil(len(prompt_text.strip()) / 2.5)) if prompt_text.strip() else 1
    est_completion = max(1, math.ceil(len(output_text.strip()) / 2.5)) if output_text.strip() else 0
    return est_prompt, est_completion, True


def _quantize_money(value: Decimal) -> Decimal:
    return value.quantize(COST_QUANTIZE, rounding=ROUND_HALF_UP)


class PriceCardRegistry:
    """In-memory versioned price card registry (never mutates historical versions)."""

    def __init__(
        self,
        cards: Mapping[str, PriceCard],
        *,
        default_version: str,
    ) -> None:
        if default_version not in cards:
            raise PriceCardError(f"Default price card version {default_version!r} is missing.")
        self._cards = dict(cards)
        self._default_version = default_version

    @property
    def default_version(self) -> str:
        return self._default_version

    def versions(self) -> tuple[str, ...]:
        return tuple(self._cards.keys())

    def get_card(self, version: str | None = None) -> PriceCard:
        target = version or self._default_version
        card = self._cards.get(target)
        if card is None:
            raise PriceCardError(f"Unknown price card version: {target!r}")
        return card

    def with_card(self, card: PriceCard, *, make_default: bool = False) -> PriceCardRegistry:
        cards = dict(self._cards)
        cards[card.version] = card
        return PriceCardRegistry(
            cards,
            default_version=card.version if make_default else self._default_version,
        )

    def _find_rule(
        self,
        card: PriceCard,
        operation: BillingOperation,
        model: str,
        resolution: str | None,
    ) -> PriceCardRule | None:
        normalized_model = model.strip()
        normalized_res = resolution.strip() if resolution else None
        if normalized_res:
            for rule in card.rules:
                if (
                    rule.operation == operation
                    and rule.model == normalized_model
                    and rule.resolution is not None
                    and rule.resolution.lower() == normalized_res.lower()
                ):
                    return rule
        for rule in card.rules:
            if rule.operation == operation and rule.model == normalized_model and rule.resolution is None:
                return rule
        # Image/video fallback to default 1K/lower-res rule only when caller omitted resolution.
        if normalized_res is None:
            for rule in card.rules:
                if rule.operation == operation and rule.model == normalized_model:
                    return rule
        return None

    def quote(
        self,
        *,
        operation: BillingOperation,
        model: str,
        units: Mapping[str, Any],
        resolution: str | None = None,
        version: str | None = None,
        enforce_cost_cap: bool = True,
        usage_estimated: bool = False,
    ) -> PricingQuote:
        card = self.get_card(version)
        normalized_model = model.strip()
        if normalized_model in _EXEMPT_ZERO_COST_MODELS:
            return PricingQuote(
                price_card_version=card.version,
                pricing_mode="synthetic" if card.is_synthetic else "live",
                cost_basis="deterministic_exempt",
                operation=operation,
                model=normalized_model,
                resolution=resolution,
                units=dict(units),
                credits=0,
                estimated_cost_cny=_quantize_money(_ZERO),
                cost_per_credit_cny=_quantize_money(_ZERO),
                currency="CNY",
                cost_cap_breach_post_hoc=False,
                usage_estimated=False,
            )

        effective_resolution = (
            normalize_image_resolution(resolution) if operation == "image" else resolution
        )
        rule = self._find_rule(card, operation, normalized_model, effective_resolution)
        if rule is None:
            raise PriceCardModelUnpriced(
                f"No price card entry for {operation}:{normalized_model}"
                + (f" ({effective_resolution})" if effective_resolution else "")
                + f" in version {card.version}."
            )

        raw_cost, quantity_for_credits = self._compute_raw_cost(operation, rule, units)
        fx = card.fx_usd_cny if rule.currency == "USD" else Decimal(1)
        cost_cny = _quantize_money(raw_cost * fx)

        if cost_cny == _ZERO:
            credits = 0
            cost_per_credit_cny = _quantize_money(_ZERO)
        else:
            if rule.credits_per_unit is not None:
                raw_credits = quantity_for_credits * rule.credits_per_unit
            else:
                raw_credits = cost_cny / card.target_cost_per_credit_cny
            credits = max(1, int(raw_credits.to_integral_value(rounding=ROUND_CEILING)))
            cost_per_credit_cny = _quantize_money(cost_cny / Decimal(credits))

        exceeds_cap = (
            credits > 0 and cost_per_credit_cny > card.max_variable_cost_per_credit_cny
        )
        if exceeds_cap and enforce_cost_cap:
            raise CostCapExceeded(
                f"Variable cost ¥{cost_per_credit_cny}/credit exceeds D-75 cap "
                f"¥{card.max_variable_cost_per_credit_cny}/credit for {operation}:{normalized_model}."
            )

        return PricingQuote(
            price_card_version=card.version,
            pricing_mode="synthetic" if card.is_synthetic else "live",
            cost_basis="synthetic_price_card",
            operation=operation,
            model=normalized_model,
            resolution=effective_resolution,
            units=dict(units),
            credits=credits,
            estimated_cost_cny=cost_cny,
            cost_per_credit_cny=cost_per_credit_cny,
            currency="CNY",
            cost_cap_breach_post_hoc=exceeds_cap,
            usage_estimated=usage_estimated,
        )

    def recompute_from_receipt(
        self,
        *,
        version: str,
        operation: BillingOperation,
        model: str,
        units: Mapping[str, Any],
        resolution: str | None = None,
    ) -> PricingQuote:
        return self.quote(
            operation=operation,
            model=model,
            units=units,
            resolution=resolution,
            version=version,
            enforce_cost_cap=False,
        )

    @staticmethod
    def _compute_raw_cost(
        operation: BillingOperation,
        rule: PriceCardRule,
        units: Mapping[str, Any],
    ) -> tuple[Decimal, Decimal]:
        if operation in {"video", "avatar_video", "lip_sync"}:
            seconds = max(_ZERO, _to_decimal(units.get("seconds", 0), "units.seconds"))
            assert rule.unit_price is not None
            return seconds * rule.unit_price, seconds
        if operation == "image":
            images = max(_ZERO, _to_decimal(units.get("images", 0), "units.images"))
            assert rule.unit_price is not None
            return images * rule.unit_price, images
        if operation in {"tts", "dubbing_tts"}:
            chars = max(_ZERO, _to_decimal(units.get("characters", 0), "units.characters"))
            assert rule.unit_price is not None
            thousands = chars / _ONE_THOUSAND
            return thousands * rule.unit_price, thousands
        prompt_tokens = max(
            _ZERO,
            _to_decimal(
                units.get("prompt_tokens", units.get("input_tokens", 0)),
                "units.prompt_tokens",
            ),
        )
        completion_tokens = max(
            _ZERO,
            _to_decimal(
                units.get("completion_tokens", units.get("output_tokens", 0)),
                "units.completion_tokens",
            ),
        )
        assert rule.input_unit_price is not None
        assert rule.output_unit_price is not None
        in_k = prompt_tokens / _ONE_THOUSAND
        out_k = completion_tokens / _ONE_THOUSAND
        return (
            in_k * rule.input_unit_price + out_k * rule.output_unit_price,
            in_k + out_k,
        )


def load_synthetic_price_card_registry(
    path: Path = _SYNTHETIC_CATALOG_PATH,
    *,
    default_version_override: str | None = None,
) -> PriceCardRegistry:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise PriceCardError("Price card catalog must be a JSON object.")
    cards_raw = raw.get("cards")
    if not isinstance(cards_raw, list) or not cards_raw:
        raise PriceCardError("Price card catalog must contain a non-empty cards list.")
    cards: dict[str, PriceCard] = {}
    for entry in cards_raw:
        if not isinstance(entry, Mapping):
            raise PriceCardError("Each card entry must be a JSON object.")
        card = parse_price_card(entry)
        if card.version in cards:
            raise PriceCardError(f"Duplicate price card version: {card.version}")
        cards[card.version] = card
    default_version = default_version_override or str(
        raw.get("default_version") or DEFAULT_PRICE_CARD_VERSION
    )
    return PriceCardRegistry(cards, default_version=default_version)


_DEFAULT_REGISTRY: PriceCardRegistry | None = None


def get_default_price_card_registry(version_override: str | None = None) -> PriceCardRegistry:
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = load_synthetic_price_card_registry()
    if version_override and version_override != _DEFAULT_REGISTRY.default_version:
        return PriceCardRegistry(
            {v: _DEFAULT_REGISTRY.get_card(v) for v in _DEFAULT_REGISTRY.versions()},
            default_version=version_override,
        )
    return _DEFAULT_REGISTRY
