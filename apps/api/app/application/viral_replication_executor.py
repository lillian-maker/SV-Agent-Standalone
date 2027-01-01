"""Async executor for B7 viral replication decompose and adapt stages (AD-10).

Invariants:
- Paid port calls (ASR / Visual) are preceded by ensure_paid_calls_enabled() and a committed
  reserve_viral_replication_stage() reservation.
- Raw transcript / OCR text is NEVER logged and NEVER persisted in DB/artifacts.
  Only minimal anti-copy fingerprints (normalized n-gram hashes, time spans, lengths) are saved.
- Known errors release the stage reservation; unknown errors keep it frozen in 'reconciling'.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import ScriptGenerationRecord, ScriptVersionRecord
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.studio_models import DirectUploadRecord
from app.adapters.db.viral_replication_repository import ViralReplicationRepository
from app.adapters.media.ffmpeg_scene_cuts import FfmpegSceneCutDetector
from app.adapters.providers.fake_viral_providers import (
    FakeAsrTranscriptionProvider,
    FakeVisualUnderstandingProvider,
)
from app.adapters.storage.object_store import DualWriteObjectStore
from app.application.paid_calls_guard import ensure_paid_calls_enabled
from app.application.points_ledger import PointsLedgerService
from app.application.storyboard_reviews import (
    StoryboardIdempotencyConflictError,
    StoryboardNotReadyError,
    StoryboardReviewService,
)
from app.application.video_projects import StepBlocked
from app.domain.common.canonical import canonical_digest
from app.domain.products.entities import FactStatus
from app.domain.scripts.validation import validate_script
from app.domain.viral_replication.contract_builder import build_decomposition_artifacts
from app.domain.viral_replication.originality import (
    build_text_fingerprints,
    check_text_originality,
    resolve_fingerprint_hmac_key,
)
from app.domain.viral_replication.script_adapter import (
    AdaptationValidationError,
    build_adapted_script_draft,
)
from app.observability.logging import redact_text
from app.ports.viral_replication import (
    AsrTranscriptionPort,
    AsrTranscriptionRequest,
    SceneCutDetectorError,
    SceneCutDetectorPort,
    VisualBeatLabel,
    VisualUnderstandingPort,
    VisualUnderstandingRequest,
)
from app.settings import settings

LOGGER = logging.getLogger(__name__)

# Fixed server-owned observation strings per VisualBeatLabel (never accepts provider free text).
_BEAT_OBSERVATION_BY_LABEL: dict[VisualBeatLabel, str] = {
    "opening_hook": "Opening hook timing slot observed locally.",
    "pain_point": "Pain tension timing slot observed locally.",
    "demonstration_beat": "Demonstration beat timing slot observed locally.",
    "proof_reveal": "Proof reveal timing slot observed locally.",
    "experience_cue": "Experience cue timing slot observed locally.",
    "closing_cta": "Closing call-to-action slot observed locally.",
    "continuous_fallback": "Single continuous shot fallback; internal beat transitions unknown.",
    "structural_segment": "Structural segment timing slot observed locally.",
}


class ViralReplicationExecutor:
    def __init__(
        self,
        session: AsyncSession,
        *,
        tenant_id: UUID,
        object_store: DualWriteObjectStore | None = None,
        output_root: Path | None = None,
        scene_detector: SceneCutDetectorPort | None = None,
        asr_provider: AsrTranscriptionPort | None = None,
        visual_provider: VisualUnderstandingPort | None = None,
    ) -> None:
        self._session = session
        self._tenant_id = tenant_id
        self._repo = ViralReplicationRepository(session, tenant_id=tenant_id)
        self._products = ProductRepository(session, tenant_id=tenant_id)
        self._object_store = object_store
        self._output_root = (output_root or Path(settings.video_project_output_dir)).resolve()
        self._scene_detector: SceneCutDetectorPort = scene_detector or FfmpegSceneCutDetector()
        self._asr_provider: AsrTranscriptionPort = asr_provider or FakeAsrTranscriptionProvider()
        self._visual_provider: VisualUnderstandingPort = (
            visual_provider or FakeVisualUnderstandingProvider()
        )

    async def _materialize_reference_path(self, upload: DirectUploadRecord) -> Path | None:
        if self._object_store is not None:
            mat = await self._object_store.materialize(upload.object_key)
            if mat is not None and mat.is_file():
                return mat
        local_candidate = (self._output_root / upload.object_key).resolve()
        if local_candidate.is_relative_to(self._output_root) and local_candidate.is_file():
            return local_candidate
        return None

    async def execute_decompose(self, job_id: UUID) -> str:
        """Execute reference decomposition with prior paid-call guard and credit reservation."""
        job = await self._repo.get_job(job_id, for_update=True)
        if job is None:
            return "missing"
        # Strict allowlist: never re-run terminal, failed, or reconciling jobs.
        if job.status != "decomposing":
            return job.status

        now = datetime.now(UTC)
        ledger = PointsLedgerService(self._session, tenant_id=self._tenant_id)
        try:
            await ensure_paid_calls_enabled("text")
        except StepBlocked as exc:
            if job.decompose_reservation_id is not None:
                await ledger.release(
                    reservation_id=job.decompose_reservation_id,
                    outcome="released",
                    reason_code=exc.code,
                )
            job.status = "failed"
            job.error_code = exc.code
            job.error_detail = "Paid external provider calls are disabled."
            job.updated_at = now
            await self._session.flush()
            return "failed"

        if job.decompose_reservation_id is None:
            res_id = uuid4()
            idem_key = f"vr:decompose:{job.id}"
            entry, quote = await ledger.reserve_viral_replication_stage(
                reservation_id=res_id,
                idempotency_key=idem_key,
                stage="decompose",
                viral_job_id=job.id,
                provider="fake-viral-decompose",
                model="local-ffmpeg+fake-v1",
                estimated_cost_cny=Decimal(0),
                sell_price_card_version=job.sell_price_card_version,
            )
            # M-2: store authoritative reservation_id returned by the ledger.
            job.decompose_reservation_id = entry.reservation_id
            job.decompose_idempotency_key = entry.idempotency_key
            job.decompose_credits = quote.credits
            await self._session.flush()

        assert job.decompose_reservation_id is not None
        res_id = job.decompose_reservation_id
        reserve_row = await ledger.repository.get_reserve_entry(res_id)
        terminal_row = await ledger.repository.get_terminal_entry(res_id)
        if reserve_row is None or terminal_row is not None:
            LOGGER.warning(
                "skipping decompose execution: reservation missing or already terminal job_id=%s",
                job.id,
            )
            return job.status

        upload = await self._session.scalar(
            select(DirectUploadRecord).where(
                DirectUploadRecord.tenant_id == self._tenant_id,
                DirectUploadRecord.id == job.reference_upload_id,
            )
        )
        if upload is None or upload.status != "verified" or upload.purged_at is not None:
            await ledger.release(
                reservation_id=res_id,
                outcome="released",
                reason_code="REFERENCE_VIDEO_PURGED",
            )
            job.status = "failed"
            job.error_code = "REFERENCE_VIDEO_PURGED"
            job.error_detail = "Reference video was purged before decomposition."
            job.updated_at = now
            await self._session.flush()
            return "failed"

        source_path = await self._materialize_reference_path(upload)
        if source_path is None:
            await ledger.release(
                reservation_id=res_id,
                outcome="released",
                reason_code="REFERENCE_PROBE_FAILED",
            )
            job.status = "failed"
            job.error_code = "REFERENCE_PROBE_FAILED"
            job.error_detail = "Reference video object is unavailable for decomposition."
            job.updated_at = now
            await self._session.flush()
            return "failed"

        try:
            scene_result = await self._scene_detector.analyze_media(
                source_path,
                duration_seconds=upload.duration_seconds,
            )
        except SceneCutDetectorError as exc:
            await ledger.release(
                reservation_id=res_id,
                outcome="released",
                reason_code=exc.code,
            )
            job.status = "failed"
            job.error_code = exc.code
            job.error_detail = "Unable to probe or segment reference video."
            job.updated_at = now
            await self._session.flush()
            return "failed"

        if scene_result.duration_seconds > float(settings.reference_video_max_duration_seconds):
            await ledger.release(
                reservation_id=res_id,
                outcome="released",
                reason_code="REFERENCE_VIDEO_TOO_LONG",
            )
            job.status = "failed"
            job.error_code = "REFERENCE_VIDEO_TOO_LONG"
            job.error_detail = "Reference video exceeds max allowed duration."
            job.updated_at = now
            await self._session.flush()
            return "failed"

        # Invoke ASR and visual understanding ports; unknown failures keep reservation frozen.
        try:
            asr_res = await self._asr_provider.transcribe(
                AsrTranscriptionRequest(
                    reference_sha256=job.reference_sha256,
                    duration_seconds=scene_result.duration_seconds,
                    language=job.language,
                    has_audio=scene_result.has_audio,
                    cut_boundaries=tuple(
                        (c.start_seconds, c.end_seconds) for c in scene_result.cuts
                    ),
                )
            )
            visual_res = await self._visual_provider.analyze(
                VisualUnderstandingRequest(
                    reference_sha256=job.reference_sha256,
                    duration_seconds=scene_result.duration_seconds,
                    cuts=scene_result.cuts,
                    transcript_availability=asr_res.availability,
                )
            )
        except Exception as exc:  # noqa: BLE001 - fail closed: freeze reservation on any unknown provider error
            LOGGER.warning(
                "viral decomposition provider error job_id=%s ref_sha=%s error_type=%s raw_error=%s",
                job.id,
                job.reference_sha256,
                type(exc).__name__,
                redact_text(str(exc))[:1000],
            )
            job.status = "reconciling"
            job.error_code = "VIRAL_REPLICATION_UNRECONCILED"
            job.error_detail = f"Provider outcome unknown: {type(exc).__name__}"
            job.updated_at = now
            await self._session.flush()
            return "reconciling"

        # Convert raw ASR transcript AND visual OCR/subtitle segments into keyed HMAC
        # anti-copy hashes IMMEDIATELY at the port boundary. Raw text is NEVER logged/persisted.
        hmac_key = resolve_fingerprint_hmac_key(settings)
        combined_text_segments = [
            *[(seg.start_seconds, seg.end_seconds, seg.text) for seg in asr_res.segments],
            *[(ocr.start_seconds, ocr.end_seconds, ocr.text) for ocr in visual_res.ocr_segments],
        ]
        text_fps = build_text_fingerprints(combined_text_segments, hmac_key=hmac_key)
        LOGGER.info(
            "viral decomposition completed job_id=%s ref_sha=%s duration_s=%.2f cut_count=%d "
            "transcript_availability=%s asr_segments=%d ocr_segments=%d total_char_count=%d frame_hashes=%d",
            job.id,
            job.reference_sha256,
            scene_result.duration_seconds,
            len(scene_result.cuts),
            asr_res.availability,
            len(asr_res.segments),
            len(visual_res.ocr_segments),
            text_fps["total_char_count"],
            len(scene_result.frame_dhashes),
        )

        src_ref_id = f"src-{job.reference_upload_id}"
        timeline: list[dict[str, Any]] = [
            {
                "start_seconds": beat.start_seconds,
                "end_seconds": beat.end_seconds,
                "dimension": beat.dimension,
                "observation": _BEAT_OBSERVATION_BY_LABEL[beat.beat_label],
                "availability": beat.availability,
                "source_refs": [src_ref_id],
            }
            for beat in visual_res.beats
        ]
        # Append timing-only audio/transcript observation without ANY raw text content.
        audio_obs_state = (
            "not_reported" if asr_res.availability == "not_present" else asr_res.availability
        )
        timeline.append(
            {
                "start_seconds": 0.0,
                "end_seconds": scene_result.duration_seconds,
                "dimension": "audio",
                "observation": (
                    f"Transcript availability={asr_res.availability}, "
                    f"segments={text_fps['segment_count']}, chars={text_fps['total_char_count']}."
                ),
                "availability": audio_obs_state,
                "source_refs": [src_ref_id],
            }
        )

        unknowns = list(visual_res.unknowns)
        if scene_result.degraded and "scene_cuts_unavailable_single_segment_fallback" not in unknowns:
            unknowns.append("scene_cuts_unavailable_single_segment_fallback")

        rb_art, dm_art, ph_art = build_decomposition_artifacts(
            job_id=job.id,
            reference_upload_id=job.reference_upload_id,
            reference_sha256=job.reference_sha256,
            duration_seconds=scene_result.duration_seconds,
            primary_mechanism=visual_res.primary_mechanism,
            timeline=timeline,
            unsupported_claims=[],
            unknowns=unknowns,
            now=now,
        )
        await self._repo.add_artifact(
            job_id=job.id,
            artifact_type="reference_bundle",
            schema_version=rb_art["schema_version"],
            content_digest=rb_art["content_digest"],
            payload=rb_art,
            now=now,
        )
        await self._repo.add_artifact(
            job_id=job.id,
            artifact_type="decomposition_map",
            schema_version=dm_art["schema_version"],
            content_digest=dm_art["content_digest"],
            payload=dm_art,
            now=now,
        )
        await self._repo.add_artifact(
            job_id=job.id,
            artifact_type="pattern_hypothesis",
            schema_version=ph_art["schema_version"],
            content_digest=ph_art["content_digest"],
            payload=ph_art,
            now=now,
        )

        job.reference_duration_seconds = scene_result.duration_seconds
        job.primary_mechanism = visual_res.primary_mechanism
        job.source_fingerprints = {
            "text": text_fps,
            "frame_dhashes": list(scene_result.frame_dhashes),
            "audio_fingerprint": list(scene_result.audio_fingerprint),
            "has_audio": scene_result.has_audio,
            "cut_count": len(scene_result.cuts),
            "cut_degraded": scene_result.degraded,
            "transcript_availability": asr_res.availability,
            "claim_candidates": [
                {
                    "claim_id": c.claim_id,
                    "start_seconds": c.start_seconds,
                    "end_seconds": c.end_seconds,
                    "claim_type": c.claim_type,
                    "claim_hash": c.claim_hash,
                }
                for c in visual_res.claim_candidates
            ],
        }
        job.status = "decomposed"
        job.error_code = None
        job.error_detail = None
        job.updated_at = now
        await self._session.flush()

        await ledger.settle(
            reservation_id=res_id,
            actual_units={"stage": "decompose"},
            outcome="succeeded",
        )
        return "decomposed"

    async def execute_adapt(self, job_id: UUID) -> str:
        """Compile adapted ScriptVersion & draft StoryboardVersion from the frozen contract."""
        job = await self._repo.get_job(job_id, for_update=True)
        if job is None:
            return "missing"
        # Strict allowlist: never re-run terminal, failed, or reconciling jobs.
        if job.status != "adapting":
            return job.status

        now = datetime.now(UTC)
        ledger = PointsLedgerService(self._session, tenant_id=self._tenant_id)
        contract = await self._repo.get_contract(job.id)
        if contract is None or job.snapshot_id is None:
            if job.adapt_reservation_id is not None:
                await ledger.release(
                    reservation_id=job.adapt_reservation_id,
                    outcome="released",
                    reason_code="REPLICATION_CONTRACT_NOT_FROZEN",
                )
            job.status = "failed"
            job.error_code = "REPLICATION_CONTRACT_NOT_FROZEN"
            job.error_detail = "Replication contract is missing for adaptation."
            job.updated_at = now
            await self._session.flush()
            return "contract_missing"

        try:
            await ensure_paid_calls_enabled("text")
        except StepBlocked as exc:
            if job.adapt_reservation_id is not None:
                await ledger.release(
                    reservation_id=job.adapt_reservation_id,
                    outcome="released",
                    reason_code=exc.code,
                )
            job.status = "failed"
            job.error_code = exc.code
            job.error_detail = "Paid external provider calls are disabled."
            job.updated_at = now
            await self._session.flush()
            return "failed"

        if job.adapt_reservation_id is None:
            res_id = uuid4()
            idem_key = f"vr:adapt:{job.id}"
            entry, quote = await ledger.reserve_viral_replication_stage(
                reservation_id=res_id,
                idempotency_key=idem_key,
                stage="adapt",
                viral_job_id=job.id,
                provider="fake-viral-adapt",
                model="deterministic-pattern-v1",
                estimated_cost_cny=Decimal(0),
                sell_price_card_version=job.sell_price_card_version,
            )
            # M-2: store authoritative reservation_id returned by the ledger.
            job.adapt_reservation_id = entry.reservation_id
            job.adapt_idempotency_key = entry.idempotency_key
            job.adapt_credits = quote.credits
            await self._session.flush()

        assert job.adapt_reservation_id is not None
        res_id = job.adapt_reservation_id
        reserve_row = await ledger.repository.get_reserve_entry(res_id)
        terminal_row = await ledger.repository.get_terminal_entry(res_id)
        if reserve_row is None or terminal_row is not None:
            LOGGER.warning(
                "skipping adapt execution: reservation missing or already terminal job_id=%s",
                job.id,
            )
            return job.status

        all_facts = {f.id: f for f in await self._products.list_facts(job.snapshot_id)}
        selected_ids = [UUID(x) for x in contract.selected_fact_ids]
        excluded_ids = [UUID(x) for x in contract.excluded_fact_ids]
        unconfirmed_after_freeze = [
            fid
            for fid in selected_ids
            if fid not in all_facts
            or all_facts[fid].status not in {FactStatus.CONFIRMED, FactStatus.LOCKED}
        ]
        if unconfirmed_after_freeze:
            await ledger.release(
                reservation_id=res_id,
                outcome="released",
                reason_code="FACT_UNCONFIRMED",
            )
            job.status = "failed"
            job.error_code = "FACT_UNCONFIRMED"
            job.error_detail = "One or more selected facts are no longer confirmed."
            job.updated_at = now
            await self._session.flush()
            return "failed"

        selected_facts = [all_facts[fid] for fid in selected_ids if fid in all_facts]
        excluded_facts = [all_facts[fid] for fid in excluded_ids if fid in all_facts]

        # Originality check runs FIRST (and works even AFTER reference video purge)
        # so plagiarized copy always surfaces ORIGINALITY_COPY_DETECTED rather than pacing errors.
        hmac_key = resolve_fingerprint_hmac_key(settings)
        text_fps = (job.source_fingerprints or {}).get("text") or {}
        selected_texts = [f.claim for f in selected_facts if f.claim.strip()]
        pre_orig = check_text_originality(selected_texts, text_fps, hmac_key=hmac_key)
        if not pre_orig.passed:
            await ledger.release(
                reservation_id=res_id,
                outcome="released",
                reason_code="ORIGINALITY_COPY_DETECTED",
            )
            job.originality_report = pre_orig.to_dict()
            job.status = "failed"
            job.error_code = "ORIGINALITY_COPY_DETECTED"
            job.error_detail = f"Violations: {', '.join(pre_orig.violations)}"
            job.updated_at = now
            await self._session.flush()
            return "failed"

        try:
            compiled, draft = build_adapted_script_draft(
                primary_mechanism=contract.primary_mechanism,
                target_duration_seconds=job.target_duration_seconds,
                language=job.language,
                snapshot_id=job.snapshot_id,
                selected_facts=selected_facts,
                excluded_facts=excluded_facts,
            )
        except AdaptationValidationError as exc:
            await ledger.release(
                reservation_id=res_id,
                outcome="released",
                reason_code=exc.code,
            )
            job.status = "failed"
            job.error_code = exc.code
            job.error_detail = redact_text(str(exc))[:400]
            job.updated_at = now
            await self._session.flush()
            return "failed"

        # Originality check works EVEN AFTER the reference video bytes have been purged.
        candidate_texts = [
            txt
            for shot in draft.shots
            for txt in (shot.voiceover, shot.caption)
            if txt.strip()
        ]
        orig_result = check_text_originality(candidate_texts, text_fps, hmac_key=hmac_key)
        if not orig_result.passed:
            await ledger.release(
                reservation_id=res_id,
                outcome="released",
                reason_code="ORIGINALITY_COPY_DETECTED",
            )
            job.originality_report = orig_result.to_dict()
            job.status = "failed"
            job.error_code = "ORIGINALITY_COPY_DETECTED"
            job.error_detail = f"Violations: {', '.join(orig_result.violations)}"
            job.updated_at = now
            await self._session.flush()
            return "failed"

        report = validate_script(
            draft,
            {f.id: f for f in selected_facts},
            excluded_facts={f.id: f for f in excluded_facts},
            pattern_definition=compiled,
        )
        config = {
            "target_duration_seconds": job.target_duration_seconds,
            "language": job.language,
            "pattern_definition": compiled.model_dump(mode="json"),
            "viral_replication_job_id": str(job.id),
            "viral_replication_contract_digest": contract.content_digest,
        }
        gen = ScriptGenerationRecord(
            id=uuid4(),
            snapshot_id=job.snapshot_id,
            selected_fact_ids=[str(f.id) for f in selected_facts],
            excluded_fact_ids=[str(f.id) for f in excluded_facts],
            configuration=config,
            pattern_key=compiled.key,
            pattern_version=compiled.version,
            provider="deterministic-viral-adapt",
            model="pattern-adapter-v1",
            prompt_contract_version="vr-adapt-v1",
            input_digest=canonical_digest(
                {
                    "contract_digest": contract.content_digest,
                    "selected_fact_ids": [str(f.id) for f in selected_facts],
                }
            ),
            created_at=now,
        )
        self._session.add(gen)
        await self._session.flush()

        ver = ScriptVersionRecord(
            id=uuid4(),
            generation_id=gen.id,
            parent_version_id=None,
            draft=draft.model_dump(mode="json"),
            validation_report=report.model_dump(mode="json"),
            canonical_version="strict_v2",
            created_at=now,
        )
        self._session.add(ver)
        await self._session.flush()

        try:
            stored_sb = await StoryboardReviewService(self._session).create(
                script_id=gen.id,
                version_id=ver.id,
                operation_key=f"vr:adapt:{job.id}",
            )
        except (StoryboardNotReadyError, StoryboardIdempotencyConflictError) as exc:
            err_code = (
                "STORYBOARD_NOT_READY"
                if isinstance(exc, StoryboardNotReadyError)
                else "STORYBOARD_CONFLICT"
            )
            await ledger.release(
                reservation_id=res_id,
                outcome="released",
                reason_code=err_code,
            )
            job.status = "failed"
            job.error_code = err_code
            job.error_detail = f"Storyboard creation failed: {type(exc).__name__}"
            job.updated_at = now
            await self._session.flush()
            return "failed"

        job.originality_report = orig_result.to_dict()
        job.script_generation_id = gen.id
        job.script_version_id = ver.id
        job.storyboard_version_id = stored_sb.record.id
        job.status = "adapted"
        job.error_code = None
        job.error_detail = None
        job.updated_at = now
        await self._session.flush()

        await ledger.settle(
            reservation_id=res_id,
            actual_units={"stage": "adapt"},
            outcome="succeeded",
        )
        return "adapted"
