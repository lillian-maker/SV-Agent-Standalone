"""Immutable delivery envelope minting, streaming integrity check & .sagepack bundler (B5 / AD-7)."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.delivery_envelope_repository import DeliveryEnvelopeRepository
from app.adapters.db.repositories import ProductRepository
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.sagepack import (
    build_sagepack,
    load_signing_credentials_from_settings,
    strict_canonical_json,
)
from app.adapters.storage.tenant_paths import (
    resolve_within_subdir,
    validate_project_storage_path,
)
from app.application.video_project_reviews import (
    VideoProjectReview,
    VideoProjectReviewNotFound,
    VideoProjectReviewService,
    _assemble_data,
    _redact_urls_in_text,
)
from app.domain.common.safe_projection import assert_safe_projection_value
from app.domain.video.context_pointers import project_persisted_context_pointers
from app.domain.video.delivery_envelope import (
    DELIVERY_ENVELOPE_SCHEMA_VER,
    DELIVERY_PRODUCER_ROLE_LABEL,
    DELIVERY_STAGE_ID,
    DeliveryEnvelope,
    build_evidence_refs,
    build_known_unknowns,
    compute_file_sha256_streaming,
    resolve_acceptance_status,
)
from app.domain.video.projects import FactBindingMode, VideoProject
from app.ports.object_store import ObjectStore
from app.settings import Settings

LOGGER = logging.getLogger("uvicorn.error")


class DeliveryEnvelopeNotReady(Exception):
    code = "DELIVERY_ENVELOPE_NOT_READY"


class DeliveryContentHashMismatch(Exception):
    code = "DELIVERY_CONTENT_HASH_MISMATCH"


class DeliveryEnvelopeService:
    """Commit-free service managing immutable delivery envelopes and .sagepack bundles."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        output_root: Path,
        review_service: VideoProjectReviewService,
        object_store: ObjectStore | None = None,
        tenant_id: UUID | None = None,
    ) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)
        self._projects = VideoProjectRepository(session, tenant_id=self._tenant_id)
        self._envelopes = DeliveryEnvelopeRepository(session, tenant_id=self._tenant_id)
        self._products = ProductRepository(session)
        self._output_root = output_root.resolve()
        self._review_service = review_service
        self._object_store = object_store

    async def _resolve_storage_file(
        self,
        storage_path: object,
        *,
        project_id: UUID,
    ) -> Path | None:
        if not isinstance(storage_path, str) or not storage_path:
            return None
        safe_rel = validate_project_storage_path(
            storage_path,
            tenant_id=self._tenant_id,
            project_id=project_id,
        )
        if safe_rel is None:
            return None
        expected_subdir = (
            f"tenants/{self._tenant_id}/{project_id}"
            if safe_rel.startswith("tenants/")
            else f"{project_id}"
        )
        local = (self._output_root / safe_rel).resolve()
        if local.is_file():
            return resolve_within_subdir(self._output_root, expected_subdir, local)
        if self._object_store is not None:
            materialized = await self._object_store.materialize(safe_rel)
            if materialized is not None and materialized.is_file():
                return resolve_within_subdir(
                    self._output_root, expected_subdir, materialized
                )
        return None

    async def _has_user_asserted_claims(self, project: VideoProject) -> bool:
        if project.fact_binding_mode is not FactBindingMode.BOUND:
            return True
        if project.fact_snapshot_id is None or not project.selected_fact_ids:
            return True
        facts = await self._products.list_facts(project.fact_snapshot_id)
        selected_set = set(project.selected_fact_ids)
        matched = [fact for fact in facts if fact.id in selected_set]
        if not matched:
            return True
        return any(fact.evidence_kind == "user_assertion" for fact in matched)

    async def _collect_provider_names(
        self,
        project: VideoProject,
        review: VideoProjectReview,
    ) -> tuple[str, ...]:
        seen: list[str] = []
        for receipt in review.receipts:
            raw_provider = receipt.get("provider")
            if isinstance(raw_provider, str) and raw_provider.strip():
                val = raw_provider.strip()
                if val not in seen:
                    seen.append(val)
        for step in project.steps:
            if isinstance(step.output, dict):
                raw_provider = step.output.get("provider")
                if isinstance(raw_provider, str) and raw_provider.strip():
                    val = raw_provider.strip()
                    if val not in seen:
                        seen.append(val)
        return tuple(seen)

    def _log_hash_mismatch(self, *, project_id: UUID, reason: str) -> None:
        LOGGER.warning(
            "DELIVERY_CONTENT_HASH_MISMATCH detected for project %s (%s)",
            project_id,
            reason,
            extra={
                "event": "delivery_content_hash_mismatch",
                "code": DeliveryContentHashMismatch.code,
                "project_id": str(project_id),
                "tenant_id": str(self._tenant_id),
                "reason": reason,
            },
        )

    async def mint_if_review_passed(self, project_id: UUID) -> DeliveryEnvelope | None:
        """Idempotently mint an immutable delivery envelope when technical review passes.

        Acquires a row lock on ``video_projects`` to serialize concurrent callers
        and ensure monotonic versioning on re-assembly.
        """
        project = await self._projects.get_for_update(project_id)
        if project is None:
            raise VideoProjectReviewNotFound("The video project does not exist.")
        review = await self._review_service.get(project_id)
        if review.verdict == "fail":
            return None

        data = _assemble_data(project)
        storage_path = data.get("storage_path")
        artifact_path = await self._resolve_storage_file(storage_path, project_id=project_id)
        if artifact_path is None:
            existing_latest = await self._envelopes.get_latest(project_id)
            if existing_latest is not None:
                self._log_hash_mismatch(project_id=project_id, reason="artifact_missing")
                raise DeliveryContentHashMismatch(
                    "The delivered final video could not be verified."
                )
            return None

        live_hash = compute_file_sha256_streaming(artifact_path)
        recorded_sha = data.get("sha256")
        if isinstance(recorded_sha, str) and recorded_sha != live_hash:
            self._log_hash_mismatch(project_id=project_id, reason="live_sha_mismatch")
            raise DeliveryContentHashMismatch(
                "The final video content fingerprint does not match the delivery record."
            )

        existing_same_hash = await self._envelopes.get_by_content_hash(project_id, live_hash)
        if existing_same_hash is not None:
            return existing_same_hash[0]

        latest_pair = await self._envelopes.get_latest(project_id)
        next_version = (latest_pair[0].version + 1) if latest_pair is not None else 1
        supersedes_id = latest_pair[0].artifact_id if latest_pair is not None else None
        artifact_id = f"env-{project_id}-v{next_version}"

        provider_names = await self._collect_provider_names(project, review)
        has_user_claims = await self._has_user_asserted_claims(project)
        has_human_review = review.human_review is not None
        from app.adapters.db.video_shot_repository import VideoShotRepository
        from app.domain.video.shots import ShotKind

        project_shots = await VideoShotRepository(
            self._session, tenant_id=self._tenant_id
        ).list_shots(project_id)
        brief = project.brief if isinstance(project.brief, dict) else {}
        ai_disclosure = (
            dict(data["ai_disclosure"])
            if isinstance(data.get("ai_disclosure"), dict)
            else (
                dict(brief["ai_disclosure"])
                if isinstance(brief.get("ai_disclosure"), dict)
                else None
            )
        )
        has_lip_sync = any(s.lip_sync_enabled for s in project_shots)
        has_product_holding_stub = any(
            s.shot_kind is ShotKind.PRODUCT_HOLDING_LIVE for s in project_shots
        )
        has_multilingual_dub = brief.get("derivation_kind") == "multilingual_dub" or any(
            s.locale != "zh-CN" for s in project_shots
        )
        opted_out_visible_badge = bool(
            ai_disclosure and ai_disclosure.get("user_opted_out_visible_badge") is True
        )
        known_unknowns = build_known_unknowns(
            provider_names=provider_names,
            has_human_review=has_human_review,
            has_user_asserted_or_unverified_claims=has_user_claims,
            has_unverified_visual_lip_sync=has_lip_sync,
            has_unverified_multilingual_naturalness=has_multilingual_dub,
            has_product_holding_stub=has_product_holding_stub,
            user_opted_out_visible_ai_badge=opted_out_visible_badge,
        )
        evidence_refs = build_evidence_refs(
            project_id=project_id,
            fact_snapshot_id=project.fact_snapshot_id,
            human_review_recorded=has_human_review,
        )
        ctx = project_persisted_context_pointers(
            project.context_pointers,
            authenticated_tenant_id=self._tenant_id,
        )
        acceptance_status = resolve_acceptance_status(review.human_review)
        if not isinstance(storage_path, str) or not storage_path:
            raise DeliveryEnvelopeNotReady("The assembled artifact path is invalid.")
        safe_storage_rel = validate_project_storage_path(
            storage_path,
            tenant_id=self._tenant_id,
            project_id=project_id,
        )
        if safe_storage_rel is None:
            raise DeliveryEnvelopeNotReady("The assembled artifact path is invalid.")

        try:
            async with self._session.begin_nested():
                return await self._envelopes.add(
                    project_id=project_id,
                    artifact_id=artifact_id,
                    stage_id=DELIVERY_STAGE_ID,
                    producer_role_label=DELIVERY_PRODUCER_ROLE_LABEL,
                    schema_ver=DELIVERY_ENVELOPE_SCHEMA_VER,
                    version=next_version,
                    supersedes_artifact_id=supersedes_id,
                    content_hash=live_hash,
                    evidence_refs=evidence_refs,
                    known_unknowns=known_unknowns,
                    acceptance_status=acceptance_status,
                    context_pointers=ctx.to_dict(),
                    assembly_storage_path=safe_storage_rel,
                    ai_disclosure=ai_disclosure,
                    created_at=datetime.now(UTC),
                )
        except IntegrityError:
            raced = await self._envelopes.get_by_content_hash(project_id, live_hash)
            if raced is not None:
                return raced[0]
            raise

    async def get_verified_latest(self, project_id: UUID) -> tuple[DeliveryEnvelope, Path]:
        """Return the latest envelope after waiver gate and streaming SHA-256 verification."""
        from app.application.points_ledger import PointsLedgerService

        await PointsLedgerService(
            self._session, tenant_id=self._tenant_id
        ).assert_project_artifact_deliverable(project_id)
        project = await self._projects.get(project_id)
        if project is None:
            raise VideoProjectReviewNotFound("The video project does not exist.")

        data = _assemble_data(project)
        recorded_sha = data.get("sha256")
        storage_path = data.get("storage_path")
        latest_pair = await self._envelopes.get_latest(project_id)

        # Fail closed if an envelope already exists and file is missing or tampered.
        if latest_pair is not None:
            envelope, env_storage_path = latest_pair
            target_rel = storage_path if isinstance(storage_path, str) else env_storage_path
            artifact_path = await self._resolve_storage_file(target_rel, project_id=project_id)
            if artifact_path is None:
                self._log_hash_mismatch(project_id=project_id, reason="artifact_missing")
                raise DeliveryContentHashMismatch(
                    "The delivered final video is missing or cannot be verified."
                )
            live_hash = compute_file_sha256_streaming(artifact_path)
            if isinstance(recorded_sha, str) and recorded_sha != envelope.content_hash:
                # Re-assembly produced a new sha256; mint a new version if review passed.
                if live_hash != recorded_sha:
                    self._log_hash_mismatch(project_id=project_id, reason="reassembly_hash_mismatch")
                    raise DeliveryContentHashMismatch(
                        "The final video content fingerprint does not match the delivery record."
                    )
                minted = await self.mint_if_review_passed(project_id)
                if minted is None:
                    raise DeliveryEnvelopeNotReady(
                        "Complete technical review before downloading the delivery envelope."
                    )
                return minted, artifact_path
            if live_hash != envelope.content_hash:
                self._log_hash_mismatch(project_id=project_id, reason="envelope_hash_mismatch")
                raise DeliveryContentHashMismatch(
                    "The final video content fingerprint does not match the delivery record."
                )
            await PointsLedgerService(
                self._session, tenant_id=self._tenant_id
            ).assert_project_artifact_deliverable(project_id, file_path=artifact_path)
            return envelope, artifact_path

        # No envelope yet: mint if technical review passed (keeps fail-closed semantics).
        minted = await self.mint_if_review_passed(project_id)
        if minted is None:
            raise DeliveryEnvelopeNotReady(
                "Complete technical review before downloading the delivery envelope."
            )
        artifact_path = await self._resolve_storage_file(storage_path, project_id=project_id)
        if artifact_path is None:
            self._log_hash_mismatch(project_id=project_id, reason="artifact_missing")
            raise DeliveryContentHashMismatch(
                "The delivered final video is missing or cannot be verified."
            )
        return minted, artifact_path

    async def build_delivery_bundle(
        self,
        project_id: UUID,
        *,
        cfg: Settings,
    ) -> tuple[str, bytes]:
        """Build a signed `.sagepack` v1 delivery bundle after waiver gate & live hash check."""
        from app.application.points_ledger import PointsLedgerService

        await PointsLedgerService(
            self._session, tenant_id=self._tenant_id
        ).assert_project_artifact_deliverable(project_id)
        signing_key_id, private_key_pem = load_signing_credentials_from_settings(cfg)
        envelope, artifact_path = await self.get_verified_latest(project_id)
        project = await self._projects.get(project_id)
        if project is None:
            raise VideoProjectReviewNotFound("The video project does not exist.")
        review = await self._review_service.get(project_id)
        data = _assemble_data(project)
        subtitle_path = await self._resolve_storage_file(
            data.get("subtitle_path"), project_id=project_id
        )

        envelope_payload = envelope.to_public_dict()
        evidence_manifest: dict[str, Any] = {
            "schema_ver": "video-evidence-manifest.v1",
            "artifact_id": envelope.artifact_id,
            "source_project_id": str(project_id),
            "version": envelope.version,
            "content_hash": envelope.content_hash,
            "technical_verdict": review.verdict,
            "acceptance_status": envelope.acceptance_status,
            "evidence_refs": list(envelope.evidence_refs),
            "known_unknowns": list(envelope.known_unknowns),
            "checks": [
                {
                    "key": check.key,
                    "status": check.status,
                }
                for check in review.checks
            ],
            "context_pointers": envelope.context_pointers.to_dict(),
        }
        assert_safe_projection_value(
            envelope_payload,
            message="envelope.json contains a sensitive value",
        )
        assert_safe_projection_value(
            evidence_manifest,
            message="evidence-manifest.json contains a sensitive value",
        )

        files: dict[str, bytes] = {
            "final.mp4": artifact_path.read_bytes(),
            "envelope.json": strict_canonical_json(envelope_payload),
            "evidence-manifest.json": json.dumps(
                evidence_manifest, ensure_ascii=False, indent=2, sort_keys=True
            ).encode("utf-8"),
        }
        if subtitle_path is not None:
            captions_text = _redact_urls_in_text(
                subtitle_path.read_text(encoding="utf-8", errors="replace")
            )
            assert_safe_projection_value(
                captions_text,
                message="captions.srt contains a sensitive value",
            )
            files["captions.srt"] = captions_text.encode("utf-8")

        bundle_bytes = build_sagepack(
            bundle_id=f"delivery-{project_id}-v{envelope.version}",
            bundle_version=f"{envelope.version}.0.0",
            artifact_kind="workflow",
            files=files,
            signing_key_id=signing_key_id,
            private_key_pem=private_key_pem,
            issued_by="product-video-workbench",
        )
        filename = f"delivery-{project_id}-v{envelope.version}.sagepack"
        return filename, bundle_bytes
