"""Media Asset Library application service (M3-2 / TODO-P1-20 / PROD-019)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.media_asset_models import (
    AssetRenditionRecord,
    MediaAssetEventRecord,
    MediaAssetRecord,
)
from app.adapters.db.media_asset_repository import MediaAssetRepository
from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.storage.tenant_paths import (
    resolve_within_root,
    validate_project_storage_path,
)
from app.domain.video.media_assets import (
    GATE_TO_ASSET_KINDS,
    AssetRenditionRole,
    MediaAssetArchivedError,
    MediaAssetEventType,
    MediaAssetKind,
    MediaAssetNotFoundError,
    MediaAssetReuseIncompatibleError,
    MediaAssetReuseRole,
    MediaAssetReviewNotPassedError,
    MediaAssetReviewVerdict,
    MediaAssetRightsBlockedError,
    MediaAssetRightsStatus,
    MediaAssetStorageStatus,
    MediaAssetUnavailableError,
    MediaAssetValidationError,
    ReusedAssetSelection,
    check_asset_downloadable,
    check_asset_reusable,
    compute_file_sha256,
    effective_rights_status,
    extract_step_asset_descriptors,
    is_valid_sha256,
    normalize_tags,
)
from app.domain.video.projects import VideoProject, VideoProjectStep
from app.ports.object_store import ObjectStore, ObjectStoreError

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class StepRegistrationStats:
    created: int = 0
    skipped_existing: int = 0
    missing_artifacts: int = 0


@dataclass(frozen=True, slots=True)
class ResolvedMediaDownload:
    asset: MediaAssetRecord
    rendition: AssetRenditionRecord
    file_path: Path
    mime_type: str
    filename: str


@dataclass(frozen=True, slots=True)
class ResolvedReusedAsset:
    asset_id: UUID
    role: MediaAssetReuseRole
    asset_kind: MediaAssetKind
    source_project_id: UUID
    source_product_id: UUID | None
    source_fact_snapshot_id: UUID | None
    object_key: str
    sha256: str | None
    size_bytes: int | None
    mime_type: str
    duration_seconds: float | None
    width: int | None
    height: int | None
    has_audio: bool | None

    def to_brief_dict(self) -> dict[str, Any]:
        return {
            "asset_id": str(self.asset_id),
            "role": self.role.value,
            "asset_kind": self.asset_kind.value,
            "source_project_id": str(self.source_project_id),
            "source_product_id": (
                str(self.source_product_id) if self.source_product_id is not None else None
            ),
            "source_fact_snapshot_id": (
                str(self.source_fact_snapshot_id)
                if self.source_fact_snapshot_id is not None
                else None
            ),
            "object_key": self.object_key,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "mime_type": self.mime_type,
        }


def _raise_for_block_code(code: str, detail: str) -> None:
    if code == "MEDIA_ASSET_NOT_FOUND":
        raise MediaAssetNotFoundError(detail)
    if code == "MEDIA_ASSET_ARCHIVED":
        raise MediaAssetArchivedError(detail)
    if code == "MEDIA_ASSET_UNAVAILABLE":
        raise MediaAssetUnavailableError(detail)
    if code == "MEDIA_ASSET_REVIEW_NOT_PASSED":
        raise MediaAssetReviewNotPassedError(detail)
    if code == "MEDIA_ASSET_RIGHTS_BLOCKED":
        raise MediaAssetRightsBlockedError(detail)
    if code == "MEDIA_ASSET_REUSE_INCOMPATIBLE":
        raise MediaAssetReuseIncompatibleError(detail)
    raise MediaAssetValidationError(detail)


class MediaAssetService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        output_root: Path | None = None,
        object_store: ObjectStore | None = None,
        tenant_id: UUID | None = None,
    ) -> None:
        self._session = session
        self._tenant_id = resolve_session_tenant(session, tenant_id)
        self._repo = MediaAssetRepository(session, tenant_id=self._tenant_id)
        self._output_root = output_root.resolve() if output_root is not None else None
        self._object_store = object_store

    async def _locate_file(
        self,
        object_key: str,
        *,
        project_id: UUID,
    ) -> Path | None:
        safe_rel = validate_project_storage_path(
            object_key,
            tenant_id=self._tenant_id,
            project_id=project_id,
        )
        if safe_rel is None:
            return None
        if self._output_root is not None:
            local = resolve_within_root(self._output_root, safe_rel)
            if local is not None and local.is_file():
                return local
        if self._object_store is not None:
            try:
                materialized = await self._object_store.materialize(safe_rel)
            except ObjectStoreError as exc:
                LOGGER.warning(
                    "media_asset_materialize_failed",
                    extra={"object_key": safe_rel, "error": str(exc)},
                )
                return None
            if materialized is not None and materialized.is_file():
                if self._output_root is not None:
                    resolved = materialized.resolve()
                    if resolved.is_relative_to(self._output_root):
                        return resolved
                    return None
                return materialized.resolve()
        return None

    async def register_from_step_output(
        self,
        project: VideoProject,
        step: VideoProjectStep,
        output: dict[str, Any],
        *,
        actor_id: str | None = None,
        event_type: MediaAssetEventType = MediaAssetEventType.REGISTERED,
        allow_missing_artifact: bool = False,
        initial_review_verdict: MediaAssetReviewVerdict = MediaAssetReviewVerdict.PENDING,
        initial_rights_status: MediaAssetRightsStatus = MediaAssetRightsStatus.UNVERIFIED,
        now: datetime | None = None,
    ) -> StepRegistrationStats:
        descriptors = extract_step_asset_descriptors(project, step, output)
        if not descriptors:
            return StepRegistrationStats()
        timestamp = now or datetime.now(UTC)
        created = 0
        skipped = 0
        missing_count = 0

        source_asset_id: UUID | None = None
        reused_list = project.brief.get("reused_assets")
        if isinstance(reused_list, list) and reused_list:
            first_ref = reused_list[0]
            if isinstance(first_ref, dict) and isinstance(first_ref.get("asset_id"), str):
                try:
                    candidate_id = UUID(first_ref["asset_id"])
                except ValueError:
                    candidate_id = None
                if candidate_id is not None:
                    existing_source = await self._repo.get(candidate_id)
                    if existing_source is not None:
                        source_asset_id = existing_source.id

        for desc in descriptors:
            existing = await self._repo.find_by_slot(
                source_project_id=project.id,
                step_key=desc.step_key,
                step_revision=project.revision,
                asset_kind=desc.asset_kind.value,
                artifact_index=desc.artifact_index,
            )
            if existing is not None:
                skipped += 1
                continue

            sha256 = desc.sha256 if is_valid_sha256(desc.sha256) else None
            size_bytes = desc.size_bytes if desc.size_bytes and desc.size_bytes > 0 else None
            storage_status = desc.storage_status

            located = await self._locate_file(desc.object_key, project_id=project.id)
            if located is not None:
                raw_bytes = located.read_bytes()
                if sha256 is None:
                    sha256 = compute_file_sha256(raw_bytes)
                if size_bytes is None:
                    size_bytes = len(raw_bytes)
            elif allow_missing_artifact or sha256 is None or size_bytes is None:
                storage_status = MediaAssetStorageStatus.MISSING_ARTIFACT
                missing_count += 1

            # Ensure DB integrity constraint ck_media_assets_content_integrity always holds.
            if storage_status is not MediaAssetStorageStatus.MISSING_ARTIFACT and (
                sha256 is None or size_bytes is None or size_bytes <= 0
            ):
                storage_status = MediaAssetStorageStatus.MISSING_ARTIFACT
                missing_count += 1

            duplicate_of_id: UUID | None = None
            if sha256 is not None:
                canonical = await self._repo.find_canonical_by_sha256(sha256)
                if canonical is not None:
                    duplicate_of_id = canonical.id

            asset_id = uuid4()
            record = MediaAssetRecord(
                id=asset_id,
                tenant_id=self._tenant_id,
                asset_kind=desc.asset_kind.value,
                source_project_id=project.id,
                product_id=project.product_id,
                fact_snapshot_id=project.fact_snapshot_id,
                scene_key=project.scene.value,
                step_key=desc.step_key,
                step_revision=project.revision,
                artifact_index=desc.artifact_index,
                provider=desc.provider,
                model=desc.model,
                sha256=sha256,
                size_bytes=size_bytes,
                mime_type=desc.mime_type,
                duration_seconds=desc.duration_seconds,
                width=desc.width,
                height=desc.height,
                has_audio=desc.has_audio,
                object_key=desc.object_key,
                storage_status=storage_status.value,
                content_duplicate_of_id=duplicate_of_id,
                source_asset_id=source_asset_id,
                title=desc.title,
                tags=[],
                review_verdict=initial_review_verdict.value,
                rights_status=initial_rights_status.value,
                created_by_user_id=actor_id or project.created_by_user_id,
                created_at=timestamp,
                updated_at=timestamp,
            )
            await self._repo.add_asset(record)

            await self._repo.add_rendition(
                AssetRenditionRecord(
                    id=uuid4(),
                    asset_id=asset_id,
                    rendition_role=AssetRenditionRole.ORIGINAL.value,
                    object_key=desc.object_key,
                    sha256=sha256,
                    size_bytes=size_bytes,
                    mime_type=desc.mime_type,
                    storage_status=storage_status.value,
                    duration_seconds=desc.duration_seconds,
                    width=desc.width,
                    height=desc.height,
                    has_audio=desc.has_audio,
                    is_primary=True,
                    created_at=timestamp,
                )
            )
            for extra in desc.extra_renditions:
                extra_sha = extra.sha256 if is_valid_sha256(extra.sha256) else None
                extra_size = extra.size_bytes if extra.size_bytes and extra.size_bytes >= 0 else None
                extra_status = storage_status
                extra_file = await self._locate_file(extra.object_key, project_id=project.id)
                if extra_file is not None:
                    extra_bytes = extra_file.read_bytes()
                    if extra_sha is None:
                        extra_sha = compute_file_sha256(extra_bytes)
                    if extra_size is None:
                        extra_size = len(extra_bytes)
                elif allow_missing_artifact:
                    extra_status = MediaAssetStorageStatus.MISSING_ARTIFACT
                await self._repo.add_rendition(
                    AssetRenditionRecord(
                        id=uuid4(),
                        asset_id=asset_id,
                        rendition_role=extra.rendition_role.value,
                        object_key=extra.object_key,
                        sha256=extra_sha,
                        size_bytes=extra_size,
                        mime_type=extra.mime_type,
                        storage_status=extra_status.value,
                        duration_seconds=extra.duration_seconds,
                        width=extra.width,
                        height=extra.height,
                        video_codec=extra.video_codec,
                        has_audio=extra.has_audio,
                        is_primary=False,
                        created_at=timestamp,
                    )
                )

            await self._repo.append_event(
                asset_id,
                event_type.value,
                actor_id=actor_id or project.created_by_user_id,
                payload={
                    "source_project_id": str(project.id),
                    "step_key": desc.step_key,
                    "step_revision": project.revision,
                    "storage_status": storage_status.value,
                    "content_duplicate_of_id": (
                        str(duplicate_of_id) if duplicate_of_id is not None else None
                    ),
                },
                created_at=timestamp,
            )
            created += 1

        return StepRegistrationStats(
            created=created,
            skipped_existing=skipped,
            missing_artifacts=missing_count,
        )

    async def sync_project_human_review(
        self,
        project_id: UUID,
        *,
        technical_verdict: str,
        human_review_decision: str,
        reviewer: str,
        reviewed_at: datetime | None = None,
    ) -> int:
        if human_review_decision == "pass" and technical_verdict != "fail":
            verdict = MediaAssetReviewVerdict.PASSED
        elif human_review_decision == "revise":
            verdict = MediaAssetReviewVerdict.NEEDS_REVISION
        else:
            verdict = MediaAssetReviewVerdict.REJECTED
        timestamp = reviewed_at or datetime.now(UTC)
        assets = await self._repo.list_for_project(project_id, for_update=True)
        updated = 0
        for asset in assets:
            prev_verdict = asset.review_verdict
            asset.technical_verdict = technical_verdict
            asset.human_review_decision = human_review_decision
            asset.review_verdict = verdict.value
            asset.reviewed_by = reviewer
            asset.reviewed_at = timestamp
            asset.updated_at = timestamp
            await self._repo.append_event(
                asset.id,
                MediaAssetEventType.REVIEW_SYNCED.value,
                actor_id=reviewer,
                payload={
                    "source": "human_review",
                    "previous_verdict": prev_verdict,
                    "review_verdict": verdict.value,
                    "technical_verdict": technical_verdict,
                    "human_review_decision": human_review_decision,
                },
                created_at=timestamp,
            )
            updated += 1
        await self._session.flush()
        return updated

    async def sync_project_gate_decision(
        self,
        project_id: UUID,
        *,
        gate_key: str,
        decision: str,
        actor_id: str | None = None,
        decided_at: datetime | None = None,
    ) -> int:
        target_kinds = GATE_TO_ASSET_KINDS.get(gate_key)
        if not target_kinds:
            return 0
        if decision == "approved":
            verdict = MediaAssetReviewVerdict.PASSED
        elif decision == "revise":
            verdict = MediaAssetReviewVerdict.NEEDS_REVISION
        elif decision == "rejected":
            verdict = MediaAssetReviewVerdict.REJECTED
        else:
            return 0
        timestamp = decided_at or datetime.now(UTC)
        assets = await self._repo.list_for_project(
            project_id,
            asset_kinds=tuple(k.value for k in target_kinds),
            for_update=True,
        )
        updated = 0
        for asset in assets:
            prev_verdict = asset.review_verdict
            asset.review_verdict = verdict.value
            asset.reviewed_by = actor_id
            asset.reviewed_at = timestamp
            asset.updated_at = timestamp
            await self._repo.append_event(
                asset.id,
                MediaAssetEventType.REVIEW_SYNCED.value,
                actor_id=actor_id,
                payload={
                    "source": f"gate:{gate_key}",
                    "decision": decision,
                    "previous_verdict": prev_verdict,
                    "review_verdict": verdict.value,
                },
                created_at=timestamp,
            )
            updated += 1
        await self._session.flush()
        return updated

    async def get_detail(
        self,
        asset_id: UUID,
    ) -> tuple[MediaAssetRecord, list[AssetRenditionRecord], list[MediaAssetEventRecord]]:
        asset = await self._repo.get(asset_id)
        if asset is None:
            raise MediaAssetNotFoundError("The requested media asset does not exist.")
        renditions = await self._repo.list_renditions(asset_id)
        events = await self._repo.list_events(asset_id, limit=50)
        return asset, renditions, events

    async def update_metadata(
        self,
        asset_id: UUID,
        *,
        actor_id: str | None,
        title: str | None = None,
        tags: list[str] | None = None,
        rights_status: MediaAssetRightsStatus | None = None,
        rights_expires_at: datetime | None = None,
        rights_expires_at_provided: bool = False,
        rights_note: str | None = None,
        rights_note_provided: bool = False,
        now: datetime | None = None,
    ) -> MediaAssetRecord:
        asset = await self._repo.get_for_update(asset_id)
        if asset is None:
            raise MediaAssetNotFoundError("The requested media asset does not exist.")
        timestamp = now or datetime.now(UTC)

        if title is not None:
            cleaned_title = title.strip()
            if not cleaned_title or len(cleaned_title.encode("utf-8")) > 500:
                raise MediaAssetValidationError("Title must be between 1 and 500 UTF-8 bytes.")
            if cleaned_title != asset.title:
                previous = asset.title
                asset.title = cleaned_title
                asset.updated_at = timestamp
                await self._repo.append_event(
                    asset.id,
                    MediaAssetEventType.TITLE_UPDATED.value,
                    actor_id=actor_id,
                    payload={"previous_title": previous, "title": cleaned_title},
                    created_at=timestamp,
                )

        if tags is not None:
            normalized = normalize_tags(tags)
            if normalized != list(asset.tags or []):
                previous_tags = list(asset.tags or [])
                asset.tags = normalized
                asset.updated_at = timestamp
                await self._repo.append_event(
                    asset.id,
                    MediaAssetEventType.TAGS_UPDATED.value,
                    actor_id=actor_id,
                    payload={"previous_tags": previous_tags, "tags": normalized},
                    created_at=timestamp,
                )

        rights_changed = (
            (rights_status is not None and rights_status.value != asset.rights_status)
            or (rights_expires_at_provided and rights_expires_at != asset.rights_expires_at)
            or (rights_note_provided and rights_note != asset.rights_note)
        )
        if rights_changed:
            previous_rights = {
                "rights_status": asset.rights_status,
                "rights_expires_at": (
                    asset.rights_expires_at.isoformat() if asset.rights_expires_at else None
                ),
                "rights_note": asset.rights_note,
            }
            if rights_status is not None:
                asset.rights_status = rights_status.value
            if rights_expires_at_provided:
                if rights_expires_at is not None and rights_expires_at.tzinfo is None:
                    rights_expires_at = rights_expires_at.replace(tzinfo=UTC)
                asset.rights_expires_at = rights_expires_at
            if rights_note_provided:
                cleaned_note = rights_note.strip() if isinstance(rights_note, str) else None
                if cleaned_note and len(cleaned_note.encode("utf-8")) > 1000:
                    raise MediaAssetValidationError("rights_note must be <= 1000 UTF-8 bytes.")
                asset.rights_note = cleaned_note or None
            asset.updated_at = timestamp
            await self._repo.append_event(
                asset.id,
                MediaAssetEventType.RIGHTS_UPDATED.value,
                actor_id=actor_id,
                payload={
                    "previous": previous_rights,
                    "current": {
                        "rights_status": asset.rights_status,
                        "rights_expires_at": (
                            asset.rights_expires_at.isoformat()
                            if asset.rights_expires_at
                            else None
                        ),
                        "rights_note": asset.rights_note,
                    },
                },
                created_at=timestamp,
            )
        await self._session.flush()
        return asset

    async def archive(
        self,
        asset_id: UUID,
        *,
        actor_id: str | None,
        now: datetime | None = None,
    ) -> MediaAssetRecord:
        asset = await self._repo.get_for_update(asset_id)
        if asset is None:
            raise MediaAssetNotFoundError("The requested media asset does not exist.")
        if asset.archived_at is not None:
            return asset
        timestamp = now or datetime.now(UTC)
        asset.archived_at = timestamp
        asset.archived_by = actor_id
        asset.updated_at = timestamp
        await self._repo.append_event(
            asset.id,
            MediaAssetEventType.ARCHIVED.value,
            actor_id=actor_id,
            payload={"archived_at": timestamp.isoformat()},
            created_at=timestamp,
        )
        await self._session.flush()
        return asset

    async def unarchive(
        self,
        asset_id: UUID,
        *,
        actor_id: str | None,
        now: datetime | None = None,
    ) -> MediaAssetRecord:
        asset = await self._repo.get_for_update(asset_id)
        if asset is None:
            raise MediaAssetNotFoundError("The requested media asset does not exist.")
        if asset.archived_at is None:
            return asset
        timestamp = now or datetime.now(UTC)
        asset.archived_at = None
        asset.archived_by = None
        asset.updated_at = timestamp
        await self._repo.append_event(
            asset.id,
            MediaAssetEventType.UNARCHIVED.value,
            actor_id=actor_id,
            payload={"unarchived_at": timestamp.isoformat()},
            created_at=timestamp,
        )
        await self._session.flush()
        return asset

    async def resolve_download(
        self,
        asset_id: UUID,
        *,
        rendition_role: AssetRenditionRole = AssetRenditionRole.ORIGINAL,
        now: datetime | None = None,
    ) -> ResolvedMediaDownload:
        asset = await self._repo.get(asset_id)
        if asset is None:
            raise MediaAssetNotFoundError("The requested media asset does not exist.")
        allowed, block_code = check_asset_downloadable(
            storage_status=asset.storage_status,
            review_verdict=asset.review_verdict,
            rights_status=asset.rights_status,
            rights_expires_at=asset.rights_expires_at,
            now=now,
        )
        if not allowed and block_code is not None:
            detail_map = {
                "MEDIA_ASSET_UNAVAILABLE": "The stored media artifact is unavailable or missing.",
                "MEDIA_ASSET_REVIEW_NOT_PASSED": (
                    "Only media assets that have passed review can be downloaded or previewed."
                ),
                "MEDIA_ASSET_RIGHTS_BLOCKED": (
                    "Media asset rights are not authorized or have expired."
                ),
            }
            _raise_for_block_code(block_code, detail_map.get(block_code, block_code))

        rendition = await self._repo.get_rendition(asset.id, rendition_role.value)
        if rendition is None:
            raise MediaAssetNotFoundError("The requested asset rendition does not exist.")
        if rendition.storage_status == MediaAssetStorageStatus.MISSING_ARTIFACT.value:
            raise MediaAssetUnavailableError("The stored media rendition is missing.")

        file_path = await self._locate_file(
            rendition.object_key,
            project_id=asset.source_project_id,
        )
        if file_path is None:
            raise MediaAssetUnavailableError("The stored media file is unavailable.")
        suffix = file_path.suffix or _default_suffix(rendition.mime_type)
        filename = f"{asset.id}-{rendition.rendition_role}{suffix}"
        return ResolvedMediaDownload(
            asset=asset,
            rendition=rendition,
            file_path=file_path,
            mime_type=rendition.mime_type,
            filename=filename,
        )

    async def validate_and_resolve_reuse(
        self,
        selections: tuple[ReusedAssetSelection, ...],
        *,
        target_project_id: UUID | None = None,
        actor_id: str | None = None,
        record_event: bool = True,
        now: datetime | None = None,
    ) -> list[ResolvedReusedAsset]:
        resolved: list[ResolvedReusedAsset] = []
        seen_roles: set[MediaAssetReuseRole] = set()
        current = now or datetime.now(UTC)

        for sel in selections:
            if sel.role in seen_roles and sel.role is not MediaAssetReuseRole.KEYFRAME_REFERENCE:
                raise MediaAssetReuseIncompatibleError(
                    f"At most one reused asset may be bound to role '{sel.role.value}'."
                )
            seen_roles.add(sel.role)
            asset = await self._repo.get(sel.asset_id)
            if asset is None:
                raise MediaAssetNotFoundError("The requested media asset does not exist.")
            allowed, block_code = check_asset_reusable(
                asset_kind=asset.asset_kind,
                storage_status=asset.storage_status,
                review_verdict=asset.review_verdict,
                rights_status=asset.rights_status,
                rights_expires_at=asset.rights_expires_at,
                archived_at=asset.archived_at,
                role=sel.role,
                now=current,
            )
            if not allowed and block_code is not None:
                eff = effective_rights_status(
                    asset.rights_status, asset.rights_expires_at, now=current
                )
                detail_map = {
                    "MEDIA_ASSET_ARCHIVED": "Archived media assets cannot be reused.",
                    "MEDIA_ASSET_UNAVAILABLE": "Missing media assets cannot be reused.",
                    "MEDIA_ASSET_REVIEW_NOT_PASSED": (
                        "Only media assets that have passed review can be reused."
                    ),
                    "MEDIA_ASSET_RIGHTS_BLOCKED": (
                        f"Media asset rights status '{eff.value}' does not permit reuse."
                    ),
                    "MEDIA_ASSET_REUSE_INCOMPATIBLE": (
                        f"Asset kind '{asset.asset_kind}' is incompatible with role '{sel.role.value}'."
                    ),
                }
                _raise_for_block_code(block_code, detail_map.get(block_code, block_code))

            if asset.source_project_id is not None and asset.asset_kind in {
                MediaAssetKind.FINAL_VIDEO.value,
                MediaAssetKind.VIDEO_CLIP.value,
                MediaAssetKind.VOICEOVER_AUDIO.value,
            }:
                from app.application.points_ledger import PointsLedgerService

                await PointsLedgerService(self._session).assert_media_asset_deliverable(
                    asset.source_project_id,
                    asset_sha256=asset.sha256,
                    asset_id=asset.id,
                )

            resolved.append(
                ResolvedReusedAsset(
                    asset_id=asset.id,
                    role=sel.role,
                    asset_kind=MediaAssetKind(asset.asset_kind),
                    source_project_id=asset.source_project_id,
                    source_product_id=asset.product_id,
                    source_fact_snapshot_id=asset.fact_snapshot_id,
                    object_key=asset.object_key,
                    sha256=asset.sha256,
                    size_bytes=asset.size_bytes,
                    mime_type=asset.mime_type,
                    duration_seconds=asset.duration_seconds,
                    width=asset.width,
                    height=asset.height,
                    has_audio=asset.has_audio,
                )
            )
            if record_event and target_project_id is not None:
                await self._repo.append_event(
                    asset.id,
                    MediaAssetEventType.REUSED.value,
                    actor_id=actor_id,
                    payload={
                        "target_project_id": str(target_project_id),
                        "role": sel.role.value,
                        "source_fact_snapshot_id": (
                            str(asset.fact_snapshot_id) if asset.fact_snapshot_id else None
                        ),
                    },
                    created_at=current,
                )
        return resolved


def _default_suffix(mime_type: str) -> str:
    return {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "audio/mpeg": ".mp3",
        "audio/wav": ".wav",
        "video/mp4": ".mp4",
        "application/x-subrip": ".srt",
    }.get(mime_type, "")
