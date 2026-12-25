"""Strict Desktop Bearer v1.2 JWS pre-validation and PyJWT verification.

Per M2-3 design gate approval:
- Uses PyJWT (`PyJWT[crypto]`) for cryptographic JWS verification with explicit
  asymmetric algorithm allowlist (RS256/384/512, ES256/384/512).
- Retains strict pre-checks before `jwt.decode`: max 16384 bytes, no whitespace,
  strict 3-segment base64url, JSON header/payload dicts, reject `jku`/`x5u`/`jwk`/`x5c`,
  non-empty `kid`, raw `r||s` EC signature length check (rejecting DER format).
- Does NOT use `PyJWKClient`; JWK construction goes through `RSAAlgorithm.from_jwk`
  and `ECAlgorithm.from_jwk` after validating `kty`/`crv`/`use`/`alg` match.
"""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import jwt
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.models import (
    VerifiedBearerClaims,
    normalize_e164_phone,
    parse_scope_claim,
)

ALLOWED_ALGORITHMS: frozenset[str] = frozenset(
    {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512"}
)
_EC_CURVE_BY_ALG: dict[str, str] = {
    "ES256": "P-256",
    "ES384": "P-384",
    "ES512": "P-521",
}
_EC_RAW_SIG_LEN_BY_ALG: dict[str, int] = {
    "ES256": 64,
    "ES384": 96,
    "ES512": 132,
}
_FORBIDDEN_HEADER_PARAMS: frozenset[str] = frozenset({"jku", "x5u", "jwk", "x5c"})

MAX_TOKEN_BYTES = 16384
CLOCK_SKEW_SECONDS = 60


def _b64url_decode_strict(segment: str) -> bytes:
    if not segment or "=" in segment:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token contains an invalid base64url segment.",
        )
    allowed_chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    if any(ch not in allowed_chars for ch in segment):
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token contains invalid characters.",
        )
    padded = segment + ("=" * ((4 - (len(segment) % 4)) % 4))
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, ValueError) as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token base64url segment could not be decoded.",
        ) from exc


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _parse_optional_uuid_claim(value: Any) -> UUID | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="A UUID claim in the bearer token is invalid.",
        )
    try:
        return UUID(value.strip())
    except ValueError as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="A UUID claim in the bearer token is invalid.",
        ) from exc


@dataclass(frozen=True, slots=True)
class PreflightJwt:
    raw_token: str
    alg: str
    kid: str
    header: dict[str, Any]
    unverified_payload: dict[str, Any]


def preflight_parse_jwt(token: str) -> PreflightJwt:
    """Strictly validate JWT envelope and header before JWKS lookup or PyJWT decode."""
    if not token or any(ch.isspace() for ch in token):
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token is empty or contains whitespace.",
        )
    if len(token.encode("utf-8")) > MAX_TOKEN_BYTES:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token exceeds the maximum allowed size.",
        )
    parts = token.split(".")
    if len(parts) != 3:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token must have exactly three JWT segments.",
        )

    header_bytes = _b64url_decode_strict(parts[0])
    payload_bytes = _b64url_decode_strict(parts[1])
    sig_bytes = _b64url_decode_strict(parts[2])

    try:
        header = json.loads(header_bytes.decode("utf-8"))
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token header or payload is not valid JSON.",
        ) from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token header and payload must be JSON objects.",
        )

    forbidden_present = _FORBIDDEN_HEADER_PARAMS & set(header.keys())
    if forbidden_present:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="Embedded key or remote key URL headers are forbidden.",
        )

    alg = header.get("alg")
    kid = header.get("kid")
    if (
        not isinstance(alg, str)
        or alg not in ALLOWED_ALGORITHMS
        or not isinstance(kid, str)
        or not kid.strip()
    ):
        raise IdentityAuthError(
            status=401,
            code="desktop-token-unsupported-algorithm",
            title="Unsupported token algorithm",
            detail="The bearer token algorithm is not allowed or kid is missing.",
        )

    expected_ec_sig_len = _EC_RAW_SIG_LEN_BY_ALG.get(alg)
    if expected_ec_sig_len is not None and len(sig_bytes) != expected_ec_sig_len:
        # Reject ASN.1 DER ECDSA signatures (variable length, starts with 0x30)
        # and require RFC 7515 fixed-width raw r||s concatenation.
        raise IdentityAuthError(
            status=401,
            code="desktop-token-signature-invalid",
            title="Invalid token signature",
            detail="ECDSA signature must use RFC 7515 raw r||s encoding.",
        )

    sub = payload.get("sub")
    if not isinstance(sub, str) or not (1 <= len(sub.strip()) <= 128):
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token sub claim is missing or invalid.",
        )

    exp = payload.get("exp")
    if not _is_real_number(exp):
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token exp claim is missing or invalid.",
        )

    for optional_ts in ("nbf", "iat"):
        if optional_ts in payload and not _is_real_number(payload[optional_ts]):
            raise IdentityAuthError(
                status=401,
                code="desktop-token-malformed",
                title="Token malformed",
                detail=f"The bearer token {optional_ts} claim must be numeric.",
            )

    return PreflightJwt(
        raw_token=token,
        alg=alg,
        kid=kid.strip(),
        header=header,
        unverified_payload=payload,
    )


def build_public_key_from_jwk(jwk: dict[str, Any], alg: str) -> Any:
    """Validate JWK compatibility with header `alg` and build a PyJWT key object."""
    jwk_use = jwk.get("use")
    if jwk_use is not None and jwk_use != "sig":
        raise IdentityAuthError(
            status=401,
            code="desktop-token-unknown-key",
            title="Unknown signing key",
            detail="The matching JWK is not authorized for signing.",
        )
    jwk_alg = jwk.get("alg")
    if jwk_alg is not None and jwk_alg != alg:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-unknown-key",
            title="Unknown signing key",
            detail="The matching JWK algorithm does not match the token header.",
        )

    kty = jwk.get("kty")
    try:
        jwk_json = json.dumps(jwk)
        if alg.startswith("RS"):
            if kty != "RSA":
                raise IdentityAuthError(
                    status=401,
                    code="desktop-token-unknown-key",
                    title="Unknown signing key",
                    detail="RSA algorithm requires an RSA JWK.",
                )
            return RSAAlgorithm.from_jwk(jwk_json)
        if alg.startswith("ES"):
            expected_crv = _EC_CURVE_BY_ALG[alg]
            if kty != "EC" or jwk.get("crv") != expected_crv:
                raise IdentityAuthError(
                    status=401,
                    code="desktop-token-unknown-key",
                    title="Unknown signing key",
                    detail="EC algorithm does not match JWK key type or curve.",
                )
            return ECAlgorithm.from_jwk(jwk_json)
    except IdentityAuthError:
        raise
    except Exception as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-unknown-key",
            title="Unknown signing key",
            detail="The matching JWK could not be parsed as a signing key.",
        ) from exc

    raise IdentityAuthError(
        status=401,
        code="desktop-token-unsupported-algorithm",
        title="Unsupported token algorithm",
        detail="The bearer token algorithm is not supported.",
    )


def decode_and_verify_bearer_jwt(
    preflight: PreflightJwt,
    jwk: dict[str, Any],
    *,
    expected_issuer: str,
    expected_audience: str,
    expected_client_id: str | None = None,
    clock_skew_seconds: int = CLOCK_SKEW_SECONDS,
) -> VerifiedBearerClaims:
    """Verify JWT signature and fixed claims using PyJWT with strict allowlists."""
    public_key = build_public_key_from_jwk(jwk, preflight.alg)

    try:
        claims = jwt.decode(
            preflight.raw_token,
            key=public_key,
            algorithms=[preflight.alg],
            issuer=expected_issuer,
            audience=expected_audience,
            leeway=clock_skew_seconds,
            options={
                "require": ["exp", "iss", "aud", "sub"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iss": True,
                "verify_aud": True,
            },
        )
    except jwt.InvalidSignatureError as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-signature-invalid",
            title="Invalid token signature",
            detail="The bearer token signature failed verification.",
        ) from exc
    except jwt.ExpiredSignatureError as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-expired",
            title="Token expired",
            detail="The bearer token has expired.",
        ) from exc
    except jwt.ImmatureSignatureError as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-not-yet-valid",
            title="Token not yet valid",
            detail="The bearer token is not yet valid.",
        ) from exc
    except jwt.InvalidIssuerError as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-issuer-mismatch",
            title="Token issuer mismatch",
            detail="The bearer token issuer does not match the configured issuer.",
        ) from exc
    except jwt.InvalidAudienceError as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-audience-mismatch",
            title="Token audience mismatch",
            detail="The bearer token audience does not include the configured audience.",
        ) from exc
    except jwt.InvalidAlgorithmError as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-unsupported-algorithm",
            title="Unsupported token algorithm",
            detail="The bearer token algorithm is not allowed.",
        ) from exc
    except jwt.PyJWTError as exc:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-malformed",
            title="Token malformed",
            detail="The bearer token failed validation.",
        ) from exc

    # Re-verify exact issuer string equality (no prefix matching, strict str).
    iss_claim = claims.get("iss")
    if not isinstance(iss_claim, str) or iss_claim != expected_issuer:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-issuer-mismatch",
            title="Token issuer mismatch",
            detail="The bearer token issuer does not match the configured issuer.",
        )

    raw_client_id = claims.get("client_id")
    token_client_id = raw_client_id if isinstance(raw_client_id, str) else None
    if expected_client_id and token_client_id != expected_client_id:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-client-mismatch",
            title="Token client mismatch",
            detail="The bearer token client_id does not match the configured client.",
        )

    aud_raw = claims.get("aud")
    if isinstance(aud_raw, str):
        audiences = (aud_raw,)
    elif isinstance(aud_raw, list) and all(isinstance(a, str) for a in aud_raw):
        audiences = tuple(aud_raw)
    else:
        raise IdentityAuthError(
            status=401,
            code="desktop-token-audience-mismatch",
            title="Token audience mismatch",
            detail="The bearer token audience claim is invalid.",
        )

    jti_raw = claims.get("jti")
    jti = jti_raw.strip() if isinstance(jti_raw, str) and jti_raw.strip() else None

    email_raw = claims.get("email")
    email = email_raw.strip().lower() if isinstance(email_raw, str) and email_raw.strip() else None
    email_verified = claims.get("email_verified") is True

    phone_verified = claims.get("phone_number_verified") is True
    phone_raw = claims.get("phone_number")
    phone_e164 = (
        normalize_e164_phone(phone_raw)
        if phone_verified and isinstance(phone_raw, str)
        else None
    )

    return VerifiedBearerClaims(
        issuer=iss_claim,
        subject=str(claims["sub"]).strip(),
        audience=audiences,
        exp=float(claims["exp"]),
        nbf=float(claims["nbf"]) if "nbf" in claims else None,
        iat=float(claims["iat"]) if "iat" in claims else None,
        jti=jti,
        client_id=token_client_id,
        scopes=parse_scope_claim(claims.get("scope")),
        email=email,
        email_verified=email_verified,
        phone_number_e164=phone_e164,
        phone_number_verified=phone_verified,
        billing_account_id=_parse_optional_uuid_claim(claims.get("billing_account_id")),
        tenant_id=_parse_optional_uuid_claim(claims.get("tenant_id")),
        alg=preflight.alg,
        kid=preflight.kid,
    )
