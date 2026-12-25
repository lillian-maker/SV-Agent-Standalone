from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    load_pem_private_key,
    load_pem_public_key,
)

from app.settings import Settings

from .models import (
    ArtifactKind,
    BundleVerificationResult,
    OfficialKeyRingEntry,
    OfficialPublicKeyRing,
    SagepackConfigurationError,
    SagepackError,
    SagepackVerificationError,
)

MANIFEST_FILENAME = "manifest.json"
_FIXED_ZIP_DATE = (2026, 1, 1, 0, 0, 0)
_KEY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$")
_BUNDLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,127}$")
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_SIG_HEX_RE = re.compile(r"^[0-9a-f]{128}$")
_REL_PATH_RE = re.compile(r"^(?!/)(?!.*\.\.)[A-Za-z0-9._/-]{1,240}$")
_FORBIDDEN_TRUST_FIELDS: frozenset[str] = frozenset(
    {"pinnedPublicKeyPem", "publicKeyPem", "trustSelfSigned"}
)
_VALID_ARTIFACT_KINDS: frozenset[str] = frozenset(
    {
        "knowledge_base",
        "extension_package",
        "skill",
        "workbench",
        "workflow",
        "tool_service",
    }
)
_ALLOWED_MANIFEST_KEYS: frozenset[str] = frozenset(
    {
        "format",
        "bundle_id",
        "bundle_version",
        "artifact_kind",
        "bundle_sha256",
        "canonical_json_sha256",
        "files",
        "signature",
        "created_at",
        "issued_by",
        "payload_encoding",
    }
)


def strict_canonical_json(value: Any) -> bytes:
    """Serialize JSON canonically without mutating whitespace inside strings or keys."""
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=False,
    ).encode("utf-8")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _format_rfc3339(dt: datetime) -> str:
    utc = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_rfc3339(raw: str) -> datetime:
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _compute_bundle_sha256(files: Mapping[str, bytes]) -> str:
    hasher = hashlib.sha256()
    for rel_path in sorted(files):
        data = files[rel_path]
        path_bytes = rel_path.encode("utf-8")
        hasher.update(len(path_bytes).to_bytes(4, "big"))
        hasher.update(path_bytes)
        hasher.update(len(data).to_bytes(8, "big"))
        hasher.update(data)
    return hasher.hexdigest()


def _contains_forbidden_trust_field(obj: Any) -> str | None:
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            if isinstance(key, str) and key in _FORBIDDEN_TRUST_FIELDS:
                return key
            nested = _contains_forbidden_trust_field(value)
            if nested is not None:
                return nested
    elif isinstance(obj, list):
        for item in obj:
            nested = _contains_forbidden_trust_field(item)
            if nested is not None:
                return nested
    return None


def _validate_relative_path(path: str) -> None:
    if path == MANIFEST_FILENAME:
        raise SagepackError(f"Payload file may not overwrite {MANIFEST_FILENAME}")
    if not _REL_PATH_RE.fullmatch(path):
        raise SagepackError(f"Invalid .sagepack entry path: {path!r}")


def _load_ed25519_private_key(private_key_pem: bytes) -> Ed25519PrivateKey:
    key = load_pem_private_key(private_key_pem, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise SagepackError("Signing key must be an Ed25519 private key.")
    return key


def _load_ed25519_public_key(public_key_pem: str) -> Ed25519PublicKey:
    key = load_pem_public_key(public_key_pem.encode("utf-8"))
    if not isinstance(key, Ed25519PublicKey):
        raise SagepackVerificationError(
            "signature_mismatch", "Official key-ring entry is not an Ed25519 public key."
        )
    return key


def build_sagepack(
    *,
    bundle_id: str,
    bundle_version: str,
    artifact_kind: ArtifactKind,
    files: Mapping[str, bytes],
    signing_key_id: str,
    private_key_pem: bytes,
    created_at: datetime | None = None,
    issued_by: str | None = None,
) -> bytes:
    """Create a deterministic, Ed25519-signed `.sagepack` v1 archive."""
    if not _BUNDLE_ID_RE.fullmatch(bundle_id):
        raise SagepackError(f"Invalid bundle_id: {bundle_id!r}")
    if not _SEMVER_RE.fullmatch(bundle_version):
        raise SagepackError(f"Invalid semver bundle_version: {bundle_version!r}")
    if artifact_kind not in _VALID_ARTIFACT_KINDS:
        raise SagepackError(f"Invalid artifact_kind: {artifact_kind!r}")
    if not _KEY_ID_RE.fullmatch(signing_key_id):
        raise SagepackError(f"Invalid signing key_id: {signing_key_id!r}")
    if not files:
        raise SagepackError("A .sagepack bundle must contain at least one payload file.")

    for rel_path in files:
        _validate_relative_path(rel_path)

    file_entries = [
        {
            "path": rel_path,
            "sha256": _sha256_hex(files[rel_path]),
            "size_bytes": len(files[rel_path]),
        }
        for rel_path in sorted(files)
    ]
    bundle_sha256 = _compute_bundle_sha256(files)
    ts = _format_rfc3339(created_at or datetime.now(UTC))

    unsigned_manifest: dict[str, Any] = {
        "format": "sage.sagepack.v1",
        "bundle_id": bundle_id,
        "bundle_version": bundle_version,
        "artifact_kind": artifact_kind,
        "bundle_sha256": bundle_sha256,
        "files": file_entries,
        "created_at": ts,
        "payload_encoding": "binary_sagepack",
    }
    if issued_by is not None:
        unsigned_manifest["issued_by"] = issued_by

    canonical_unsigned = strict_canonical_json(unsigned_manifest)
    canonical_json_sha256 = _sha256_hex(canonical_unsigned)

    signed_payload = dict(unsigned_manifest)
    signed_payload["canonical_json_sha256"] = canonical_json_sha256
    private_key = _load_ed25519_private_key(private_key_pem)
    signature_hex = private_key.sign(canonical_unsigned).hex()

    manifest: dict[str, Any] = {
        **signed_payload,
        "signature": {
            "signature_alg": "ed25519",
            "key_id": signing_key_id,
            "signature_hex": signature_hex,
        },
    }

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        manifest_info = zipfile.ZipInfo(MANIFEST_FILENAME, date_time=_FIXED_ZIP_DATE)
        manifest_info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(manifest_info, strict_canonical_json(manifest))
        for rel_path in sorted(files):
            info = zipfile.ZipInfo(rel_path, date_time=_FIXED_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, files[rel_path])
    return buffer.getvalue()


def verify_sagepack(
    bundle_bytes: bytes,
    *,
    key_ring: OfficialPublicKeyRing,
    now: datetime | None = None,
) -> BundleVerificationResult:
    """Verify a `.sagepack` v1 archive strictly following the 7-step fail-closed order."""
    # Step 1: Parse archive and manifest canonical JSON
    try:
        with zipfile.ZipFile(io.BytesIO(bundle_bytes), mode="r") as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise SagepackVerificationError(
                    "file_sha256_mismatch", "Archive contains duplicate entries."
                )
            if MANIFEST_FILENAME not in names:
                raise SagepackVerificationError(
                    "canonical_digest_mismatch", f"Missing {MANIFEST_FILENAME}."
                )
            manifest_raw = archive.read(MANIFEST_FILENAME)
            payload_files: dict[str, bytes] = {}
            for name in names:
                if name == MANIFEST_FILENAME:
                    continue
                if not _REL_PATH_RE.fullmatch(name):
                    raise SagepackVerificationError(
                        "file_sha256_mismatch", f"Unsafe archive entry path: {name!r}"
                    )
                payload_files[name] = archive.read(name)
    except SagepackVerificationError:
        raise
    except (zipfile.BadZipFile, OSError, KeyError, RuntimeError) as exc:
        raise SagepackVerificationError(
            "canonical_digest_mismatch", f"Corrupt .sagepack archive: {exc}"
        ) from exc

    try:
        manifest = json.loads(manifest_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SagepackVerificationError(
            "canonical_digest_mismatch", f"Malformed {MANIFEST_FILENAME}: {exc}"
        ) from exc

    if not isinstance(manifest, dict):
        raise SagepackVerificationError("canonical_digest_mismatch", "Manifest must be an object.")

    # Step 2: Reject any bundle/response-supplied public key trust fields
    forbidden = _contains_forbidden_trust_field(manifest)
    if forbidden is not None:
        raise SagepackVerificationError(
            "response_supplied_pinnedPublicKeyPem_rejected",
            f"Forbidden trust field present in manifest: {forbidden}",
        )

    extra_keys = set(manifest) - _ALLOWED_MANIFEST_KEYS
    if extra_keys:
        raise SagepackVerificationError(
            "canonical_digest_mismatch",
            f"Unexpected manifest properties: {sorted(extra_keys)}",
        )

    if manifest.get("format") != "sage.sagepack.v1":
        raise SagepackVerificationError("canonical_digest_mismatch", "Unsupported bundle format.")

    sig_obj = manifest.get("signature")
    if not isinstance(sig_obj, dict) or set(sig_obj) != {
        "signature_alg",
        "key_id",
        "signature_hex",
    }:
        raise SagepackVerificationError("signature_mismatch", "Malformed signature block.")

    if sig_obj.get("signature_alg") != "ed25519":
        raise SagepackVerificationError("signature_mismatch", "Unsupported signature algorithm.")

    key_id = sig_obj.get("key_id")
    signature_hex = sig_obj.get("signature_hex")
    if not isinstance(key_id, str) or not _KEY_ID_RE.fullmatch(key_id):
        raise SagepackVerificationError("unknown_kid", "Invalid or missing key_id.")
    if not isinstance(signature_hex, str) or not _SIG_HEX_RE.fullmatch(signature_hex):
        raise SagepackVerificationError("signature_mismatch", "Malformed signature_hex.")

    # Step 3: Resolve key_id strictly from the host official public key ring
    entry = key_ring.lookup(key_id)
    if entry is None:
        raise SagepackVerificationError("unknown_kid", f"Unknown key_id: {key_id}")

    # Step 4: Reject rotated, revoked, or out-of-window keys
    if entry.status == "revoked":
        raise SagepackVerificationError("revoked_kid", f"Key is revoked: {key_id}")
    if entry.status == "rotated":
        raise SagepackVerificationError("rotated_kid_rejected", f"Key is rotated: {key_id}")

    current = now if now is not None else datetime.now(UTC)
    if entry.not_before is not None and current < _parse_rfc3339(entry.not_before):
        raise SagepackVerificationError("revoked_kid", f"Key is not yet valid: {key_id}")
    if entry.not_after is not None and current > _parse_rfc3339(entry.not_after):
        raise SagepackVerificationError("revoked_kid", f"Key has expired: {key_id}")

    # Step 5: Verify Ed25519 signature over unsigned canonical JSON
    unsigned_manifest = {
        key: value
        for key, value in manifest.items()
        if key not in {"signature", "canonical_json_sha256"}
    }
    canonical_unsigned = strict_canonical_json(unsigned_manifest)
    public_key = _load_ed25519_public_key(entry.public_key_pem)
    try:
        public_key.verify(bytes.fromhex(signature_hex), canonical_unsigned)
    except (InvalidSignature, ValueError) as exc:
        raise SagepackVerificationError(
            "signature_mismatch", "Ed25519 signature verification failed."
        ) from exc

    # Step 6: Verify canonical digest, file set equality, every file SHA-256 & size, bundle digest
    expected_canonical = manifest.get("canonical_json_sha256")
    if (
        not isinstance(expected_canonical, str)
        or not _SHA256_HEX_RE.fullmatch(expected_canonical)
        or _sha256_hex(canonical_unsigned) != expected_canonical
    ):
        raise SagepackVerificationError(
            "canonical_digest_mismatch", "canonical_json_sha256 mismatch."
        )

    manifest_files = manifest.get("files")
    if not isinstance(manifest_files, list) or not manifest_files:
        raise SagepackVerificationError("file_sha256_mismatch", "Manifest files[] must be non-empty.")

    seen_paths: set[str] = set()
    for row in manifest_files:
        if not isinstance(row, dict) or set(row) != {"path", "sha256", "size_bytes"}:
            raise SagepackVerificationError("file_sha256_mismatch", "Malformed files[] entry.")
        rel_path = row["path"]
        expected_hash = row["sha256"]
        expected_size = row["size_bytes"]
        if (
            not isinstance(rel_path, str)
            or not _REL_PATH_RE.fullmatch(rel_path)
            or rel_path in seen_paths
            or rel_path not in payload_files
        ):
            raise SagepackVerificationError(
                "file_sha256_mismatch", f"Missing or duplicate payload file: {rel_path!r}"
            )
        actual_bytes = payload_files[rel_path]
        if (
            not isinstance(expected_size, int)
            or isinstance(expected_size, bool)
            or len(actual_bytes) != expected_size
        ):
            raise SagepackVerificationError(
                "file_sha256_mismatch", f"File size mismatch for {rel_path}"
            )
        if not isinstance(expected_hash, str) or _sha256_hex(actual_bytes) != expected_hash:
            raise SagepackVerificationError(
                "file_sha256_mismatch", f"SHA-256 mismatch for {rel_path}"
            )
        seen_paths.add(rel_path)

    extra_files = set(payload_files) - seen_paths
    if extra_files:
        raise SagepackVerificationError(
            "file_sha256_mismatch", f"Unmanifested files in archive: {sorted(extra_files)}"
        )

    expected_bundle_sha = manifest.get("bundle_sha256")
    if (
        not isinstance(expected_bundle_sha, str)
        or _compute_bundle_sha256(payload_files) != expected_bundle_sha
    ):
        raise SagepackVerificationError("canonical_digest_mismatch", "bundle_sha256 mismatch.")

    # Step 7: All checks passed
    bundle_id = manifest.get("bundle_id")
    if not isinstance(bundle_id, str) or not _BUNDLE_ID_RE.fullmatch(bundle_id):
        raise SagepackVerificationError("canonical_digest_mismatch", "Invalid bundle_id.")
    return BundleVerificationResult(
        bundle_id=bundle_id,
        verified=True,
        key_id=key_id,
        key_ring_source="host_compiled_official_public_key_ring",
    )


def load_signing_credentials_from_settings(cfg: Settings) -> tuple[str, bytes]:
    """Load externally injected Ed25519 signing credentials; never generate keys."""
    key_id = cfg.sagepack_signing_key_id.strip()
    key_file = cfg.sagepack_signing_private_key_file.strip()
    if not key_id or not key_file:
        raise SagepackConfigurationError(
            "Sagepack signing credentials are not configured "
            "(REM_SAGEPACK_SIGNING_KEY_ID / REM_SAGEPACK_SIGNING_PRIVATE_KEY_FILE)."
        )
    path = Path(key_file)
    if not path.is_file():
        raise SagepackConfigurationError(
            "Configured REM_SAGEPACK_SIGNING_PRIVATE_KEY_FILE does not exist."
        )
    return key_id, path.read_bytes()


def load_key_ring_from_settings(cfg: Settings) -> OfficialPublicKeyRing:
    """Load externally injected official Ed25519 public key ring JSON file."""
    ring_file = cfg.sagepack_public_key_ring_file.strip()
    if not ring_file:
        raise SagepackConfigurationError(
            "Sagepack public key ring is not configured (REM_SAGEPACK_PUBLIC_KEY_RING_FILE)."
        )
    path = Path(ring_file)
    if not path.is_file():
        raise SagepackConfigurationError(
            "Configured REM_SAGEPACK_PUBLIC_KEY_RING_FILE does not exist."
        )
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("keys"), list):
        raise SagepackConfigurationError("Malformed official public key ring JSON.")
    entries = tuple(
        OfficialKeyRingEntry(
            key_id=str(item["key_id"]),
            signature_alg="ed25519",
            public_key_pem=str(item["public_key_pem"]),
            status=item["status"],
            introduced_epoch=str(item["introduced_epoch"]),
            not_before=item.get("not_before"),
            not_after=item.get("not_after"),
        )
        for item in raw["keys"]
    )
    return OfficialPublicKeyRing(ring_version=str(raw["ring_version"]), keys=entries)
