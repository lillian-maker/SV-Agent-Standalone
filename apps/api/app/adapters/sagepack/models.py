from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

KeyRingStatus = Literal["active", "rotated", "revoked"]
ArtifactKind = Literal[
    "knowledge_base",
    "extension_package",
    "skill",
    "workbench",
    "workflow",
    "tool_service",
]
FailureReason = Literal[
    "unknown_kid",
    "revoked_kid",
    "rotated_kid_rejected",
    "response_supplied_pinnedPublicKeyPem_rejected",
    "self_signed_bundle_rejected",
    "signature_mismatch",
    "canonical_digest_mismatch",
    "file_sha256_mismatch",
]


class SagepackError(Exception):
    """Base error for .sagepack packaging or configuration failures."""


class SagepackConfigurationError(SagepackError):
    code = "ACCESS_GUARD_MISCONFIGURED"


class SagepackVerificationError(SagepackError):
    def __init__(self, reason: FailureReason, detail: str) -> None:
        super().__init__(detail)
        self.reason: FailureReason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True)
class OfficialKeyRingEntry:
    key_id: str
    signature_alg: Literal["ed25519"]
    public_key_pem: str
    status: KeyRingStatus
    introduced_epoch: str
    not_before: str | None = None
    not_after: str | None = None

    def to_contract_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "key_id": self.key_id,
            "signature_alg": self.signature_alg,
            "public_key_pem": self.public_key_pem,
            "status": self.status,
            "introduced_epoch": self.introduced_epoch,
        }
        if self.not_before is not None:
            payload["not_before"] = self.not_before
        if self.not_after is not None:
            payload["not_after"] = self.not_after
        return payload


@dataclass(frozen=True, slots=True)
class OfficialPublicKeyRing:
    ring_version: str
    keys: tuple[OfficialKeyRingEntry, ...]

    def lookup(self, key_id: str) -> OfficialKeyRingEntry | None:
        for entry in self.keys:
            if entry.key_id == key_id:
                return entry
        return None

    def to_contract_dict(self) -> dict[str, object]:
        return {
            "ring_version": self.ring_version,
            "keys": [entry.to_contract_dict() for entry in self.keys],
        }


@dataclass(frozen=True, slots=True)
class BundleVerificationResult:
    bundle_id: str
    verified: Literal[True]
    key_id: str
    key_ring_source: Literal["host_compiled_official_public_key_ring"]

    def to_contract_dict(self) -> dict[str, object]:
        return {
            "bundle_id": self.bundle_id,
            "verified": True,
            "key_id": self.key_id,
            "key_ring_source": self.key_ring_source,
        }
