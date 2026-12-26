from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.common.operating_scope import (
    CHANNEL_LABELS,
    ZERO_MINOR_UNIT_CURRENCIES,
    validate_execution_channel,
    validate_iana_timezone,
    validate_iso_currency,
    validate_iso_market_code,
)
from app.domain.products.entities import FactStatus, ProductFact

PromotionKind = Literal["percent_off", "amount_off"]

_CURRENCY_SYMBOLS: dict[str, str] = {
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "JPY": "¥",
    "CNY": "¥",
    "KRW": "₩",
}


def _decimal_text(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _format_amount(amount: Decimal, currency: str) -> str:
    text = _decimal_text(amount)
    symbol = _CURRENCY_SYMBOLS.get(currency)
    if currency == "USD":
        return f"${text}"
    if symbol is not None and currency not in {"CNY", "JPY"}:
        return f"{symbol}{text}"
    return f"{currency} {text}"


class PromotionValue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["promotion-v1"] = "promotion-v1"
    kind: PromotionKind
    percent: Decimal | None = Field(default=None, gt=0, le=100)
    amount: Decimal | None = Field(default=None, gt=0)
    currency: str | None = None
    market: str = "US"
    channel: str = "tiktok_shop"
    timezone: str = "America/Los_Angeles"
    effective_from: datetime
    effective_to: datetime

    @model_validator(mode="after")
    def validate_shape(self) -> "PromotionValue":
        validate_iso_market_code(self.market)
        validate_execution_channel(self.channel)
        validate_iana_timezone(self.timezone)
        if self.effective_from.tzinfo is None or self.effective_to.tzinfo is None:
            raise ValueError("promotion timestamps must include an offset")
        if self.effective_from >= self.effective_to:
            raise ValueError("promotion effective_from must precede effective_to")
        if self.kind == "percent_off" and (
            self.percent is None or self.amount is not None or self.currency is not None
        ):
            raise ValueError("percent promotion must include only percent")
        if self.kind == "amount_off":
            if self.amount is None or self.currency is None or self.percent is not None:
                raise ValueError("amount promotion must include amount and currency")
            validate_iso_currency(self.currency)
            # D-87.7: ISO-4217 zero-minor-unit currencies (e.g. JPY/KRW/VND) forbid fractions.
            if self.currency in ZERO_MINOR_UNIT_CURRENCIES and self.amount != int(self.amount):
                raise ValueError(
                    f"currency '{self.currency}' does not support fractional minor units"
                )
        return self


class PromotionRender(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fact_id: UUID
    text: str


def promotion_value(fact: ProductFact) -> PromotionValue:
    if fact.claim_type != "promotion":
        raise ValueError("fact is not a promotion")
    return PromotionValue.model_validate(fact.value)


def promotion_is_active(fact: ProductFact, *, now: datetime | None = None) -> bool:
    if fact.status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}:
        return False
    value = promotion_value(fact)
    observed_at = (now or datetime.now(UTC)).astimezone(UTC)
    return value.effective_from.astimezone(UTC) <= observed_at < value.effective_to.astimezone(UTC)


def promotion_claim(value: PromotionValue) -> str:
    channel_label = CHANNEL_LABELS[value.channel]
    if value.kind == "percent_off":
        assert value.percent is not None
        return f"{_decimal_text(value.percent)}% off on {channel_label} in the {value.market}."
    assert value.amount is not None and value.currency is not None
    return f"{_format_amount(value.amount, value.currency)} off on {channel_label} in the {value.market}."


def render_promotion(fact: ProductFact, *, language: str) -> PromotionRender:
    value = promotion_value(fact)
    if language.lower().startswith("zh"):
        channel_label = CHANNEL_LABELS[value.channel]
        market_label = "美国" if value.market == "US" else value.market
        if value.kind == "percent_off":
            assert value.percent is not None
            text = f"{market_label} {channel_label} 立减 {_decimal_text(value.percent)}%。"
        else:
            assert value.amount is not None and value.currency is not None
            text = f"{market_label} {channel_label} 立减 {_format_amount(value.amount, value.currency)}。"
    else:
        text = promotion_claim(value)
    return PromotionRender(fact_id=fact.id, text=text)
