from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Self
from unittest.mock import patch

from app.domain.video.delivery_envelope import (
    UNKNOWN_FAKE_PROVIDER,
    UNKNOWN_NO_HUMAN_REVIEW,
    UNKNOWN_USER_ASSERTED_CLAIMS,
    build_evidence_refs,
    build_known_unknowns,
    compute_file_sha256_streaming,
    resolve_acceptance_status,
)


def test_compute_file_sha256_streaming_reads_in_chunks(tmp_path: Path) -> None:
    payload = (b"0123456789abcdef" * 1024) + b"tail!"
    target = tmp_path / "final.mp4"
    target.write_bytes(payload)

    expected = hashlib.sha256(payload).hexdigest()
    read_sizes: list[int] = []
    real_open = Path.open

    class _TrackingReader:
        def __init__(self, inner: object) -> None:
            self._inner = inner

        def __enter__(self) -> Self:
            self._inner.__enter__()  # type: ignore[attr-defined]
            return self

        def __exit__(self, *args: object) -> object:
            return self._inner.__exit__(*args)  # type: ignore[attr-defined]

        def read(self, size: int = -1) -> bytes:
            read_sizes.append(size)
            return self._inner.read(size)  # type: ignore[attr-defined]

    def _wrapped_open(self: Path, *args: object, **kwargs: object) -> object:
        fh = real_open(self, *args, **kwargs)  # type: ignore[arg-type]
        return _TrackingReader(fh)

    with patch.object(Path, "open", _wrapped_open):
        digest = compute_file_sha256_streaming(target, chunk_size=4096)

    assert digest == expected
    assert read_sizes
    assert all(0 < sz <= 4096 for sz in read_sizes)
    assert len(read_sizes) >= 4


def test_known_unknowns_computed_factually_per_condition() -> None:
    # 1. All three active -> all three statements present
    all_active = build_known_unknowns(
        provider_names=("fake_video", "deterministic"),
        has_human_review=False,
        has_user_asserted_or_unverified_claims=True,
    )
    assert UNKNOWN_FAKE_PROVIDER in all_active
    assert UNKNOWN_NO_HUMAN_REVIEW in all_active
    assert UNKNOWN_USER_ASSERTED_CLAIMS in all_active

    # 2. Fake provider condition false -> omitted
    no_fake = build_known_unknowns(
        provider_names=("external_video_provider", "external_tts_provider"),
        has_human_review=False,
        has_user_asserted_or_unverified_claims=True,
    )
    assert UNKNOWN_FAKE_PROVIDER not in no_fake
    assert UNKNOWN_NO_HUMAN_REVIEW in no_fake
    assert UNKNOWN_USER_ASSERTED_CLAIMS in no_fake

    # 3. Human review present -> omitted
    with_review = build_known_unknowns(
        provider_names=("fake",),
        has_human_review=True,
        has_user_asserted_or_unverified_claims=True,
    )
    assert UNKNOWN_FAKE_PROVIDER in with_review
    assert UNKNOWN_NO_HUMAN_REVIEW not in with_review
    assert UNKNOWN_USER_ASSERTED_CLAIMS in with_review

    # 4. Source-field evidence only -> user-assertion notice omitted
    verified_claims = build_known_unknowns(
        provider_names=("fake",),
        has_human_review=False,
        has_user_asserted_or_unverified_claims=False,
    )
    assert UNKNOWN_FAKE_PROVIDER in verified_claims
    assert UNKNOWN_NO_HUMAN_REVIEW in verified_claims
    assert UNKNOWN_USER_ASSERTED_CLAIMS not in verified_claims

    # 5. Empty provider_names fails conservative -> fake provider notice included
    empty_provider = build_known_unknowns(
        provider_names=(),
        has_human_review=True,
        has_user_asserted_or_unverified_claims=False,
    )
    assert empty_provider == (UNKNOWN_FAKE_PROVIDER,)

    # 6. All three false -> empty tuple (zero hardcoded constants)
    none_active = build_known_unknowns(
        provider_names=("external_video_provider",),
        has_human_review=True,
        has_user_asserted_or_unverified_claims=False,
    )
    assert none_active == ()


def test_acceptance_status_and_evidence_refs() -> None:
    assert resolve_acceptance_status(None) == "pending_review"
    assert resolve_acceptance_status({"decision": "pass"}) == "accepted"
    assert resolve_acceptance_status({"decision": "approved"}) == "accepted"
    assert resolve_acceptance_status({"decision": "revise"}) == "rework_required"
    assert resolve_acceptance_status({"decision": "reject"}) == "rejected"
    assert resolve_acceptance_status({"decision": "rejected"}) == "rejected"

    refs = build_evidence_refs(
        project_id="22222222-2222-4222-8222-222222222201",
        fact_snapshot_id="33333333-3333-4333-8333-333333333310",
        human_review_recorded=True,
    )
    assert refs == (
        "snapshot:33333333-3333-4333-8333-333333333310",
        "review:22222222-2222-4222-8222-222222222201",
        "human_review:22222222-2222-4222-8222-222222222201",
    )
