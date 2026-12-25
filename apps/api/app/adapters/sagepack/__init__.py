"""Deterministic `.sagepack` v1 packager and Ed25519 verifier (sage-artifact-bundle-v1)."""

from .models import (
    BundleVerificationResult,
    OfficialKeyRingEntry,
    OfficialPublicKeyRing,
    SagepackError,
    SagepackVerificationError,
)
from .packager import (
    MANIFEST_FILENAME,
    build_sagepack,
    load_key_ring_from_settings,
    load_signing_credentials_from_settings,
    strict_canonical_json,
    verify_sagepack,
)

__all__ = [
    "MANIFEST_FILENAME",
    "BundleVerificationResult",
    "OfficialKeyRingEntry",
    "OfficialPublicKeyRing",
    "SagepackError",
    "SagepackVerificationError",
    "build_sagepack",
    "load_key_ring_from_settings",
    "load_signing_credentials_from_settings",
    "strict_canonical_json",
    "verify_sagepack",
]
