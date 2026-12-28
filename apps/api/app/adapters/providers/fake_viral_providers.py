"""Deterministic fake ASR and visual understanding providers for B7 dev/CI (zero paid calls)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from app.ports.viral_replication import (
    AsrTranscriptionRequest,
    AsrTranscriptionResult,
    TranscriptSegment,
    VisualBeat,
    VisualClaimCandidate,
    VisualUnderstandingRequest,
    VisualUnderstandingResult,
)


class FakeAsrTranscriptionProvider:
    """Deterministic local ASR fake keyed by sha256 fixture map or cut boundaries."""

    def __init__(
        self,
        fixtures_by_sha256: Mapping[str, list[TranscriptSegment]] | None = None,
    ) -> None:
        self._fixtures = dict(fixtures_by_sha256 or {})

    async def transcribe(self, request: AsrTranscriptionRequest) -> AsrTranscriptionResult:
        if not request.has_audio:
            return AsrTranscriptionResult(
                availability="not_present",
                language=request.language,
                segments=(),
            )
        fixture = self._fixtures.get(request.reference_sha256.lower())
        if fixture is not None:
            return AsrTranscriptionResult(
                availability="observed" if fixture else "not_present",
                language=request.language,
                segments=tuple(fixture),
            )
        segments: list[TranscriptSegment] = []
        boundaries = request.cut_boundaries or ((0.0, request.duration_seconds),)
        for idx, (start_s, end_s) in enumerate(boundaries, start=1):
            segments.append(
                TranscriptSegment(
                    start_seconds=round(float(start_s), 3),
                    end_seconds=round(float(end_s), 3),
                    text=(
                        f"参考片段第{idx}段演示核心痛点与结构节奏变化"
                        if request.language.startswith("zh")
                        else f"Reference segment {idx} demonstrates hook pacing structure"
                    ),
                )
            )
        return AsrTranscriptionResult(
            availability="observed",
            language=request.language,
            segments=tuple(segments),
        )


class FakeVisualUnderstandingProvider:
    """Deterministic local visual beat analyzer driven by real cut timings."""

    def __init__(
        self,
        fixtures_by_sha256: Mapping[str, VisualUnderstandingResult] | None = None,
    ) -> None:
        self._fixtures = dict(fixtures_by_sha256 or {})

    async def analyze(
        self, request: VisualUnderstandingRequest
    ) -> VisualUnderstandingResult:
        fixture = self._fixtures.get(request.reference_sha256.lower())
        if fixture is not None:
            return fixture

        cuts = request.cuts
        beats: list[VisualBeat] = []
        unknowns: list[str] = []
        if not cuts or (len(cuts) == 1 and cuts[0].degraded):
            unknowns.append("scene_cuts_unavailable_single_segment_fallback")
            beats.append(
                VisualBeat(
                    start_seconds=0.0,
                    end_seconds=round(request.duration_seconds, 3),
                    dimension="unknown",
                    summary="Single continuous shot fallback; exact internal beat transitions unknown.",
                    availability="unknown",
                )
            )
        else:
            for idx, cut in enumerate(cuts):
                dim: Literal["hook", "cta", "proof_device"]
                if idx == 0:
                    dim = "hook"
                    summary = "Opening hook shot rhythm."
                elif idx == len(cuts) - 1:
                    dim = "cta"
                    summary = "Closing call-to-action slot rhythm."
                else:
                    dim = "proof_device"
                    summary = "Mid-video demonstration pacing."
                beats.append(
                    VisualBeat(
                        start_seconds=cut.start_seconds,
                        end_seconds=cut.end_seconds,
                        dimension=dim,
                        summary=summary,
                        availability="observed",
                    )
                )

        if request.transcript_availability == "not_present":
            unknowns.append("no_spoken_transcript_present")

        mid_start = cuts[1].start_seconds if len(cuts) >= 2 else 0.0
        mid_end = cuts[1].end_seconds if len(cuts) >= 2 else round(request.duration_seconds, 3)
        claims = (
            VisualClaimCandidate(
                claim_id="claim-01",
                start_seconds=0.0,
                end_seconds=cuts[0].end_seconds if cuts else round(request.duration_seconds, 3),
                claim_type="feature",
                normalized_hint="",
            ),
            VisualClaimCandidate(
                claim_id="claim-02",
                start_seconds=mid_start,
                end_seconds=mid_end,
                claim_type="unsupported_external_claim",
                normalized_hint="",
            ),
        )
        return VisualUnderstandingResult(
            primary_mechanism="proof-demonstration",
            beats=tuple(beats),
            claim_candidates=claims,
            unknowns=tuple(unknowns),
        )
