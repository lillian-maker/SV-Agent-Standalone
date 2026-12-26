from __future__ import annotations

import pytest

from app.domain.common.operating_scope import (
    CHANNEL_UNIVERSE,
    InvalidOperatingScopeError,
    StoreExecutionPeriodDateRange,
    StoreExecutionPeriodRollingDays,
    StoreExecutionPeriodUnbounded,
    StoreExecutionScope,
    parse_store_execution_scope,
    store_execution_scope_digest,
)
from tests.contracts.loader import build_validator, load_schema


def _scope_validator():
    schema = load_schema("docs/contracts/schemas/sage-operating-scope-v1.schema.json")
    return build_validator(
        {
            "$schema": schema["$schema"],
            "$defs": schema["$defs"],
            "$ref": "#/$defs/StoreExecutionScope",
        }
    )


def test_valid_store_execution_scopes_match_soul_schema_and_digest_is_order_invariant() -> None:
    validator = _scope_validator()
    s1 = StoreExecutionScope(
        schema_version="1.0",
        brand=("brand_b", "brand_a"),
        market=("US", "DE", "GB"),
        channel=CHANNEL_UNIVERSE,
        product="*",
        period=StoreExecutionPeriodDateRange(
            mode="date_range",
            start_date="2026-01-01",
            end_date="2026-12-31",
        ),
        campaign="none",
    )
    s2 = StoreExecutionScope(
        schema_version="1.0",
        brand=("brand_a", "brand_b"),
        market=("GB", "US", "DE"),
        channel=tuple(reversed(CHANNEL_UNIVERSE)),  # type: ignore[arg-type]
        product="*",
        period=StoreExecutionPeriodDateRange(
            mode="date_range",
            start_date="2026-01-01",
            end_date="2026-12-31",
        ),
        campaign="none",
    )
    assert list(validator.iter_errors(s1.to_contract_dict())) == []
    assert list(validator.iter_errors(s2.to_contract_dict())) == []
    assert store_execution_scope_digest(s1) == store_execution_scope_digest(s2)

    rolling = StoreExecutionScope(
        schema_version="1.0",
        brand=("brand_a",),
        market=("JP",),
        channel=("amazon", "shopify"),
        product=("SKU-001", "SKU-002"),
        period=StoreExecutionPeriodRollingDays(mode="rolling_days", days=366),
        campaign=("CMP-Q4",),
    )
    assert list(validator.iter_errors(rolling.to_contract_dict())) == []

    unbounded = StoreExecutionScope(
        schema_version="1.0",
        brand=("brand_a",),
        market="*",
        channel="*",
        product="*",
        period=StoreExecutionPeriodUnbounded(mode="unbounded"),
        campaign="*",
    )
    assert list(validator.iter_errors(unbounded.to_contract_dict())) == []


@pytest.mark.parametrize(
    "bad_payload",
    [
        # Forbidden raw market aliases
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["UK"],
            "channel": ["amazon"],
            "product": "*",
            "period": {"mode": "unbounded"},
            "campaign": "none",
        },
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["EU"],
            "channel": ["amazon"],
            "product": "*",
            "period": {"mode": "unbounded"},
            "campaign": "none",
        },
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["GLOBAL"],
            "channel": ["amazon"],
            "product": "*",
            "period": {"mode": "unbounded"},
            "campaign": "none",
        },
        # Invalid channels
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["US"],
            "channel": ["other"],
            "product": "*",
            "period": {"mode": "unbounded"},
            "campaign": "none",
        },
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["US"],
            "channel": ["tiktok"],
            "product": "*",
            "period": {"mode": "unbounded"},
            "campaign": "none",
        },
        # Date span > 732 days
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["US"],
            "channel": ["amazon"],
            "product": "*",
            "period": {"mode": "date_range", "start_date": "2024-01-01", "end_date": "2026-01-03"},
            "campaign": "none",
        },
        # Rolling days > 366
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["US"],
            "channel": ["amazon"],
            "product": "*",
            "period": {"mode": "rolling_days", "days": 367},
            "campaign": "none",
        },
        # Forbidden ghost field account_label
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["US"],
            "channel": ["amazon"],
            "product": "*",
            "period": {"mode": "unbounded"},
            "campaign": "none",
            "account_label": "acct-1",
        },
        # ASIN forbidden inside product
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["US"],
            "channel": ["amazon"],
            "product": ["B012345678"],
            "period": {"mode": "unbounded"},
            "campaign": "none",
        },
        # Secret token forbidden inside product
        {
            "schema_version": "1.0",
            "brand": ["brand_a"],
            "market": ["US"],
            "channel": ["amazon"],
            "product": ["sk-secretkey123456"],
            "period": {"mode": "unbounded"},
            "campaign": "none",
        },
    ],
)
def test_invalid_store_execution_scopes_rejected_by_domain_and_schema(
    bad_payload: dict[str, object],
) -> None:
    validator = _scope_validator()
    with pytest.raises((InvalidOperatingScopeError, ValueError)):
        parse_store_execution_scope(bad_payload)
    # Schema should also reject structural/regex violations (732d span is validator-enforced).
    if not (
        isinstance(bad_payload.get("period"), dict)
        and bad_payload["period"].get("mode") == "date_range"  # type: ignore[union-attr]
    ):
        assert list(validator.iter_errors(bad_payload)), (
            f"Expected schema rejection for {bad_payload}"
        )
