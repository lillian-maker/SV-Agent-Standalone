from __future__ import annotations

import re
from datetime import date
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.common.canonical import CanonicalJsonVersion, canonical_digest

MAX_ROLLING_DAYS = 366
MAX_DATE_SPAN_DAYS = 732

FORBIDDEN_RAW_MARKET_CODES: frozenset[str] = frozenset({"UK", "EU", "GLOBAL"})

# Official ISO-3166-1 alpha-2 assigned country/territory codes (excludes UK/EU/GLOBAL).
ISO_3166_1_ALPHA2_CODES: frozenset[str] = frozenset(
    {
        "AD", "AE", "AF", "AG", "AI", "AL", "AM", "AO", "AQ", "AR", "AS", "AT",
        "AU", "AW", "AX", "AZ", "BA", "BB", "BD", "BE", "BF", "BG", "BH", "BI",
        "BJ", "BL", "BM", "BN", "BO", "BQ", "BR", "BS", "BT", "BV", "BW", "BY",
        "BZ", "CA", "CC", "CD", "CF", "CG", "CH", "CI", "CK", "CL", "CM", "CN",
        "CO", "CR", "CU", "CV", "CW", "CX", "CY", "CZ", "DE", "DJ", "DK", "DM",
        "DO", "DZ", "EC", "EE", "EG", "EH", "ER", "ES", "ET", "FI", "FJ", "FK",
        "FM", "FO", "FR", "GA", "GB", "GD", "GE", "GF", "GG", "GH", "GI", "GL",
        "GM", "GN", "GP", "GQ", "GR", "GS", "GT", "GU", "GW", "GY", "HK", "HM",
        "HN", "HR", "HT", "HU", "ID", "IE", "IL", "IM", "IN", "IO", "IQ", "IR",
        "IS", "IT", "JE", "JM", "JO", "JP", "KE", "KG", "KH", "KI", "KM", "KN",
        "KP", "KR", "KW", "KY", "KZ", "LA", "LB", "LC", "LI", "LK", "LR", "LS",
        "LT", "LU", "LV", "LY", "MA", "MC", "MD", "ME", "MF", "MG", "MH", "MK",
        "ML", "MM", "MN", "MO", "MP", "MQ", "MR", "MS", "MT", "MU", "MV", "MW",
        "MX", "MY", "MZ", "NA", "NC", "NE", "NF", "NG", "NI", "NL", "NO", "NP",
        "NR", "NU", "NZ", "OM", "PA", "PE", "PF", "PG", "PH", "PK", "PL", "PM",
        "PN", "PR", "PS", "PT", "PW", "PY", "QA", "RE", "RO", "RS", "RU", "RW",
        "SA", "SB", "SC", "SD", "SE", "SG", "SH", "SI", "SJ", "SK", "SL", "SM",
        "SN", "SO", "SR", "SS", "ST", "SV", "SX", "SY", "SZ", "TC", "TD", "TF",
        "TG", "TH", "TJ", "TK", "TL", "TM", "TN", "TO", "TR", "TT", "TV", "TW",
        "TZ", "UA", "UG", "UM", "US", "UY", "UZ", "VA", "VC", "VE", "VG", "VI",
        "VN", "VU", "WF", "WS", "YE", "YT", "ZA", "ZM", "ZW",
    }
)

CHANNEL_UNIVERSE: tuple[str, ...] = (
    "amazon",
    "shopify",
    "tiktok_shop",
    "meta_ads",
    "tiktok_ads",
    "google_ads",
    "youtube",
    "instagram",
    "reddit",
)
CHANNEL_UNIVERSE_SET: frozenset[str] = frozenset(CHANNEL_UNIVERSE)

CHANNEL_LABELS: dict[str, str] = {
    "amazon": "Amazon",
    "shopify": "Shopify",
    "tiktok_shop": "TikTok Shop",
    "meta_ads": "Meta Ads",
    "tiktok_ads": "TikTok Ads",
    "google_ads": "Google Ads",
    "youtube": "YouTube",
    "instagram": "Instagram",
    "reddit": "Reddit",
}

# ISO-4217 currency codes commonly used in cross-border commerce (includes D-87.7 zero-minor).
ISO_4217_CURRENCY_CODES: frozenset[str] = frozenset(
    {
        "AED", "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AUD", "AWG", "AZN",
        "BAM", "BBD", "BDT", "BGN", "BHD", "BIF", "BMD", "BND", "BOB", "BRL",
        "BSD", "BTN", "BWP", "BYN", "BZD", "CAD", "CDF", "CHF", "CLP", "CNY",
        "COP", "CRC", "CUP", "CVE", "CZK", "DJF", "DKK", "DOP", "DZD", "EGP",
        "ERN", "ETB", "EUR", "FJD", "FKP", "GBP", "GEL", "GHS", "GIP", "GMD",
        "GNF", "GTQ", "GYD", "HKD", "HNL", "HTG", "HUF", "IDR", "ILS", "INR",
        "IQD", "IRR", "ISK", "JMD", "JOD", "JPY", "KES", "KGS", "KHR", "KMF",
        "KPW", "KRW", "KWD", "KYD", "KZT", "LAK", "LBP", "LKR", "LRD", "LSL",
        "LYD", "MAD", "MDL", "MGA", "MKD", "MMK", "MNT", "MOP", "MRU", "MUR",
        "MVR", "MWK", "MXN", "MYR", "MZN", "NAD", "NGN", "NIO", "NOK", "NPR",
        "NZD", "OMR", "PAB", "PEN", "PGK", "PHP", "PKR", "PLN", "PYG", "QAR",
        "RON", "RSD", "RUB", "RWF", "SAR", "SBD", "SCR", "SDG", "SEK", "SGD",
        "SHP", "SLE", "SLL", "SOS", "SRD", "SSP", "STN", "SVC", "SYP", "SZL",
        "THB", "TJS", "TMT", "TND", "TOP", "TRY", "TTD", "TWD", "TZS", "UAH",
        "UGX", "USD", "UYU", "UZS", "VES", "VND", "VUV", "WST", "XAF", "XCD",
        "XOF", "XPF", "YER", "ZAR", "ZMW", "ZWL",
    }
)

# D-87.7: ISO-4217 zero-decimal currencies (minor-unit multiplier == 1, never x100).
ZERO_MINOR_UNIT_CURRENCIES: frozenset[str] = frozenset(
    {
        "BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "PYG",
        "RWF", "UGX", "VND", "VUV", "XAF", "XOF", "XPF",
    }
)

_BRAND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_MARKET_RE = re.compile(r"^[A-Z]{2}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PRODUCT_RE = re.compile(r"^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9_./:-]{1,119}$")
_CAMPAIGN_RE = re.compile(r"^(?!\*$|none$)[A-Za-z0-9][A-Za-z0-9_.:-]{1,79}$")
_ASIN_RE = re.compile(r"\bB0[A-Z0-9]{8}\b")
_SECRET_RE = re.compile(
    r"(?:^|[^a-z0-9])sk-[a-z0-9_-]{6,}|\bakia[0-9a-z]{12,}\b|\bghp_[a-z0-9]{10,}\b|\bbearer\s+[a-z0-9._-]+",
    re.IGNORECASE,
)

ExecutionChannel = Literal[
    "amazon",
    "shopify",
    "tiktok_shop",
    "meta_ads",
    "tiktok_ads",
    "google_ads",
    "youtube",
    "instagram",
    "reddit",
]


class InvalidOperatingScopeError(ValueError):
    code = "INVALID_OPERATING_SCOPE"


def validate_iso_market_code(code: str) -> str:
    """Validate an uppercase ISO-3166-1 alpha-2 market code, rejecting UK/EU/GLOBAL."""
    if not isinstance(code, str):
        raise InvalidOperatingScopeError("market must be a string")
    if code in FORBIDDEN_RAW_MARKET_CODES:
        raise InvalidOperatingScopeError(
            f"market '{code}' is forbidden in execution scope; use ISO-3166-1 alpha-2"
        )
    if not _MARKET_RE.match(code) or code not in ISO_3166_1_ALPHA2_CODES:
        raise InvalidOperatingScopeError(f"invalid ISO-3166-1 alpha-2 market code: '{code}'")
    return code


def normalize_legacy_market_code(code: str) -> str | None:
    """Map legacy scalar market codes for historical backfill only (UK -> GB)."""
    if not isinstance(code, str):
        return None
    normalized = code.strip().upper()
    if normalized == "UK":
        return "GB"
    if normalized in FORBIDDEN_RAW_MARKET_CODES:
        return None
    if normalized in ISO_3166_1_ALPHA2_CODES:
        return normalized
    return None


def validate_execution_channel(channel: str) -> str:
    """Validate a channel against the closed 9-channel execution scope universe."""
    if not isinstance(channel, str) or channel not in CHANNEL_UNIVERSE_SET:
        raise InvalidOperatingScopeError(f"invalid execution channel: '{channel}'")
    return channel


def validate_iso_currency(currency: str) -> str:
    """Validate an uppercase ISO-4217 3-letter currency code."""
    if not isinstance(currency, str) or currency not in ISO_4217_CURRENCY_CODES:
        raise InvalidOperatingScopeError(f"invalid ISO-4217 currency code: '{currency}'")
    return currency


def validate_iana_timezone(tz: str) -> str:
    """Validate an IANA timezone name via the stdlib tz database."""
    if not isinstance(tz, str) or not tz or tz != tz.strip() or len(tz) > 64:
        raise InvalidOperatingScopeError(f"invalid timezone: '{tz}'")
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidOperatingScopeError(f"unknown IANA timezone: '{tz}'") from exc
    return tz


def currency_minor_unit_multiplier(currency: str) -> int:
    """Return minor-unit multiplier for *currency* (1 for zero-minor currencies per D-87.7)."""
    normalized = validate_iso_currency(currency)
    return 1 if normalized in ZERO_MINOR_UNIT_CURRENCIES else 100


def parse_strict_iso_date(value: str) -> date:
    """Parse a strict YYYY-MM-DD Gregorian calendar date."""
    if not isinstance(value, str) or not _DATE_RE.match(value):
        raise InvalidOperatingScopeError(f"invalid calendar date format: '{value}'")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise InvalidOperatingScopeError(f"invalid Gregorian calendar date: '{value}'") from exc


class StoreExecutionPeriodUnbounded(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["unbounded"] = "unbounded"


class StoreExecutionPeriodRollingDays(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["rolling_days"] = "rolling_days"
    days: int = Field(ge=1, le=MAX_ROLLING_DAYS)


class StoreExecutionPeriodDateRange(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["date_range"] = "date_range"
    start_date: str
    end_date: str

    @model_validator(mode="after")
    def validate_calendar_span(self) -> StoreExecutionPeriodDateRange:
        start = parse_strict_iso_date(self.start_date)
        end = parse_strict_iso_date(self.end_date)
        if end < start:
            raise ValueError("period start_date must be <= end_date")
        if (end - start).days > MAX_DATE_SPAN_DAYS:
            raise ValueError(f"period date span exceeds {MAX_DATE_SPAN_DAYS} days")
        return self


StoreExecutionPeriod = (
    StoreExecutionPeriodUnbounded
    | StoreExecutionPeriodRollingDays
    | StoreExecutionPeriodDateRange
)


class StoreExecutionScope(BaseModel):
    """6-dimension execution scope aligned with sage-operating-scope-v1 (D-88.1)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0"] = "1.0"
    brand: tuple[str, ...]
    market: Literal["*"] | tuple[str, ...]
    channel: Literal["*"] | tuple[str, ...]
    product: Literal["*"] | tuple[str, ...]
    period: StoreExecutionPeriod
    campaign: Literal["*", "none"] | tuple[str, ...]

    @model_validator(mode="after")
    def validate_dimensions(self) -> StoreExecutionScope:
        if not 1 <= len(self.brand) <= 50:
            raise ValueError("brand must contain between 1 and 50 items")
        if len(set(self.brand)) != len(self.brand):
            raise ValueError("brand items must be unique")
        for item in self.brand:
            if not _BRAND_RE.match(item):
                raise ValueError(f"invalid brand slug: '{item}'")

        if self.market != "*":
            if not 1 <= len(self.market) <= 60:
                raise ValueError("market must contain between 1 and 60 items")
            if len(set(self.market)) != len(self.market):
                raise ValueError("market items must be unique")
            for code in self.market:
                validate_iso_market_code(code)

        if self.channel != "*":
            if not 1 <= len(self.channel) <= len(CHANNEL_UNIVERSE):
                raise ValueError(f"channel must contain between 1 and {len(CHANNEL_UNIVERSE)} items")
            if len(set(self.channel)) != len(self.channel):
                raise ValueError("channel items must be unique")
            for ch in self.channel:
                validate_execution_channel(ch)

        if self.product != "*":
            if not 1 <= len(self.product) <= 200:
                raise ValueError("product must contain between 1 and 200 items")
            if len(set(self.product)) != len(self.product):
                raise ValueError("product items must be unique")
            for prod in self.product:
                if not _PRODUCT_RE.match(prod):
                    raise ValueError(f"invalid product reference: '{prod}'")
                if _ASIN_RE.search(prod):
                    raise ValueError("real ASIN literals are forbidden in product scope")
                if _SECRET_RE.search(prod):
                    raise ValueError("secret-like material is forbidden in product scope")

        if self.campaign not in ("*", "none"):
            if not 1 <= len(self.campaign) <= 100:
                raise ValueError("campaign must contain between 1 and 100 items")
            if len(set(self.campaign)) != len(self.campaign):
                raise ValueError("campaign items must be unique")
            for camp in self.campaign:
                if not _CAMPAIGN_RE.match(camp):
                    raise ValueError(f"invalid campaign identifier: '{camp}'")
                if _SECRET_RE.search(camp):
                    raise ValueError("secret-like material is forbidden in campaign scope")
        return self

    def normalized(self) -> StoreExecutionScope:
        """Return a canonically sorted copy of this scope (brand/market/channel/product/campaign)."""
        return StoreExecutionScope(
            schema_version="1.0",
            brand=tuple(sorted(self.brand)),
            market="*" if self.market == "*" else tuple(sorted(self.market)),
            channel="*" if self.channel == "*" else tuple(sorted(self.channel)),
            product="*" if self.product == "*" else tuple(sorted(self.product)),
            period=self.period,
            campaign=self.campaign if self.campaign in ("*", "none") else tuple(sorted(self.campaign)),
        )

    def to_contract_dict(self) -> dict[str, Any]:
        """Serialize to JSON-Schema-compliant dict matching StoreExecutionScope."""
        canonical = self.normalized()
        return {
            "schema_version": canonical.schema_version,
            "brand": list(canonical.brand),
            "market": "*" if canonical.market == "*" else list(canonical.market),
            "channel": "*" if canonical.channel == "*" else list(canonical.channel),
            "product": "*" if canonical.product == "*" else list(canonical.product),
            "period": canonical.period.model_dump(mode="json"),
            "campaign": (
                canonical.campaign
                if canonical.campaign in ("*", "none")
                else list(canonical.campaign)
            ),
        }


def parse_store_execution_scope(raw: dict[str, Any]) -> StoreExecutionScope:
    """Validate and normalize a raw StoreExecutionScope dictionary."""
    if not isinstance(raw, dict):
        raise InvalidOperatingScopeError("operating_scope must be an object")
    if "account_label" in raw:
        raise InvalidOperatingScopeError("account_label is forbidden in StoreExecutionScope")
    try:
        return StoreExecutionScope.model_validate(raw).normalized()
    except Exception as exc:
        if isinstance(exc, InvalidOperatingScopeError):
            raise
        raise InvalidOperatingScopeError(str(exc)) from exc


def store_execution_scope_digest(scope: StoreExecutionScope) -> str:
    """Compute the strict canonical SHA-256 digest of a StoreExecutionScope."""
    return canonical_digest(scope.to_contract_dict(), version=CanonicalJsonVersion.STRICT_V2)
