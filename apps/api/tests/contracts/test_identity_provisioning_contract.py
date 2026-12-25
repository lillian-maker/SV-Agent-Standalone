from __future__ import annotations

import sys
from pathlib import Path

import pytest
from jsonschema import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from apps.api.tests.contracts.loader import (
    apply_fixture_mutations,
    build_validator,
    load_contract_json,
    load_schema,
)

from app.adapters.identity.rate_limiter import (
    DEVICE_DAILY_MAX,
    IP_DAILY_MAX,
    IP_HOURLY_MAX,
)
from app.domain.identity.models import normalize_e164_phone


def test_identity_provisioning_contract_policy_and_all_fixtures() -> None:
    schema = load_schema("docs/contracts/schemas/sage-identity-provisioning-v1.schema.json")
    fixtures = load_contract_json(
        "docs/contracts/fixtures/identity-provisioning/contract.fixtures.json"
    )
    validator = build_validator(schema)

    policy = schema["rate_limit_policy"]
    assert policy["ip_hourly_max"] == IP_HOURLY_MAX == 3
    assert policy["ip_daily_max"] == IP_DAILY_MAX == 10
    assert policy["device_daily_max"] == DEVICE_DAILY_MAX == 2
    assert policy["throttled_http_status"] == 429
    assert policy["throttled_error_code"] == "PROVISIONING_RATE_LIMITED"
    assert policy["retry_after_header_required"] is True

    erasure = schema["account_erasure_policy"]
    assert erasure["tombstone_reason"] == "account_deleted"
    assert erasure["tombstone_ignores_iat"] is True
    assert erasure["auth_error_http"] == 401
    assert erasure["auth_error_code"] == "desktop-token-revoked"
    assert erasure["auth_error_reason"] == "account_deleted"
    assert erasure["revoke_before_external_identity_delete"] is True
    assert erasure["duplicate_silent_provisioning_forbidden"] is True

    valid_by_id: dict[str, dict[str, object]] = {}
    for case in fixtures["valid_cases"]:
        record = case["record"]
        validator.validate(record)
        valid_by_id[case["id"]] = record

    for invalid in fixtures["invalid_cases"]:
        mutated = apply_fixture_mutations(valid_by_id[invalid["base"]], invalid["mutations"])
        with pytest.raises(ValidationError):
            validator.validate(mutated)

    # E.164 normalization contract: accepts +86... and bare digits, rejects malformed.
    assert normalize_e164_phone("+8613800138000") == "+8613800138000"
    assert normalize_e164_phone("8613800138000") == "+8613800138000"
    assert normalize_e164_phone("not-a-phone") is None
    assert normalize_e164_phone("+123") is None
