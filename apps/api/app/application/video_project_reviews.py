import hashlib
import json
import os
import re
import tempfile
import zipfile
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.repositories import ProductRepository
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.db.video_shot_repository import VideoShotRepository
from app.adapters.storage.tenant_paths import (
    resolve_within_subdir,
    validate_project_storage_path,
)
from app.application.media_assets import MediaAssetService
from app.application.video_project_executor import target_video_duration
from app.domain.common.safe_projection import assert_safe_projection_value
from app.domain.governance.signoff import assert_two_way_separation
from app.domain.products.entities import FactStatus
from app.domain.video.projects import FactBindingMode, VideoProject, VideoProjectStep
from app.domain.video.review import (
    ReviewCheck,
    ReviewFacts,
    ReviewThresholds,
    evaluate_review,
)
from app.domain.video.scenes import SceneKey
from app.ports.media_review import MediaContactSheet
from app.ports.object_store import ObjectStore

_HUMAN_REVIEW_EVENT = "video.project.human_reviewed"
_URL_PATTERN = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_ABS_PATH_PATTERN = re.compile(r"(/(?:Users|private|tmp|var|home)/\S+|[A-Za-z]:[\\/]\S+)")
_REDACTED_MEDIA_REF = "<redacted-media>"
_REDACTED_URL = "[redacted-url]"
_REDACTED_PATH = "[redacted-path]"

REVIEW_BUNDLE_PROJECT_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "scene_key",
        "title",
        "status",
        "product_id",
        "fact_snapshot_id",
        "fact_binding_mode",
        "selected_fact_ids",
        "excluded_fact_ids",
        "brief",
        "steps",
    }
)
REVIEW_BUNDLE_BRIEF_KEYS: frozenset[str] = frozenset(
    {
        "product_name",
        "selling_points",
        "usage_scene",
        "tone",
        "brand_package",
        "campaign_theme",
        "key_message",
        "target_audience",
        "product_to_feature",
        "influencer_name",
        "cta_text",
        "brand_name",
        "product_sku",
        "model_identity",
        "scene",
        "story_direction",
        "prompt",
        "duration_seconds",
        "resolution",
        "aspect_ratio",
        "width",
        "height",
        "fps",
        "language",
        "image_count",
        "image_size",
        "tts_format",
        "tts_speed",
        "motion_reference_ref",
        "product_ref",
        "reference_image_refs",
        "reused_asset_refs",
    }
)
REVIEW_BUNDLE_BRAND_PACKAGE_KEYS: frozenset[str] = frozenset(
    {"name", "tone", "tagline", "positioning", "visual_style", "logo_ref"}
)
REVIEW_BUNDLE_STEP_KEYS: frozenset[str] = frozenset(
    {
        "key",
        "label",
        "gate_after",
        "status",
        "output",
        "error_code",
        "started_at",
        "finished_at",
    }
)
REVIEW_BUNDLE_STEP_OUTPUT_KEYS: frozenset[str] = frozenset(
    {
        "step",
        "provider",
        "model",
        "gate_decision",
        "gate_rationale",
        "skipped",
        "reason",
        "data",
        "fact_gate",
    }
)
REVIEW_BUNDLE_FACT_EVIDENCE_KEYS: frozenset[str] = frozenset(
    {"kind", "locator", "excerpt"}
)
REVIEW_BUNDLE_FACT_CLAIM_KEYS: frozenset[str] = frozenset(
    {
        "claim_index",
        "stage",
        "step_key",
        "location",
        "claim_text",
        "fact_id",
        "fact_snapshot_id",
        "fact_claim_type",
        "fact_status",
        "evidence",
    }
)
REVIEW_BUNDLE_FACT_TRACEABILITY_KEYS: frozenset[str] = frozenset(
    {
        "binding_mode",
        "product_id",
        "fact_snapshot_id",
        "snapshot_digest",
        "selected_fact_ids",
        "excluded_fact_ids",
        "all_bound_facts_valid",
        "claims",
    }
)
REVIEW_BUNDLE_FACT_GATE_KEYS: frozenset[str] = frozenset(
    {
        "passed",
        "stage",
        "binding_mode",
        "product_id",
        "fact_snapshot_id",
        "confirm_path",
        "claims",
        "findings",
    }
)
REVIEW_BUNDLE_FACT_FINDING_KEYS: frozenset[str] = frozenset(
    {
        "stage",
        "path",
        "rule_id",
        "message",
        "offending_text",
        "missing_fact_id",
        "missing_fact_claim",
        "missing_fact_status",
        "confirm_path",
    }
)
REVIEW_BUNDLE_STEP_DATA_KEYS: frozenset[str] = frozenset(
    {
        "artifact_ref",
        "subtitle_ref",
        "media_ref",
        "sha256",
        "duration_seconds",
        "width",
        "height",
        "has_audio",
        "voiceover_duration_seconds",
        "video_duration_seconds",
        "audio_truncated",
        "has_subtitles",
        "subtitle_cue_count",
        "size",
        "quality",
        "images",
    }
)
REVIEW_BUNDLE_QUALITY_KEYS: frozenset[str] = frozenset(
    {
        "available",
        "mean_volume_db",
        "max_volume_db",
        "silence_seconds",
        "black_seconds",
        "has_audio",
        "error_code",
    }
)
REVIEW_BUNDLE_IMAGE_KEYS: frozenset[str] = frozenset(
    {"media_ref", "sha256", "width", "height"}
)
REVIEW_BUNDLE_RECEIPT_KEYS: frozenset[str] = frozenset(
    {
        "step",
        "operation",
        "provider",
        "model",
        "status",
        "units",
        "resumed",
        "sha256",
        "media_ref",
        "media_refs",
        "estimated_cost",
        "cost_basis",
        "error_code",
    }
)
REVIEW_BUNDLE_RECEIPT_UNIT_KEYS: frozenset[str] = frozenset(
    {"images", "seconds", "characters"}
)
REVIEW_BUNDLE_REVIEW_KEYS: frozenset[str] = frozenset(
    {
        "project_id",
        "scene_key",
        "verdict",
        "checks",
        "facts",
        "human_review",
        "artifact_present",
        "subtitle_present",
        "fact_snapshot_id",
        "fact_binding_mode",
        "fact_traceability",
        "created_at",
    }
)
REVIEW_BUNDLE_HUMAN_REVIEW_KEYS: frozenset[str] = frozenset(
    {"reviewer", "decision", "notes", "technical_verdict"}
)

_BRIEF_SCALAR_KEYS: frozenset[str] = frozenset(
    {
        "product_name",
        "usage_scene",
        "tone",
        "campaign_theme",
        "key_message",
        "target_audience",
        "product_to_feature",
        "influencer_name",
        "cta_text",
        "brand_name",
        "product_sku",
        "model_identity",
        "scene",
        "story_direction",
        "prompt",
        "duration_seconds",
        "resolution",
        "aspect_ratio",
        "width",
        "height",
        "fps",
        "language",
        "image_count",
        "image_size",
        "tts_format",
        "tts_speed",
    }
)
_BRAND_TEXT_KEYS: frozenset[str] = frozenset(
    {"name", "tone", "tagline", "positioning", "visual_style"}
)
_STEP_OUTPUT_TEXT_KEYS: frozenset[str] = frozenset(
    {"step", "provider", "model", "gate_decision", "gate_rationale", "reason"}
)
_STEP_DATA_SCALAR_KEYS: frozenset[str] = frozenset(
    {
        "sha256",
        "duration_seconds",
        "width",
        "height",
        "has_audio",
        "voiceover_duration_seconds",
        "video_duration_seconds",
        "audio_truncated",
        "has_subtitles",
        "subtitle_cue_count",
        "size",
    }
)
_RECEIPT_SCALAR_KEYS: frozenset[str] = frozenset(
    {
        "step",
        "operation",
        "provider",
        "model",
        "status",
        "resumed",
        "sha256",
        "estimated_cost",
        "cost_basis",
        "error_code",
    }
)
_OS_ROOT_PREFIXES: tuple[str, ...] = ("Users/", "private/", "tmp/", "var/", "home/")


class VideoProjectReviewNotFound(Exception):
    code = "VIDEO_PROJECT_NOT_FOUND"


class ReviewGateBlocked(Exception):
    code = "REVIEW_GATE_BLOCKED"


class ReviewBundleUnavailable(Exception):
    code = "REVIEW_BUNDLE_UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class VideoProjectReview:
    project_id: UUID
    scene_key: str
    verdict: str
    checks: tuple[ReviewCheck, ...]
    facts: ReviewFacts
    human_review: dict[str, Any] | None
    receipts: tuple[dict[str, Any], ...]
    artifact_present: bool
    subtitle_present: bool
    created_at: datetime
    fact_snapshot_id: UUID | None = None
    fact_binding_mode: str = "legacy_unbound"
    fact_traceability: dict[str, Any] | None = None


class VideoProjectReviewService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        output_root: Path,
        thresholds: ReviewThresholds,
        contact_sheet: MediaContactSheet,
        object_store: ObjectStore | None = None,
    ) -> None:
        self._session = session
        self._repository = VideoProjectRepository(session)
        self._output_root = output_root.resolve()
        self._thresholds = thresholds
        self._contact_sheet = contact_sheet
        self._object_store = object_store

    async def _resolve_path(
        self,
        storage_path: object,
        *,
        project_id: UUID,
    ) -> Path | None:
        if not isinstance(storage_path, str) or not storage_path:
            return None
        tenant_id = resolve_session_tenant(self._session)
        safe_rel = validate_project_storage_path(
            storage_path,
            tenant_id=tenant_id,
            project_id=project_id,
        )
        if safe_rel is None:
            return None
        expected_subdir = (
            f"tenants/{tenant_id}/{project_id}"
            if safe_rel.startswith("tenants/")
            else f"{project_id}"
        )
        local = _resolve(safe_rel, self._output_root)
        if local is not None:
            return resolve_within_subdir(self._output_root, expected_subdir, local)
        if self._object_store is not None:
            materialized = await self._object_store.materialize(safe_rel)
            if materialized is not None:
                return resolve_within_subdir(
                    self._output_root, expected_subdir, materialized
                )
        return None

    async def get(self, project_id: UUID) -> VideoProjectReview:
        project = await self._repository.get(project_id)
        if project is None:
            raise VideoProjectReviewNotFound("The video project does not exist.")
        receipts = await self._repository.list_provider_events(project_id)
        receipt_payloads = tuple(
            _project_receipt(record.payload) for record in receipts
        )
        review_events = await self._repository.list_events(
            project_id,
            event_types=(_HUMAN_REVIEW_EVENT,),
            limit=1,
        )
        human_review = (
            _project_human_review(review_events[-1].payload) if review_events else None
        )
        data = _assemble_data(project)
        artifact = await self._resolve_path(data.get("storage_path"), project_id=project_id)
        subtitle = await self._resolve_path(data.get("subtitle_path"), project_id=project_id)
        artifact_present = artifact is not None
        artifact_sha256_matches = False
        if artifact is not None:
            recorded = data.get("sha256")
            artifact_sha256_matches = isinstance(recorded, str) and _sha256(artifact) == recorded
        quality = data.get("quality")
        quality = quality if isinstance(quality, dict) else {}
        traceability = await _build_fact_traceability(self._session, project)
        duration = _number(data.get("duration_seconds"))
        shots = (
            await VideoShotRepository(self._session).list_shots(project_id)
            if callable(getattr(self._session, "scalars", None))
            else []
        )
        raw_black_intervals = quality.get("black_intervals")
        black_intervals = (
            tuple(
                (float(pair[0]), float(pair[1]))
                for pair in raw_black_intervals
                if isinstance(pair, (list, tuple)) and len(pair) == 2
            )
            if isinstance(raw_black_intervals, list)
            else ()
        )
        raw_fade_windows = data.get("fade_transition_windows")
        fade_windows = (
            tuple(
                (float(pair[0]), float(pair[1]))
                for pair in raw_fade_windows
                if isinstance(pair, (list, tuple)) and len(pair) == 2
            )
            if isinstance(raw_fade_windows, list)
            else ()
        )
        # B9 conditional checks: ONLY enabled when project actually uses avatar/dubbing/lip-sync.
        brief = project.brief if isinstance(project.brief, dict) else {}
        has_b9_avatar_or_voice = any(
            s.shot_kind.value != "standard_gen"
            or s.avatar_asset_id is not None
            or s.voice_asset_id is not None
            for s in shots
        )
        has_lip_sync = any(bool(s.lip_sync_enabled) for s in shots)
        is_multilingual_dub = brief.get("derivation_kind") == "multilingual_dub" or any(
            s.locale != "zh-CN" for s in shots
        )
        lip_sync_av_delta: float | None = None
        lip_sync_overlap: float | None = None
        lip_sync_offset: float | None = None
        if has_lip_sync:
            vo_dur = _number(data.get("voiceover_duration_seconds"))
            if duration is not None and vo_dur is not None:
                lip_sync_av_delta = round(abs(duration - vo_dur), 3)
            raw_ls = data.get("lip_sync_metrics")
            if isinstance(raw_ls, dict):
                lip_sync_overlap = _number(raw_ls.get("transcript_overlap"))
                lip_sync_offset = _number(raw_ls.get("timing_offset_seconds"))
                if _number(raw_ls.get("av_delta_seconds")) is not None:
                    lip_sync_av_delta = _number(raw_ls.get("av_delta_seconds"))
            else:
                lip_sync_overlap = 1.0 if data.get("has_subtitles") is True else 0.0
                lip_sync_offset = 0.0 if lip_sync_av_delta is not None else None

        translation_fact_valid: bool | None = None
        translation_unconfirmed_count = 0
        if is_multilingual_dub and project.fact_binding_mode.value == "bound" and project.fact_snapshot_id is not None:
            from app.adapters.db.repositories import ProductRepository
            from app.application.multilingual_dubbing import MultilingualDubbingService

            target_loc = str(brief.get("language") or "en-US")
            all_facts = await ProductRepository(self._session).list_facts(project.fact_snapshot_id)
            sel_set = set(project.selected_fact_ids)
            sel_facts = [f for f in all_facts if f.id in sel_set]
            if sel_facts:
                confirmed_map = await MultilingualDubbingService(
                    self._session, tenant_id=resolve_session_tenant(self._session)
                ).get_confirmed_translations_map(
                    snapshot_id=project.fact_snapshot_id,
                    facts=sel_facts,
                    locale=target_loc,
                )
                translation_unconfirmed_count = sum(1 for f in sel_facts if f.id not in confirmed_map)
                translation_fact_valid = translation_unconfirmed_count == 0

        talent_rights_valid: bool | None = None
        talent_rights_invalid_count = 0
        if has_b9_avatar_or_voice:
            from app.application.talent_rights import TalentRightsService
            from app.domain.video.avatar_rights import (
                TalentLicenseError,
                evaluate_talent_rights,
            )

            rights_svc = TalentRightsService(
                self._session, tenant_id=resolve_session_tenant(self._session)
            )
            for s in shots:
                if s.avatar_asset_id is not None or s.shot_kind.value != "standard_gen":
                    try:
                        asset = (
                            await rights_svc.get_asset(
                                s.avatar_asset_id,
                                owner_scope="tenant" if s.avatar_owner_scope == "tenant" else "platform",
                            )
                            if s.avatar_asset_id is not None
                            else None
                        )
                        evaluate_talent_rights(
                            asset,
                            expected_subject_type="avatar_likeness",
                            target_region=s.target_region or brief.get("target_region"),
                            locale=s.locale or "zh-CN",
                            shot_kind=s.shot_kind.value,
                        )
                    except (TalentLicenseError, ValueError):
                        talent_rights_invalid_count += 1
                if s.voice_asset_id is not None:
                    try:
                        v_asset = await rights_svc.get_asset(
                            s.voice_asset_id,
                            owner_scope="tenant" if s.voice_owner_scope == "tenant" else "platform",
                        )
                        evaluate_talent_rights(
                            v_asset,
                            expected_subject_type="voice",
                            target_region=s.target_region or brief.get("target_region"),
                            locale=s.locale or "zh-CN",
                            shot_kind=s.shot_kind.value,
                        )
                    except (TalentLicenseError, ValueError):
                        talent_rights_invalid_count += 1
            talent_rights_valid = talent_rights_invalid_count == 0

        facts = ReviewFacts(
            target_duration_seconds=float(
                project.target_duration_seconds or target_video_duration(project)
            ),
            duration_seconds=duration,
            has_audio=_boolean(data.get("has_audio")),
            has_subtitles=data.get("has_subtitles") is True,
            subtitle_cue_count=_integer(data.get("subtitle_cue_count")) or 0,
            audio_truncated=data.get("audio_truncated") is True,
            quality_available=quality.get("available") is True,
            mean_volume_db=_number(quality.get("mean_volume_db")),
            max_volume_db=_number(quality.get("max_volume_db")),
            silence_seconds=_number(quality.get("silence_seconds")),
            black_seconds=_number(quality.get("black_seconds")),
            failed_steps=sum(1 for step in project.steps if step.status.value == "failed"),
            receipt_count=len(receipt_payloads),
            receipts_redacted=all(
                "task_id" not in payload and "input_digest" not in payload
                for payload in receipt_payloads
            ),
            artifact_present=artifact_present,
            artifact_sha256_matches=artifact_sha256_matches,
            fact_binding_mode=project.fact_binding_mode.value,
            fact_traceability_valid=traceability["all_bound_facts_valid"],
            fact_claim_count=len(traceability["claims"]),
            shot_count=len(shots),
            failed_shots=sum(1 for s in shots if s.status.value == "failed"),
            reconciling_shots=sum(1 for s in shots if s.status.value == "reconciling"),
            assembly_stale=bool(project.assembly_stale),
            has_music=data.get("has_music") is True,
            voiceover_duration_seconds=_number(data.get("voiceover_duration_seconds")),
            has_voiceover_text=any(bool(s.voiceover_text.strip()) for s in shots)
            or bool(str(project.brief.get("voiceover") or "").strip()),
            black_intervals=black_intervals,
            fade_transition_windows=fade_windows,
            lip_sync_checked=has_lip_sync,
            lip_sync_av_delta_seconds=lip_sync_av_delta,
            lip_sync_transcript_overlap=lip_sync_overlap,
            lip_sync_timing_offset_seconds=lip_sync_offset,
            translation_fact_checked=is_multilingual_dub and translation_fact_valid is not None,
            translation_fact_valid=translation_fact_valid,
            translation_unconfirmed_count=translation_unconfirmed_count,
            talent_rights_checked=has_b9_avatar_or_voice,
            talent_rights_valid=talent_rights_valid,
            talent_rights_invalid_count=talent_rights_invalid_count,
        )
        evaluation = evaluate_review(
            facts,
            self._thresholds,
            allow_silent=project.scene is SceneKey.FAST_MODE,
        )
        return VideoProjectReview(
            project_id=project.id,
            scene_key=project.scene.value,
            verdict=evaluation.verdict,
            checks=evaluation.checks,
            facts=facts,
            human_review=human_review,
            receipts=receipt_payloads,
            artifact_present=artifact_present,
            subtitle_present=subtitle is not None,
            created_at=datetime.now(UTC),
            fact_snapshot_id=project.fact_snapshot_id,
            fact_binding_mode=project.fact_binding_mode.value,
            fact_traceability=traceability,
        )

    async def record_human_review(
        self,
        project_id: UUID,
        *,
        reviewer: str,
        decision: str,
        notes: str | None,
    ) -> VideoProjectReview:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectReviewNotFound("The video project does not exist.")
        review = await self.get(project_id)
        if project.created_by_user_id is not None:
            assert_two_way_separation(
                producer=project.created_by_user_id,
                reviewer=reviewer.strip(),
            )
        if decision == "pass" and review.verdict == "fail":
            raise ReviewGateBlocked(
                "The technical review gate has failures; record revise or reject."
            )
        # B4 / Q2: technical review failure waives seller-side settled charges (with daily cap).
        if review.verdict == "fail" and project.sell_price_card_version:
            from app.application.points_ledger import PointsLedgerService

            await PointsLedgerService(
                self._session,
                sell_price_card_version=project.sell_price_card_version,
            ).waive_unqualified_project_charges(
                project_id,
                reason_code="WAIVER_TECH_REVIEW_FAILED",
            )
        await self._repository.append_event(
            project_id,
            _HUMAN_REVIEW_EVENT,
            {
                "reviewer": reviewer.strip(),
                "decision": decision,
                "notes": (notes or "").strip(),
                "technical_verdict": review.verdict,
            },
        )
        await MediaAssetService(self._session).sync_project_human_review(
            project_id,
            technical_verdict=review.verdict,
            human_review_decision=decision,
            reviewer=reviewer.strip(),
        )
        return await self.get(project_id)

    async def bundle(self, project_id: UUID) -> Path:
        project = await self._repository.get_for_update(project_id)
        if project is None:
            raise VideoProjectReviewNotFound("The video project does not exist.")
        review = await self.get(project_id)
        data = _assemble_data(project)
        artifact = await self._resolve_path(data.get("storage_path"), project_id=project_id)
        if artifact is None:
            raise ReviewBundleUnavailable("The assembled artifact is unavailable.")
        subtitle = await self._resolve_path(data.get("subtitle_path"), project_id=project_id)
        artifact_digest = _sha256(artifact)
        cached_contact = artifact.parent / f".contact-sheet-{artifact_digest[:16]}.jpg"
        review_payload = _review_payload(review)
        receipts_payload = [_project_receipt(item) for item in review.receipts]
        project_payload = _project_review_bundle_project(
            project,
            subtitle_included=subtitle is not None,
        )
        captions_text = (
            _redact_urls_in_text(subtitle.read_text(encoding="utf-8", errors="replace"))
            if subtitle is not None
            else None
        )
        assert_safe_projection_value(
            review_payload,
            message="review.json contains a sensitive value",
        )
        assert_safe_projection_value(
            receipts_payload,
            message="receipts.json contains a sensitive value",
        )
        assert_safe_projection_value(
            project_payload,
            message="project.json contains a sensitive value",
        )
        if captions_text is not None:
            assert_safe_projection_value(
                captions_text,
                message="captions.srt contains a sensitive value",
            )
        with tempfile.TemporaryDirectory(prefix=".review-") as work_dir:
            if cached_contact.is_file() and cached_contact.stat().st_size > 0:
                contact = cached_contact
            else:
                generated = await self._contact_sheet.create(
                    artifact,
                    Path(work_dir) / "contact-sheet.jpg",
                )
                temp_cache = artifact.parent / f".contact-sheet-{os.getpid()}-{id(generated)}.tmp"
                try:
                    temp_cache.write_bytes(generated.read_bytes())
                    temp_cache.replace(cached_contact)
                    contact = cached_contact
                except OSError:
                    with suppress(OSError):
                        temp_cache.unlink(missing_ok=True)
                    contact = generated
            descriptor, zip_path = tempfile.mkstemp(
                prefix=f"review-{project_id}-",
                suffix=".zip",
            )
            fd_open = True
            try:
                os.close(descriptor)
                fd_open = False
                with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
                    archive.write(artifact, "final.mp4")
                    if captions_text is not None:
                        archive.writestr("captions.srt", captions_text)
                    archive.write(contact, "contact-sheet.jpg")
                    archive.writestr(
                        "review.json",
                        json.dumps(review_payload, ensure_ascii=False, indent=2),
                    )
                    archive.writestr(
                        "receipts.json",
                        json.dumps(receipts_payload, ensure_ascii=False, indent=2),
                    )
                    archive.writestr(
                        "project.json",
                        json.dumps(project_payload, ensure_ascii=False, indent=2),
                    )
                return Path(zip_path)
            except BaseException:
                if fd_open:
                    with suppress(OSError):
                        os.close(descriptor)
                with suppress(FileNotFoundError, OSError):
                    os.unlink(zip_path)
                raise


def _redact_urls_in_text(text: str) -> str:
    redacted = _URL_PATTERN.sub(_REDACTED_URL, text)
    return _ABS_PATH_PATTERN.sub(_REDACTED_PATH, redacted)


def _sanitize_scalar(value: object) -> str | int | float | bool | None:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _redact_urls_in_text(value)
    return None


def _safe_media_ref(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    lowered = stripped.casefold()
    if lowered.startswith(("http://", "https://")):
        name = PurePosixPath(urlsplit(stripped).path).name
        return name if name and name not in {".", ".."} else _REDACTED_MEDIA_REF
    path_only = urlsplit(stripped).path
    normalized = path_only.lstrip("/")
    if not normalized:
        return _REDACTED_MEDIA_REF
    is_os_abs = (
        path_only.startswith("/")
        or normalized.startswith(_OS_ROOT_PREFIXES)
        or (len(normalized) >= 2 and normalized[1] == ":" and normalized[0].isalpha())
    )
    if is_os_abs or ".." in PurePosixPath(normalized).parts:
        name = PurePosixPath(normalized).name
        return name if name and name not in {".", ".."} else _REDACTED_MEDIA_REF
    return normalized


def _project_brand_package(value: object) -> str | dict[str, Any] | None:
    if isinstance(value, str):
        return _redact_urls_in_text(value)
    if not isinstance(value, Mapping):
        return None
    projected: dict[str, Any] = {}
    for key in sorted(_BRAND_TEXT_KEYS):
        if key in value:
            sanitized = _sanitize_scalar(value[key])
            if sanitized is not None:
                projected[key] = sanitized
    if "logo_ref" in value:
        logo_ref = _safe_media_ref(value["logo_ref"])
        if logo_ref is not None:
            projected["logo_ref"] = logo_ref
    elif "logo_url" in value:
        logo_ref = _safe_media_ref(value["logo_url"])
        if logo_ref is not None:
            projected["logo_ref"] = logo_ref
    return projected


def _project_brief(brief: Mapping[str, Any]) -> dict[str, Any]:
    projected: dict[str, Any] = {}
    for key in sorted(_BRIEF_SCALAR_KEYS):
        if key in brief:
            sanitized = _sanitize_scalar(brief[key])
            if sanitized is not None:
                projected[key] = sanitized
    selling_points = brief.get("selling_points")
    if isinstance(selling_points, list):
        projected["selling_points"] = [
            _redact_urls_in_text(item) for item in selling_points if isinstance(item, str)
        ]
    if "brand_package" in brief:
        brand = _project_brand_package(brief["brand_package"])
        if brand is not None:
            projected["brand_package"] = brand
    motion_ref = _safe_media_ref(
        brief.get("motion_reference_ref")
        or brief.get("motion_reference_object_key")
        or brief.get("motion_video_url")
    )
    if motion_ref is not None:
        projected["motion_reference_ref"] = motion_ref
    product_ref = _safe_media_ref(brief.get("product_ref") or brief.get("product_url"))
    if product_ref is not None:
        projected["product_ref"] = product_ref
    image_refs: list[str] = []
    raw_refs = brief.get("reference_image_refs")
    if isinstance(raw_refs, list):
        for item in raw_refs:
            ref = _safe_media_ref(item)
            if ref is not None:
                image_refs.append(ref)
    raw_images = brief.get("reference_images")
    if isinstance(raw_images, list):
        for item in raw_images:
            ref = _safe_media_ref(item)
            if ref is not None:
                image_refs.append(ref)
    for key in ("reference_image_url", "product_image_url", "source_image_url"):
        ref = _safe_media_ref(brief.get(key))
        if ref is not None:
            image_refs.append(ref)
    if image_refs:
        projected["reference_image_refs"] = image_refs
    reused = brief.get("reused_assets")
    if isinstance(reused, list):
        reused_refs: list[dict[str, Any]] = []
        for item in reused:
            if not isinstance(item, Mapping):
                continue
            ref_entry: dict[str, Any] = {}
            for field in (
                "asset_id",
                "role",
                "asset_kind",
                "source_project_id",
                "source_product_id",
                "source_fact_snapshot_id",
                "sha256",
            ):
                if field in item:
                    sanitized = _sanitize_scalar(item[field])
                    if sanitized is not None:
                        ref_entry[field] = sanitized
            if ref_entry:
                reused_refs.append(ref_entry)
        if reused_refs:
            projected["reused_asset_refs"] = reused_refs
    return projected


def _project_quality(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    projected: dict[str, Any] = {}
    for key in sorted(REVIEW_BUNDLE_QUALITY_KEYS):
        if key in raw:
            projected[key] = _sanitize_scalar(raw[key])
    return projected


def _project_step_images(raw: object) -> list[dict[str, Any]] | None:
    if not isinstance(raw, list):
        return None
    projected: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        entry: dict[str, Any] = {}
        media_ref = _safe_media_ref(item.get("media_ref") or item.get("storage_path"))
        if media_ref is not None:
            entry["media_ref"] = media_ref
        for key in ("sha256", "width", "height"):
            if key in item:
                entry[key] = _sanitize_scalar(item[key])
        if entry:
            projected.append(entry)
    return projected


def _project_step_data(
    step: VideoProjectStep,
    raw: object,
    *,
    subtitle_included: bool,
) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    projected: dict[str, Any] = {}
    for key in sorted(_STEP_DATA_SCALAR_KEYS):
        if key in raw:
            projected[key] = _sanitize_scalar(raw[key])
    if step.key.value == "assemble_final":
        projected["artifact_ref"] = "final.mp4"
        projected["subtitle_ref"] = "captions.srt" if subtitle_included else None
        if "media_ref" in raw:
            media_ref = _safe_media_ref(raw["media_ref"])
            if media_ref is not None:
                projected["media_ref"] = media_ref
    else:
        media_ref = _safe_media_ref(raw.get("media_ref") or raw.get("storage_path"))
        if media_ref is not None:
            projected["media_ref"] = media_ref
    if "quality" in raw:
        quality = _project_quality(raw["quality"])
        if quality is not None:
            projected["quality"] = quality
    if "images" in raw:
        images = _project_step_images(raw["images"])
        if images is not None:
            projected["images"] = images
    return projected


def _project_step_output(
    step: VideoProjectStep,
    *,
    subtitle_included: bool,
) -> dict[str, Any] | None:
    raw = step.output
    if not isinstance(raw, Mapping):
        return None
    projected: dict[str, Any] = {}
    for key in sorted(_STEP_OUTPUT_TEXT_KEYS):
        if key in raw:
            sanitized = _sanitize_scalar(raw[key])
            if sanitized is not None:
                projected[key] = sanitized
    if "skipped" in raw and isinstance(raw["skipped"], bool):
        projected["skipped"] = raw["skipped"]
    if "data" in raw:
        data = _project_step_data(step, raw["data"], subtitle_included=subtitle_included)
        if data is not None:
            projected["data"] = data
    if "fact_gate" in raw:
        gate = _project_fact_gate(raw["fact_gate"])
        if gate is not None:
            projected["fact_gate"] = gate
    return projected


def _project_step(
    step: VideoProjectStep,
    *,
    subtitle_included: bool,
) -> dict[str, Any]:
    return {
        "key": step.key.value,
        "label": _redact_urls_in_text(step.label),
        "gate_after": step.gate_after.value if step.gate_after else None,
        "status": step.status.value,
        "output": _project_step_output(step, subtitle_included=subtitle_included),
        "error_code": _sanitize_scalar(step.error_code),
        "started_at": step.started_at.isoformat() if step.started_at else None,
        "finished_at": step.finished_at.isoformat() if step.finished_at else None,
    }


def _project_receipt(payload: Mapping[str, Any]) -> dict[str, Any]:
    projected: dict[str, Any] = {}
    for key in sorted(_RECEIPT_SCALAR_KEYS):
        if key in payload:
            projected[key] = _sanitize_scalar(payload[key])
    units = payload.get("units")
    if isinstance(units, Mapping):
        projected_units = {
            key: _sanitize_scalar(units[key])
            for key in sorted(REVIEW_BUNDLE_RECEIPT_UNIT_KEYS)
            if key in units
        }
        if projected_units:
            projected["units"] = projected_units
    media_ref = _safe_media_ref(payload.get("media_ref") or payload.get("storage_path"))
    if media_ref is not None:
        projected["media_ref"] = media_ref
    raw_refs = payload.get("media_refs")
    raw_paths = payload.get("storage_paths")
    source_list = raw_refs if isinstance(raw_refs, list) else raw_paths
    if isinstance(source_list, list):
        media_refs = [
            ref for item in source_list if (ref := _safe_media_ref(item)) is not None
        ]
        if media_refs:
            projected["media_refs"] = media_refs
    return projected


def _project_human_review(
    human_review: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if not isinstance(human_review, Mapping):
        return None
    return {
        "reviewer": _sanitize_scalar(human_review.get("reviewer")),
        "decision": _sanitize_scalar(human_review.get("decision")),
        "notes": _sanitize_scalar(human_review.get("notes")),
        "technical_verdict": _sanitize_scalar(human_review.get("technical_verdict")),
    }


def _project_fact_claim(raw: Mapping[str, Any], *, index: int) -> dict[str, Any]:
    raw_evidence = raw.get("evidence")
    evidence: dict[str, Any] = {}
    if isinstance(raw_evidence, Mapping):
        for key in ("kind", "locator", "excerpt"):
            if key in raw_evidence:
                evidence[key] = _sanitize_scalar(raw_evidence[key])
    return {
        "claim_index": _integer(raw.get("claim_index"))
        if raw.get("claim_index") is not None
        else index,
        "stage": _sanitize_scalar(raw.get("stage")),
        "step_key": _sanitize_scalar(raw.get("step_key")),
        "location": _sanitize_scalar(raw.get("location")),
        "claim_text": _sanitize_scalar(raw.get("claim_text")),
        "fact_id": _sanitize_scalar(raw.get("fact_id")),
        "fact_snapshot_id": _sanitize_scalar(raw.get("fact_snapshot_id")),
        "fact_claim_type": _sanitize_scalar(raw.get("fact_claim_type")),
        "fact_status": _sanitize_scalar(raw.get("fact_status")),
        "evidence": evidence,
    }


def _project_fact_finding(raw: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "stage": _sanitize_scalar(raw.get("stage")),
        "path": _sanitize_scalar(raw.get("path")),
        "rule_id": _sanitize_scalar(raw.get("rule_id")),
        "message": _sanitize_scalar(raw.get("message")),
        "offending_text": _sanitize_scalar(raw.get("offending_text")),
        "missing_fact_id": _sanitize_scalar(raw.get("missing_fact_id")),
        "missing_fact_claim": _sanitize_scalar(raw.get("missing_fact_claim")),
        "missing_fact_status": _sanitize_scalar(raw.get("missing_fact_status")),
        "confirm_path": _sanitize_scalar(raw.get("confirm_path")),
    }


def _project_fact_gate(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    raw_claims = raw.get("claims")
    claims = [
        _project_fact_claim(item, index=idx)
        for idx, item in enumerate(raw_claims if isinstance(raw_claims, list) else [])
        if isinstance(item, Mapping)
    ]
    raw_findings = raw.get("findings")
    findings = [
        _project_fact_finding(item)
        for item in (raw_findings if isinstance(raw_findings, list) else [])
        if isinstance(item, Mapping)
    ]
    return {
        "passed": _boolean(raw.get("passed")),
        "stage": _sanitize_scalar(raw.get("stage")),
        "binding_mode": _sanitize_scalar(raw.get("binding_mode")),
        "product_id": _sanitize_scalar(raw.get("product_id")),
        "fact_snapshot_id": _sanitize_scalar(raw.get("fact_snapshot_id")),
        "confirm_path": _sanitize_scalar(raw.get("confirm_path")),
        "claims": claims,
        "findings": findings,
    }


def _project_fact_traceability(
    raw: Mapping[str, Any] | None,
    *,
    binding_mode: str,
    product_id: UUID | None = None,
    fact_snapshot_id: UUID | None = None,
    selected_fact_ids: tuple[UUID, ...] = (),
    excluded_fact_ids: tuple[UUID, ...] = (),
) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        return {
            "binding_mode": binding_mode,
            "product_id": str(product_id) if product_id is not None else None,
            "fact_snapshot_id": str(fact_snapshot_id) if fact_snapshot_id is not None else None,
            "snapshot_digest": None,
            "selected_fact_ids": [str(item) for item in selected_fact_ids],
            "excluded_fact_ids": [str(item) for item in excluded_fact_ids],
            "all_bound_facts_valid": None,
            "claims": [],
        }
    raw_claims = raw.get("claims")
    claims = [
        _project_fact_claim(item, index=idx)
        for idx, item in enumerate(raw_claims if isinstance(raw_claims, list) else [])
        if isinstance(item, Mapping)
    ]
    selected = raw.get("selected_fact_ids")
    excluded = raw.get("excluded_fact_ids")
    return {
        "binding_mode": _sanitize_scalar(raw.get("binding_mode")) or binding_mode,
        "product_id": _sanitize_scalar(raw.get("product_id")),
        "fact_snapshot_id": _sanitize_scalar(raw.get("fact_snapshot_id")),
        "snapshot_digest": _sanitize_scalar(raw.get("snapshot_digest")),
        "selected_fact_ids": [
            str(item) for item in (selected if isinstance(selected, list) else [])
        ],
        "excluded_fact_ids": [
            str(item) for item in (excluded if isinstance(excluded, list) else [])
        ],
        "all_bound_facts_valid": _boolean(raw.get("all_bound_facts_valid")),
        "claims": claims,
    }


async def _build_fact_traceability(
    session: AsyncSession,
    project: VideoProject,
) -> dict[str, Any]:
    if project.fact_binding_mode is not FactBindingMode.BOUND:
        return _project_fact_traceability(
            None,
            binding_mode=project.fact_binding_mode.value,
        )
    products = ProductRepository(session)
    snapshot = (
        await products.get_snapshot(project.fact_snapshot_id)
        if project.fact_snapshot_id is not None
        else None
    )
    facts_by_id = (
        await products.get_facts(list(project.selected_fact_ids))
        if project.selected_fact_ids
        else {}
    )
    all_valid = snapshot is not None and all(
        (fact := facts_by_id.get(fid)) is not None
        and fact.snapshot_id == project.fact_snapshot_id
        and fact.status in {FactStatus.CONFIRMED, FactStatus.LOCKED}
        for fid in project.selected_fact_ids
    )
    raw_claims: list[dict[str, Any]] = []
    for step in project.steps:
        output = step.output
        if not isinstance(output, Mapping):
            continue
        gate = output.get("fact_gate")
        if not isinstance(gate, Mapping) or not isinstance(gate.get("claims"), list):
            continue
        for item in gate["claims"]:
            if not isinstance(item, Mapping):
                continue
            entry = dict(item)
            entry["claim_index"] = len(raw_claims)
            raw_claims.append(entry)
    return _project_fact_traceability(
        {
            "binding_mode": project.fact_binding_mode.value,
            "product_id": str(project.product_id) if project.product_id is not None else None,
            "fact_snapshot_id": (
                str(project.fact_snapshot_id) if project.fact_snapshot_id is not None else None
            ),
            "snapshot_digest": snapshot.canonical_digest if snapshot is not None else None,
            "selected_fact_ids": [str(item) for item in project.selected_fact_ids],
            "excluded_fact_ids": [str(item) for item in project.excluded_fact_ids],
            "all_bound_facts_valid": all_valid,
            "claims": raw_claims,
        },
        binding_mode=project.fact_binding_mode.value,
    )


def _project_review_bundle_project(
    project: VideoProject,
    *,
    subtitle_included: bool,
) -> dict[str, Any]:
    return {
        "id": str(project.id),
        "scene_key": project.scene.value,
        "title": _redact_urls_in_text(project.title),
        "status": project.status.value,
        "product_id": str(project.product_id) if project.product_id is not None else None,
        "fact_snapshot_id": (
            str(project.fact_snapshot_id) if project.fact_snapshot_id is not None else None
        ),
        "fact_binding_mode": project.fact_binding_mode.value,
        "selected_fact_ids": [str(item) for item in project.selected_fact_ids],
        "excluded_fact_ids": [str(item) for item in project.excluded_fact_ids],
        "brief": _project_brief(project.brief),
        "steps": [
            _project_step(step, subtitle_included=subtitle_included)
            for step in project.steps
        ],
    }


def _review_payload(review: VideoProjectReview) -> dict[str, Any]:
    return {
        "project_id": str(review.project_id),
        "scene_key": review.scene_key,
        "verdict": review.verdict,
        "checks": [asdict(check) for check in review.checks],
        "facts": asdict(review.facts),
        "human_review": _project_human_review(review.human_review),
        "artifact_present": review.artifact_present,
        "subtitle_present": review.subtitle_present,
        "fact_snapshot_id": (
            str(review.fact_snapshot_id) if review.fact_snapshot_id is not None else None
        ),
        "fact_binding_mode": review.fact_binding_mode,
        "fact_traceability": _project_fact_traceability(
            review.fact_traceability,
            binding_mode=review.fact_binding_mode,
            fact_snapshot_id=review.fact_snapshot_id,
        ),
        "created_at": review.created_at.isoformat(),
    }


def _assemble_data(project: VideoProject) -> dict[str, Any]:
    for step in project.steps:
        if step.key.value != "assemble_final":
            continue
        output = step.output
        if not isinstance(output, dict):
            return {}
        data = output.get("data")
        return data if isinstance(data, dict) else {}
    return {}


def _resolve(storage_path: object, output_root: Path) -> Path | None:
    if not isinstance(storage_path, str) or not storage_path:
        return None
    candidate = (output_root / storage_path).resolve()
    if candidate.is_file() and candidate.is_relative_to(output_root):
        return candidate
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _integer(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _boolean(value: object) -> bool | None:
    return value if isinstance(value, bool) else None
