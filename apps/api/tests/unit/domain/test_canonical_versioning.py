from __future__ import annotations

import pytest

from app.domain.common.canonical import (
    CanonicalJsonVersion,
    canonical_digest,
    canonical_digest_strict,
    canonical_json,
    verify_canonical_digest,
)


def test_canonical_whitespace_differs_between_legacy_v1_and_strict_v2() -> None:
    payload = {" k ": " v ", "outer": " foo "}
    legacy_bytes = canonical_json(payload, version=CanonicalJsonVersion.LEGACY_STRIP_V1)
    strict_bytes = canonical_json(payload, version=CanonicalJsonVersion.STRICT_V2)

    assert legacy_bytes != strict_bytes
    assert legacy_bytes == '{"k":"v","outer":"foo"}'
    assert strict_bytes == '{" k ":" v ","outer":" foo "}'

    legacy_digest = canonical_digest(payload, version=CanonicalJsonVersion.LEGACY_STRIP_V1)
    strict_digest = canonical_digest_strict(payload)

    assert legacy_digest != strict_digest
    assert verify_canonical_digest(
        payload, legacy_digest, version=CanonicalJsonVersion.LEGACY_STRIP_V1
    )
    assert verify_canonical_digest(
        payload, strict_digest, version=CanonicalJsonVersion.STRICT_V2
    )
    assert not verify_canonical_digest(
        payload, legacy_digest, version=CanonicalJsonVersion.STRICT_V2
    )
    assert not verify_canonical_digest(
        payload, strict_digest, version=CanonicalJsonVersion.LEGACY_STRIP_V1
    )


def test_canonical_default_digest_remains_legacy_for_backward_compatibility() -> None:
    payload = {"text": "  hello  "}
    assert canonical_digest(payload) == canonical_digest(
        payload, version=CanonicalJsonVersion.LEGACY_STRIP_V1
    )


def test_canonical_v2_sorts_keys_and_preserves_utf8_verbatim() -> None:
    payload_a = {"b": "\u00e9", "a": 1}
    payload_b = {"a": 1, "b": "\u00e9"}
    assert canonical_json(payload_a, version=CanonicalJsonVersion.STRICT_V2) == '{"a":1,"b":"é"}'
    assert canonical_digest_strict(payload_a) == canonical_digest_strict(payload_b)


def test_canonical_rejects_non_finite_floats() -> None:
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")}, version=CanonicalJsonVersion.STRICT_V2)
