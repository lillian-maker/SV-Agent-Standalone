"""Pure local anti-copy fingerprinting and threshold checks (B7 / AD-10 / ADR 0027).

Stores ONLY minimal non-reversible hashes (normalized n-gram SHA-256 prefixes, segment hashes,
time ranges, 64-bit frame dHashes, and deterministic PCM audio envelope fingerprints).
Raw reference transcript or OCR text MUST NEVER be persisted or logged.
Zero third-party dependencies (stdlib only).
"""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# Centralized anti-copy thresholds (mirrored verbatim in docs/adr/0027-viral-replication-runtime-api.md).
TEXT_CJK_NGRAM_SIZE = 4
TEXT_EN_NGRAM_SIZE = 3
MAX_TEXT_NGRAM_OVERLAP_RATIO = 0.15
MAX_CONSECUTIVE_CJK_NGRAM_HITS = 5  # Equivalent to 8 consecutive CJK characters (4 + 5 - 1).
MAX_CONSECUTIVE_EN_NGRAM_HITS = 3   # Equivalent to 5 consecutive English words (3 + 3 - 1).
MIN_FRAME_DHASH_HAMMING_DISTANCE = 10  # 64-bit perceptual difference hash.
MAX_AUDIO_FINGERPRINT_SIMILARITY = 0.85  # Cosine similarity of normalized energy envelope bins.
_HASH_PREFIX_LEN = 16

_CJK_CHAR_RE = re.compile(r"[\u3400-\u9fff]")
_EN_WORD_RE = re.compile(r"[a-z0-9]+")


_DEFAULT_LOCAL_HMAC_KEY = b"sv-agent-viral-replication-local-v1"


def resolve_fingerprint_hmac_key(secret: object | None) -> bytes:
    """Resolve bytes HMAC key from settings.identity_hash_key (fallback for local tests)."""
    if secret is None:
        return _DEFAULT_LOCAL_HMAC_KEY
    raw = secret.get_secret_value() if hasattr(secret, "get_secret_value") else str(secret)
    cleaned = str(raw).strip()
    return cleaned.encode("utf-8") if cleaned else _DEFAULT_LOCAL_HMAC_KEY


def _short_hash(token: str, *, hmac_key: bytes | None = None) -> str:
    key = hmac_key if hmac_key is not None else _DEFAULT_LOCAL_HMAC_KEY
    return hmac.new(key, token.encode("utf-8"), hashlib.sha256).hexdigest()[:_HASH_PREFIX_LEN]


def hash_claim_token(claim: str, *, hmac_key: bytes | None = None) -> str:
    """Compute a keyed HMAC-SHA256 prefix for a normalized claim string."""
    norm = _normalize_cjk_stream(claim) + " " + " ".join(_normalize_en_tokens(claim))
    return _short_hash(f"claim:{norm.strip()}", hmac_key=hmac_key)


def _normalize_cjk_stream(text: str) -> str:
    return "".join(_CJK_CHAR_RE.findall(text))


def _normalize_en_tokens(text: str) -> list[str]:
    return _EN_WORD_RE.findall(text.casefold())


def _extract_cjk_ngram_hashes(text: str, *, hmac_key: bytes | None = None) -> list[str]:
    stream = _normalize_cjk_stream(text)
    if len(stream) < TEXT_CJK_NGRAM_SIZE:
        return []
    return [
        _short_hash(f"zh:{stream[idx:idx + TEXT_CJK_NGRAM_SIZE]}", hmac_key=hmac_key)
        for idx in range(len(stream) - TEXT_CJK_NGRAM_SIZE + 1)
    ]


def _extract_en_ngram_hashes(text: str, *, hmac_key: bytes | None = None) -> list[str]:
    tokens = _normalize_en_tokens(text)
    if len(tokens) < TEXT_EN_NGRAM_SIZE:
        return []
    return [
        _short_hash(f"en:{' '.join(tokens[idx:idx + TEXT_EN_NGRAM_SIZE])}", hmac_key=hmac_key)
        for idx in range(len(tokens) - TEXT_EN_NGRAM_SIZE + 1)
    ]


@dataclass(frozen=True, slots=True)
class OriginalityCheckResult:
    passed: bool
    violations: tuple[str, ...]
    text_overlap_ratio: float
    max_consecutive_cjk_hits: int
    max_consecutive_en_hits: int
    min_frame_hamming_distance: int | None
    audio_similarity: float | None
    sha256_matched: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "violations": list(self.violations),
            "text_overlap_ratio": round(self.text_overlap_ratio, 4),
            "max_consecutive_cjk_hits": self.max_consecutive_cjk_hits,
            "max_consecutive_en_hits": self.max_consecutive_en_hits,
            "min_frame_hamming_distance": self.min_frame_hamming_distance,
            "audio_similarity": (
                round(self.audio_similarity, 4) if self.audio_similarity is not None else None
            ),
            "sha256_matched": self.sha256_matched,
            "thresholds": {
                "max_text_ngram_overlap_ratio": MAX_TEXT_NGRAM_OVERLAP_RATIO,
                "max_consecutive_cjk_ngram_hits": MAX_CONSECUTIVE_CJK_NGRAM_HITS,
                "max_consecutive_en_ngram_hits": MAX_CONSECUTIVE_EN_NGRAM_HITS,
                "min_frame_dhash_hamming_distance": MIN_FRAME_DHASH_HAMMING_DISTANCE,
                "max_audio_fingerprint_similarity": MAX_AUDIO_FINGERPRINT_SIMILARITY,
            },
        }


def build_text_fingerprints(
    segments: Sequence[tuple[float, float, str]],
    *,
    hmac_key: bytes | None = None,
) -> dict[str, Any]:
    """Convert raw transcript/OCR timed segments into irreversible keyed HMAC fingerprints.

    Output contains ZERO raw text — only HMAC n-gram hashes, segment hashes, lengths, and time spans.
    """
    cjk_hashes: set[str] = set()
    en_hashes: set[str] = set()
    segment_meta: list[dict[str, Any]] = []
    total_chars = 0

    for start, end, raw_text in segments:
        text = raw_text.strip()
        if not text:
            continue
        total_chars += len(text)
        seg_cjk = _extract_cjk_ngram_hashes(text, hmac_key=hmac_key)
        seg_en = _extract_en_ngram_hashes(text, hmac_key=hmac_key)
        cjk_hashes.update(seg_cjk)
        en_hashes.update(seg_en)
        norm_full = _normalize_cjk_stream(text) + " ".join(_normalize_en_tokens(text))
        segment_meta.append(
            {
                "start_seconds": round(float(start), 3),
                "end_seconds": round(float(end), 3),
                "char_count": len(text),
                "segment_hash": _short_hash(f"seg:{norm_full}", hmac_key=hmac_key)
                if norm_full
                else None,
            }
        )

    return {
        "hash_scheme": "hmac-sha256",
        "cjk_ngram_size": TEXT_CJK_NGRAM_SIZE,
        "en_ngram_size": TEXT_EN_NGRAM_SIZE,
        "cjk_ngram_hashes": sorted(cjk_hashes),
        "en_ngram_hashes": sorted(en_hashes),
        "segment_count": len(segment_meta),
        "total_char_count": total_chars,
        "segments": segment_meta,
    }


def _max_consecutive_hits(hashes: Sequence[str], ref_set: set[str]) -> int:
    best = 0
    current = 0
    for item in hashes:
        if item in ref_set:
            current += 1
            best = max(best, current)
        else:
            current = 0
    return best


def check_text_originality(
    candidate_texts: Sequence[str],
    reference_text_fingerprints: Mapping[str, Any],
    *,
    hmac_key: bytes | None = None,
) -> OriginalityCheckResult:
    """Verify adapted copy does not plagiarize reference transcript/OCR hashes."""
    ref_cjk = {str(x) for x in (reference_text_fingerprints.get("cjk_ngram_hashes") or ())}
    ref_en = {str(x) for x in (reference_text_fingerprints.get("en_ngram_hashes") or ())}
    if not ref_cjk and not ref_en:
        return OriginalityCheckResult(
            passed=True,
            violations=(),
            text_overlap_ratio=0.0,
            max_consecutive_cjk_hits=0,
            max_consecutive_en_hits=0,
            min_frame_hamming_distance=None,
            audio_similarity=None,
            sha256_matched=False,
        )

    cand_cjk_all: set[str] = set()
    cand_en_all: set[str] = set()
    max_consec_cjk = 0
    max_consec_en = 0

    for text in candidate_texts:
        cjk_seq = _extract_cjk_ngram_hashes(text, hmac_key=hmac_key)
        en_seq = _extract_en_ngram_hashes(text, hmac_key=hmac_key)
        cand_cjk_all.update(cjk_seq)
        cand_en_all.update(en_seq)
        max_consec_cjk = max(max_consec_cjk, _max_consecutive_hits(cjk_seq, ref_cjk))
        max_consec_en = max(max_consec_en, _max_consecutive_hits(en_seq, ref_en))

    total_cand_ngrams = len(cand_cjk_all) + len(cand_en_all)
    overlap_hits = len(cand_cjk_all & ref_cjk) + len(cand_en_all & ref_en)
    overlap_ratio = (overlap_hits / total_cand_ngrams) if total_cand_ngrams > 0 else 0.0

    violations: list[str] = []
    if overlap_ratio > MAX_TEXT_NGRAM_OVERLAP_RATIO:
        violations.append("TEXT_NGRAM_OVERLAP_EXCEEDED")
    if max_consec_cjk >= MAX_CONSECUTIVE_CJK_NGRAM_HITS:
        violations.append("TEXT_CONSECUTIVE_CJK_COPY")
    if max_consec_en >= MAX_CONSECUTIVE_EN_NGRAM_HITS:
        violations.append("TEXT_CONSECUTIVE_EN_COPY")

    return OriginalityCheckResult(
        passed=not violations,
        violations=tuple(violations),
        text_overlap_ratio=overlap_ratio,
        max_consecutive_cjk_hits=max_consec_cjk,
        max_consecutive_en_hits=max_consec_en,
        min_frame_hamming_distance=None,
        audio_similarity=None,
        sha256_matched=False,
    )


def compute_dhash_from_gray_9x8(raw_72_bytes: bytes) -> str:
    """Compute a 64-bit difference hash (16-char hex) from a 9x8 grayscale frame."""
    if len(raw_72_bytes) != 72:
        raise ValueError(f"Expected 72 grayscale bytes (9x8), got {len(raw_72_bytes)}.")
    bits = 0
    for row in range(8):
        offset = row * 9
        for col in range(8):
            left = raw_72_bytes[offset + col]
            right = raw_72_bytes[offset + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:016x}"


def hamming_distance_64(hex_a: str, hex_b: str) -> int:
    return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()


def compute_audio_fingerprint_from_pcm_s16le(
    pcm_bytes: bytes,
    *,
    num_bins: int = 32,
) -> list[float]:
    """Compute a deterministic normalized RMS energy-envelope vector from mono s16le PCM.

    Returns an empty list when the audio track is absent or completely silent.
    """
    sample_count = len(pcm_bytes) // 2
    if sample_count < 1:
        return []
    samples = struct.unpack(f"<{sample_count}h", pcm_bytes[: sample_count * 2])
    bin_count = max(1, min(num_bins, sample_count))
    bin_size = max(1, sample_count // bin_count)
    energies: list[float] = []
    for idx in range(bin_count):
        start = idx * bin_size
        end = sample_count if idx == bin_count - 1 else min(sample_count, start + bin_size)
        window = samples[start:end]
        if not window:
            energies.append(0.0)
            continue
        mean_sq = sum(float(s) * float(s) for s in window) / len(window)
        energies.append(math.sqrt(mean_sq))
    norm = math.sqrt(sum(val * val for val in energies))
    if norm < 1e-6:
        return []
    return [round(val / norm, 6) for val in energies]


def audio_fingerprint_similarity(
    fp_a: Sequence[float],
    fp_b: Sequence[float],
) -> float | None:
    """Cosine similarity between two normalized energy-envelope audio fingerprints."""
    if not fp_a or not fp_b:
        return None
    length = min(len(fp_a), len(fp_b))
    a = [float(fp_a[i]) for i in range(length)]
    b = [float(fp_b[i]) for i in range(length)]
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a < 1e-6 or norm_b < 1e-6:
        return None
    dot = sum(a[i] * b[i] for i in range(length))
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def evaluate_media_originality(
    *,
    reference_sha256: str,
    reference_dhashes: Sequence[str],
    reference_audio_fp: Sequence[float],
    output_sha256: str,
    output_dhashes: Sequence[str],
    output_audio_fp: Sequence[float],
    text_result: OriginalityCheckResult | None = None,
) -> OriginalityCheckResult:
    """Compare generated output media against stored reference fingerprints."""
    violations: list[str] = list(text_result.violations) if text_result is not None else []
    sha_matched = bool(
        reference_sha256
        and output_sha256
        and reference_sha256.lower() == output_sha256.lower()
    )
    if sha_matched:
        violations.append("MEDIA_SHA256_IDENTICAL")

    min_hamming: int | None = None
    if reference_dhashes and output_dhashes:
        distances = [
            hamming_distance_64(r_h, o_h)
            for r_h in reference_dhashes
            for o_h in output_dhashes
        ]
        if distances:
            min_hamming = min(distances)
            if min_hamming <= MIN_FRAME_DHASH_HAMMING_DISTANCE:
                violations.append("FRAME_DHASH_TOO_SIMILAR")

    audio_sim = audio_fingerprint_similarity(reference_audio_fp, output_audio_fp)
    if audio_sim is not None and audio_sim >= MAX_AUDIO_FINGERPRINT_SIMILARITY:
        violations.append("AUDIO_FINGERPRINT_TOO_SIMILAR")

    return OriginalityCheckResult(
        passed=not violations,
        violations=tuple(dict.fromkeys(violations)),
        text_overlap_ratio=text_result.text_overlap_ratio if text_result else 0.0,
        max_consecutive_cjk_hits=text_result.max_consecutive_cjk_hits if text_result else 0,
        max_consecutive_en_hits=text_result.max_consecutive_en_hits if text_result else 0,
        min_frame_hamming_distance=min_hamming,
        audio_similarity=audio_sim,
        sha256_matched=sha_matched,
    )
