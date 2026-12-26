from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum, StrEnum
from typing import Any
from uuid import UUID


class CanonicalJsonVersion(StrEnum):
    """Version identifier for canonical JSON serialization and digest calculation."""

    LEGACY_STRIP_V1 = "legacy_strip_v1"
    STRICT_V2 = "strict_v2"


def _decimal_string(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def _canonicalize(value: Any, *, strip_strings: bool) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return _canonicalize(asdict(value), strip_strings=strip_strings)
    if hasattr(value, "model_dump") and callable(value.model_dump):
        return _canonicalize(value.model_dump(mode="json"), strip_strings=strip_strings)
    if isinstance(value, Mapping):
        return {
            (str(key).strip() if strip_strings else str(key)): _canonicalize(
                item, strip_strings=strip_strings
            )
            for key, item in value.items()
        }
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return [_canonicalize(item, strip_strings=strip_strings) for item in value]
    if isinstance(value, Decimal):
        return _decimal_string(value)
    if isinstance(value, str):
        return value.strip() if strip_strings else value
    if isinstance(value, Enum):
        return _canonicalize(value.value, strip_strings=strip_strings)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def canonical_json(
    value: Any,
    *,
    version: CanonicalJsonVersion = CanonicalJsonVersion.STRICT_V2,
) -> str:
    """Serialize *value* as deterministic canonical JSON under the specified version.

    - ``STRICT_V2`` preserves dictionary keys and string values verbatim (no ``.strip()``)
      and rejects non-finite numbers (``NaN``/``Infinity``), matching the contract spec.
    - ``LEGACY_STRIP_V1`` preserves the historical ``.strip()`` normalization so persisted
      digests written prior to versioned canonicalization remain verifiable.
    """
    resolved = CanonicalJsonVersion(version)
    strip_strings = resolved is CanonicalJsonVersion.LEGACY_STRIP_V1
    return json.dumps(
        _canonicalize(value, strip_strings=strip_strings),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
        allow_nan=strip_strings,
    )


def canonical_digest(
    value: Any,
    *,
    version: CanonicalJsonVersion = CanonicalJsonVersion.LEGACY_STRIP_V1,
) -> str:
    """Compute SHA-256 hex digest of *value* using the declared canonical version.

    Default remains ``LEGACY_STRIP_V1`` for backward compatibility with existing callers;
    new versioned records must pass ``version=CanonicalJsonVersion.STRICT_V2`` explicitly.
    """
    serialized = canonical_json(value, version=version)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def canonical_digest_strict(value: Any) -> str:
    """Compute SHA-256 hex digest using strict canonical JSON (no implicit stripping)."""
    return canonical_digest(value, version=CanonicalJsonVersion.STRICT_V2)


def verify_canonical_digest(
    value: Any,
    expected_digest: str,
    *,
    version: CanonicalJsonVersion,
) -> bool:
    """Verify *expected_digest* strictly under *version* (never falls back across versions)."""
    if not isinstance(expected_digest, str) or len(expected_digest) != 64:
        return False
    actual = canonical_digest(value, version=version)
    return hmac.compare_digest(actual, expected_digest)
