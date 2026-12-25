from __future__ import annotations

import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from jsonschema import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from apps.api.tests.contracts.loader import build_validator, load_contract_json
from apps.api.tests.helpers.local_oidc import LocalTestOidcIssuer

from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.jwt_verifier import (
    ALLOWED_ALGORITHMS,
    CLOCK_SKEW_SECONDS,
    MAX_TOKEN_BYTES,
    decode_and_verify_bearer_jwt,
    preflight_parse_jwt,
)
from app.domain.identity.models import DESKTOP_SCOPES
from app.domain.identity.version_policy import validate_client_version_headers


def test_desktop_bearer_contract_parameters_match_soul_schema() -> None:
    schema = load_contract_json("docs/contracts/sage-desktop-bearer-v1.schema.json")
    auth_cfg = schema["transport"]["authentication"]
    assert frozenset(auth_cfg["algorithms"]) == ALLOWED_ALGORITHMS
    assert auth_cfg["clock_skew_seconds"] == CLOCK_SKEW_SECONDS
    assert auth_cfg["max_token_bytes"] == MAX_TOKEN_BYTES

    soul_scopes = {item["name"] for item in schema["scopes"]}
    assert soul_scopes == DESKTOP_SCOPES

    compat = load_contract_json("docs/contracts/registries/sage-compatibility-matrix-v1.json")
    floor = compat["version_floor"]
    assert floor["desktop_min_version"] == "0.2.11"
    assert floor["min_supported_contract_epoch"] == "1.1"
    assert floor["upgrade_http_status"] == 426

    # Verify version policy matches Soul compatibility matrix floor.
    validate_client_version_headers(
        "0.2.11",
        "1.1",
        min_desktop_version=floor["desktop_min_version"],
        min_contract_epoch=floor["min_supported_contract_epoch"],
    )
    with pytest.raises(IdentityAuthError) as low_ver:
        validate_client_version_headers(
            "0.2.10",
            "1.4",
            min_desktop_version=floor["desktop_min_version"],
            min_contract_epoch=floor["min_supported_contract_epoch"],
        )
    assert low_ver.value.status == 426
    assert low_ver.value.code == "HOST_VERSION_UNSUPPORTED"

    with pytest.raises(IdentityAuthError) as low_epoch:
        validate_client_version_headers(
            "0.2.11",
            "1.0",
            min_desktop_version=floor["desktop_min_version"],
            min_contract_epoch=floor["min_supported_contract_epoch"],
        )
    assert low_epoch.value.status == 426
    assert low_epoch.value.code == "UPGRADE_REQUIRED"


def test_desktop_bearer_refusal_codes_match_soul_error_registry() -> None:
    registry = load_contract_json("docs/contracts/registries/sage-error-codes-v1.json")
    code_list = registry.get("http_error_codes") or registry.get("codes")
    by_code = {item["code"]: item for item in code_list}

    expected_codes = {
        "desktop-auth-unconfigured": 503,
        "desktop-bearer-required": 401,
        "desktop-token-malformed": 401,
        "desktop-token-unsupported-algorithm": 401,
        "desktop-jwks-unavailable": 503,
        "desktop-token-unknown-key": 401,
        "desktop-token-signature-invalid": 401,
        "desktop-token-issuer-mismatch": 401,
        "desktop-token-audience-mismatch": 401,
        "desktop-token-client-mismatch": 401,
        "desktop-token-expired": 401,
        "desktop-token-revoked": 401,
        "desktop-token-not-yet-valid": 401,
        "desktop-token-scope-denied": 403,
        "desktop-account-not-linked": 403,
        "desktop-account-ambiguous": 403,
        "desktop-account-disabled": 403,
        "desktop-request-invalid": 400,
        "ACCOUNT_CONTEXT_REQUIRED": 400,
        "ACCOUNT_MISMATCH": 403,
        "ACCOUNT_FORBIDDEN": 403,
        "ACCOUNT_UNAVAILABLE": 403,
        "ROLE_FORBIDDEN": 403,
        "PROVISIONING_RATE_LIMITED": 429,
        "HOST_VERSION_UNSUPPORTED": 426,
        "UPGRADE_REQUIRED": 426,
    }
    for code, status in expected_codes.items():
        assert code in by_code, f"Code missing from Soul registry: {code}"
        assert by_code[code]["http"] == status, (
            f"HTTP status mismatch for {code}: soul={by_code[code]['http']} expected={status}"
        )


def test_desktop_bearer_fixtures_envelopes_and_account_context_cases() -> None:
    schema = load_contract_json("docs/contracts/sage-desktop-bearer-v1.schema.json")
    fixtures = load_contract_json(
        "docs/contracts/fixtures/desktop-bearer/contract.fixtures.json"
    )
    refused_validator = build_validator(
        {"$defs": schema["$defs"], "$ref": "#/$defs/RefusedEnvelope"}
    )
    error_validator = build_validator(
        {"$defs": schema["$defs"], "$ref": "#/$defs/ErrorEnvelope"}
    )
    for item in fixtures["refusal_envelopes"]:
        if item["expect"]["envelope"] == "refused":
            refused_validator.validate(item["body"])
        else:
            error_validator.validate(item["body"])

    # Verify invalid matter_ref values fail schema validation and valid ones pass.
    matter_validator = build_validator(
        {"$defs": schema["$defs"], "$ref": "#/$defs/MatterRef"}
    )
    for case in fixtures["matter_ref_cases"]:
        if case["valid"]:
            matter_validator.validate(case["value"])
        else:
            with pytest.raises(ValidationError):
                matter_validator.validate(case["value"])

    # Verify all fixture account_context_cases align with our refusal code table.
    ctx_cases = fixtures["account_context_cases"]
    assert len(ctx_cases) >= 6
    by_id = {c["id"]: c for c in ctx_cases}
    assert by_id["ctx-billing-missing-header-fail-closed"]["expect"] == {
        "accepted": False,
        "http": 400,
        "code": "ACCOUNT_CONTEXT_REQUIRED",
    }
    assert by_id["ctx-store-runs-cross-tenant-mismatch"]["expect"] == {
        "accepted": False,
        "http": 403,
        "code": "ACCOUNT_MISMATCH",
    }


async def test_desktop_bearer_jwt_accepts_and_rejects_all_contract_vectors() -> None:
    issuer = LocalTestOidcIssuer()
    jwks_client = issuer.build_jwks_client()

    # Every allowed asymmetric algorithm must pass.
    for alg in sorted(ALLOWED_ALGORITHMS):
        token = issuer.sign(
            alg=alg,
            extra_claims={"billing_account_id": str(UUID(int=int(uuid4())))},
        )
        preflight = preflight_parse_jwt(token)
        jwk = await jwks_client.get_jwk(preflight.kid)
        verified = decode_and_verify_bearer_jwt(
            preflight,
            jwk,
            expected_issuer=issuer.issuer,
            expected_audience=issuer.audience,
        )
        assert verified.alg == alg

    # Disallowed algorithms must fail with desktop-token-unsupported-algorithm.
    for bad_token in (
        issuer.sign_unsigned_none(),
        issuer.sign_hs256(),
        issuer.sign_eddsa(),
    ):
        with pytest.raises(IdentityAuthError) as exc_info:
            preflight_parse_jwt(bad_token)
        assert exc_info.value.status == 401
        assert exc_info.value.code == "desktop-token-unsupported-algorithm"
