from __future__ import annotations

from app.domain.identity.errors import IdentityAuthError
from app.domain.identity.hashing import (
    hash_device,
    hash_email,
    hash_ip,
    hash_phone_e164,
    hash_subject_lookup,
    hash_user_agent,
    keyed_identity_hash,
    resolve_identity_hash_key,
    sha256_subject_audit_hash,
)
from app.domain.identity.jwt_verifier import (
    ALLOWED_ALGORITHMS,
    CLOCK_SKEW_SECONDS,
    MAX_TOKEN_BYTES,
    build_public_key_from_jwk,
    decode_and_verify_bearer_jwt,
    preflight_parse_jwt,
)
from app.domain.identity.models import (
    AccountContextPolicy,
    AuditRequestContext,
    DesktopScope,
    ProvisioningResult,
    VerifiedBearerClaims,
    normalize_e164_phone,
    parse_scope_claim,
)
from app.domain.identity.version_policy import validate_client_version_headers

__all__ = [
    "ALLOWED_ALGORITHMS",
    "CLOCK_SKEW_SECONDS",
    "MAX_TOKEN_BYTES",
    "AccountContextPolicy",
    "AuditRequestContext",
    "DesktopScope",
    "IdentityAuthError",
    "ProvisioningResult",
    "VerifiedBearerClaims",
    "build_public_key_from_jwk",
    "decode_and_verify_bearer_jwt",
    "hash_device",
    "hash_email",
    "hash_ip",
    "hash_phone_e164",
    "hash_subject_lookup",
    "hash_user_agent",
    "keyed_identity_hash",
    "normalize_e164_phone",
    "parse_scope_claim",
    "preflight_parse_jwt",
    "resolve_identity_hash_key",
    "sha256_subject_audit_hash",
    "validate_client_version_headers",
]
