"""Pure ports for viral replication decomposition: scene cuts, ASR, and visual understanding (B7).

Dependency rule: ZERO imports from app.adapters.* (enforced by architecture unit tests).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

AvailabilityState = Literal[
    "observed",
    "not_present",
    "unknown",
    "unavailable",
    "source_ambiguous",
]


@dataclass(frozen=True, slots=True)
class SceneCut:
    start_seconds: float
    end_seconds: float
    score: float | None = None
    degraded: bool = False


@dataclass(frozen=True, slots=True)
class SceneAnalysisResult:
    duration_seconds: float
    cuts: tuple[SceneCut, ...]
    degraded: bool
    frame_dhashes: tuple[str, ...]
    audio_fingerprint: tuple[float, ...]
    has_audio: bool


class SceneCutDetectorError(Exception):
    code = "REFERENCE_PROBE_FAILED"


class SceneCutDetectorPort(Protocol):
    async def analyze_media(
        self,
        source: Path,
        *,
        duration_seconds: float | None = None,
    ) -> SceneAnalysisResult: ...


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    start_seconds: float
    end_seconds: float
    text: str


@dataclass(frozen=True, slots=True)
class AsrTranscriptionRequest:
    reference_sha256: str
    duration_seconds: float
    language: str
    has_audio: bool
    cut_boundaries: tuple[tuple[float, float], ...]
    audio_sha256: str | None = None
    audio_path: str | None = None


@dataclass(frozen=True, slots=True)
class AsrTranscriptionResult:
    availability: AvailabilityState
    language: str
    segments: tuple[TranscriptSegment, ...]
    provider: str = "fake-asr"
    model: str = "fake-asr-v1"


class AsrTranscriptionPort(Protocol):
    async def transcribe(self, request: AsrTranscriptionRequest) -> AsrTranscriptionResult: ...


VisualBeatLabel = Literal[
    "opening_hook",
    "pain_point",
    "demonstration_beat",
    "proof_reveal",
    "experience_cue",
    "closing_cta",
    "continuous_fallback",
    "structural_segment",
]


@dataclass(frozen=True, slots=True)
class VisualBeat:
    """Structured visual beat without any free-text summary fields."""

    start_seconds: float
    end_seconds: float
    dimension: Literal[
        "hook",
        "pain_tension",
        "narrative_beat",
        "proof_device",
        "experience_cue",
        "visual",
        "audio",
        "text",
        "cta",
        "claim_candidate",
        "unknown",
    ]
    beat_label: VisualBeatLabel
    availability: AvailabilityState


@dataclass(frozen=True, slots=True)
class OcrTextSegment:
    """Transient on-screen OCR/subtitle text converted to HMAC hashes at the port boundary."""

    start_seconds: float
    end_seconds: float
    text: str


@dataclass(frozen=True, slots=True)
class VisualClaimCandidate:
    """Structured claim candidate; stores only an irreversible hash, never raw text."""

    claim_id: str
    start_seconds: float
    end_seconds: float
    claim_type: str
    claim_hash: str | None = None


@dataclass(frozen=True, slots=True)
class VisualUnderstandingRequest:
    reference_sha256: str
    duration_seconds: float
    cuts: tuple[SceneCut, ...]
    transcript_availability: AvailabilityState


@dataclass(frozen=True, slots=True)
class VisualUnderstandingResult:
    primary_mechanism: str
    beats: tuple[VisualBeat, ...]
    claim_candidates: tuple[VisualClaimCandidate, ...]
    unknowns: tuple[str, ...]
    ocr_segments: tuple[OcrTextSegment, ...] = ()
    provider: str = "fake-visual"
    model: str = "fake-visual-v1"


class VisualUnderstandingPort(Protocol):
    async def analyze(
        self, request: VisualUnderstandingRequest
    ) -> VisualUnderstandingResult: ...
