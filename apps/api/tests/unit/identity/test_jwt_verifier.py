from __future__ import annotations

import time
from uuid import uuid4

import httpx
import pytest

from app.adapters.connectors.ssrf import SsrfGuard
from app.adapters.identity.jwks_client import JwksClient
from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.jwt_verifier import (
    ALLOWED_ALGORITHMS,
    CLOCK_SKEW_SECONDS,
    MAX_TOKEN_BYTES,
    build_public_key_from_jwk,
    decode_and_verify_bearer_jwt,
    preflight_parse_jwt,
)
from tests.helpers.local_oidc import LocalTestOidcIssuer


@pytest.mark.parametrize("alg", sorted(ALLOWED_ALGORITHMS))
async def test_accepts_all_allowed_asymmetric_algorithms(alg: str) -> None:
    issuer = LocalTestOidcIssuer()
    jwks = issuer.build_jwks_client()
    token = issuer.sign(alg=alg, sub=f"sub-{alg}")
    preflight = preflight_parse_jwt(token)
    jwk = await jwks.get_jwk(preflight.kid)
    claims = decode_and_verify_bearer_jwt(
        preflight,
        jwk,
        expected_issuer=issuer.issuer,
        expected_audience=issuer.audience,
    )
    assert claims.alg == alg
    assert claims.subject == f"sub-{alg}"


def test_rejects_disallowed_algorithms_and_missing_kid() -> None:
    issuer = LocalTestOidcIssuer()
    for bad in (
        issuer.sign_unsigned_none(),
        issuer.sign_hs256(),
        issuer.sign_eddsa(),
    ):
        with pytest.raises(IdentityAuthError) as exc_info:
            preflight_parse_jwt(bad)
        assert exc_info.value.status == 401
        assert exc_info.value.code == "desktop-token-unsupported-algorithm"

    # Missing kid
    token_no_kid = issuer.sign(alg="RS256")
    import base64
    import json

    h_b64, p_b64, s_b64 = token_no_kid.split(".")
    header = json.loads(base64.urlsafe_b64decode(h_b64 + "=="))
    header.pop("kid", None)
    new_h = base64.urlsafe_b64encode(json.dumps(header).encode()).rstrip(b"=").decode()
    with pytest.raises(IdentityAuthError) as exc_info:
        preflight_parse_jwt(f"{new_h}.{p_b64}.{s_b64}")
    assert exc_info.value.status == 401
    assert exc_info.value.code == "desktop-token-unsupported-algorithm"


def test_rejects_der_encoded_ecdsa_signature() -> None:
    issuer = LocalTestOidcIssuer()
    der_token = issuer.sign_der_es256()
    with pytest.raises(IdentityAuthError) as exc_info:
        preflight_parse_jwt(der_token)
    assert exc_info.value.status == 401
    assert exc_info.value.code == "desktop-token-signature-invalid"


def test_rejects_alg_jwk_type_and_curve_mismatch() -> None:
    issuer = LocalTestOidcIssuer()
    rsa_jwk = issuer._rsa_jwk(issuer.rsa_key, issuer.rsa_kid)
    ec256_jwk = issuer._ec_jwk(issuer.ec256_key, issuer.ec256_kid, "P-256")
    ec384_jwk = issuer._ec_jwk(issuer.ec384_key, issuer.ec384_kid, "P-384")

    # RSA pubkey used for ES256 token
    with pytest.raises(IdentityAuthError) as exc_info:
        build_public_key_from_jwk(rsa_jwk, "ES256")
    assert exc_info.value.status == 401
    assert exc_info.value.code == "desktop-token-unknown-key"

    # EC pubkey used for RS256 token
    with pytest.raises(IdentityAuthError) as exc_info:
        build_public_key_from_jwk(ec256_jwk, "RS256")
    assert exc_info.value.status == 401
    assert exc_info.value.code == "desktop-token-unknown-key"

    # EC P-384 curve mismatched with ES256
    with pytest.raises(IdentityAuthError) as exc_info:
        build_public_key_from_jwk(ec384_jwk, "ES256")
    assert exc_info.value.status == 401
    assert exc_info.value.code == "desktop-token-unknown-key"

    # JWK pinned alg mismatch
    rsa_jwk_rs512 = issuer._rsa_jwk(issuer.rsa_key, issuer.rsa_kid, alg="RS512")
    with pytest.raises(IdentityAuthError) as exc_info:
        build_public_key_from_jwk(rsa_jwk_rs512, "RS256")
    assert exc_info.value.status == 401
    assert exc_info.value.code == "desktop-token-unknown-key"

    # JWK use=enc rejected
    rsa_jwk_enc = issuer._rsa_jwk(issuer.rsa_key, issuer.rsa_kid, use="enc")
    with pytest.raises(IdentityAuthError) as exc_info:
        build_public_key_from_jwk(rsa_jwk_enc, "RS256")
    assert exc_info.value.status == 401
    assert exc_info.value.code == "desktop-token-unknown-key"


def test_rejects_oversized_and_header_injected_tokens() -> None:
    issuer = LocalTestOidcIssuer()
    for param in ("jku", "x5u", "jwk", "x5c"):
        injected = issuer.sign(extra_headers={param: "https://attacker.example/jwks.json"})
        with pytest.raises(IdentityAuthError) as exc_info:
            preflight_parse_jwt(injected)
        assert exc_info.value.status == 401
        assert exc_info.value.code == "desktop-token-malformed"

    oversized = issuer.sign(extra_claims={"pad": "a" * MAX_TOKEN_BYTES})
    with pytest.raises(IdentityAuthError) as exc_info:
        preflight_parse_jwt(oversized)
    assert exc_info.value.status == 401
    assert exc_info.value.code == "desktop-token-malformed"

    with pytest.raises(IdentityAuthError) as exc_info:
        preflight_parse_jwt("a.b")
    assert exc_info.value.code == "desktop-token-malformed"


async def test_claim_and_clock_skew_errors_map_to_contract_codes() -> None:
    issuer = LocalTestOidcIssuer()
    jwks = issuer.build_jwks_client()
    now = int(time.time())

    cases = [
        (issuer.sign(key=issuer.wrong_rsa_key, kid=issuer.rsa_kid), "desktop-token-signature-invalid"),
        (issuer.sign(iss="https://wrong-issuer.example/oidc"), "desktop-token-issuer-mismatch"),
        (issuer.sign(aud="wrong-audience"), "desktop-token-audience-mismatch"),
        (issuer.sign(exp=now - CLOCK_SKEW_SECONDS - 10), "desktop-token-expired"),
        (issuer.sign(nbf=now + CLOCK_SKEW_SECONDS + 10), "desktop-token-not-yet-valid"),
        (issuer.sign(client_id="wrong-client"), "desktop-token-client-mismatch"),
    ]
    for token, expected_code in cases:
        preflight = preflight_parse_jwt(token)
        jwk = await jwks.get_jwk(preflight.kid)
        with pytest.raises(IdentityAuthError) as exc_info:
            decode_and_verify_bearer_jwt(
                preflight,
                jwk,
                expected_issuer=issuer.issuer,
                expected_audience=issuer.audience,
                expected_client_id="expected-client",
            )
        assert exc_info.value.status == 401, expected_code
        assert exc_info.value.code == expected_code

    # Inside ±60s clock skew leeway succeeds.
    leeway_token = issuer.sign(
        exp=now - 30,
        nbf=now + 30,
        client_id="expected-client",
    )
    preflight = preflight_parse_jwt(leeway_token)
    jwk = await jwks.get_jwk(preflight.kid)
    verified = decode_and_verify_bearer_jwt(
        preflight,
        jwk,
        expected_issuer=issuer.issuer,
        expected_audience=issuer.audience,
        expected_client_id="expected-client",
    )
    assert verified.client_id == "expected-client"


async def test_jwks_rotation_cache_cooldown_and_unavailable_fail_closed() -> None:
    issuer = LocalTestOidcIssuer()
    jwks = issuer.build_jwks_client(cache_ttl_seconds=300, cooldown_seconds=0.0)

    # First fetch caches key.
    await jwks.get_jwk(issuer.rsa_kid)
    await jwks.get_jwk(issuer.rsa_kid)
    assert issuer.jwks_fetch_count == 1

    # Rotate key and fetch unknown kid -> triggers forced refresh and succeeds.
    new_kid = issuer.rotate_rsa_key()
    rotated = await jwks.get_jwk(new_kid)
    assert rotated["kid"] == new_kid
    assert issuer.jwks_fetch_count == 2

    # Completely unknown kid fails with 401 desktop-token-unknown-key.
    with pytest.raises(IdentityAuthError) as exc_info:
        await jwks.get_jwk(f"missing-{uuid4()}")
    assert exc_info.value.status == 401
    assert exc_info.value.code == "desktop-token-unknown-key"

    # Cooldown throttles rapid unknown-kid storms.
    jwks_throttled = issuer.build_jwks_client(cache_ttl_seconds=300, cooldown_seconds=60.0)
    await jwks_throttled.get_jwk(issuer.rsa_kid)
    before = issuer.jwks_fetch_count
    with pytest.raises(IdentityAuthError):
        await jwks_throttled.get_jwk("storm-1")
    with pytest.raises(IdentityAuthError):
        await jwks_throttled.get_jwk("storm-2")
    assert issuer.jwks_fetch_count - before == 1

    # JWKS 503 fails closed without stale fallback.
    down_jwks = issuer.build_jwks_client(fail_status=503)
    with pytest.raises(IdentityAuthError) as down_exc:
        await down_jwks.get_jwk(issuer.rsa_kid)
    assert down_exc.value.status == 503
    assert down_exc.value.code == "desktop-jwks-unavailable"


async def test_jwks_ssrf_blocks_private_and_metadata_urls() -> None:
    class PrivateResolver:
        async def resolve(self, host: str) -> tuple[str, ...]:
            return ("169.254.169.254",)

    client = JwksClient(
        jwks_uri="https://internal.example/.well-known/jwks.json",
        allow_private_urls=False,
        ssrf_guard=SsrfGuard(PrivateResolver()),
    )
    with pytest.raises(IdentityAuthError) as exc_info:
        await client.get_jwk("any-kid")
    assert exc_info.value.status == 503
    assert exc_info.value.code == "desktop-jwks-unavailable"
    assert isinstance(httpx.AsyncClient, type)
