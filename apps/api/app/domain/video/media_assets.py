"""Media Asset Library domain types, eligibility checks, and step descriptor extraction.

Implements M3-2 (TODO-P1-20 / PROD-019) with coordinator-approved amendments:
- Q1: Two-tier same-tenant SHA-256 deduplication (hard unique slot + cross-project link).
- Q2: Reuse requires passed review, authorized & non-expired rights, non-archived, available.
- Q3: Default rights_status = 'unverified' (fail-closed); promoting to 'authorized' requires
      desktop.governance.write; downgrading to unverified/restricted/expired/revoked and
      editing tags/title/archive require desktop.store.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.domain.video.projects import VideoProject, VideoProjectStep
from app.domain.video.scenes import StepKey

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_TAGS_COUNT = 32
MAX_TAG_LENGTH = 48


class MediaAssetKind(StrEnum):
    KEYFRAME_IMAGE = "keyframe_image"
    THUMBNAIL_IMAGE = "thumbnail_image"
    VOICEOVER_AUDIO = "voiceover_audio"
    SUBTITLE_TRACK = "subtitle_track"
    VIDEO_CLIP = "video_clip"
    FINAL_VIDEO = "final_video"


class MediaAssetStorageStatus(StrEnum):
    AVAILABLE = "available"
    LOCAL_ONLY_DEGRADED = "local_only_degraded"
    MISSING_ARTIFACT = "missing_artifact"


class MediaAssetReviewVerdict(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    REJECTED = "rejected"
    NEEDS_REVISION = "needs_revision"


class MediaAssetRightsStatus(StrEnum):
    UNVERIFIED = "unverified"
    AUTHORIZED = "authorized"
    RESTRICTED = "restricted"
    EXPIRED = "expired"
    REVOKED = "revoked"


class AssetRenditionRole(StrEnum):
    ORIGINAL = "original"
    PREVIEW_CONTACT_SHEET = "preview_contact_sheet"
    SUBTITLE_SIDECAR = "subtitle_sidecar"
    PROXY_THUMBNAIL = "proxy_thumbnail"


class MediaAssetReuseRole(StrEnum):
    KEYFRAME_REFERENCE = "keyframe_reference"
    MOTION_REFERENCE = "motion_reference"
    SOURCE_VIDEO = "source_video"


class MediaAssetEventType(StrEnum):
    REGISTERED = "registered"
    BACKFILLED = "backfilled"
    REVIEW_SYNCED = "review_synced"
    TAGS_UPDATED = "tags_updated"
    RIGHTS_UPDATED = "rights_updated"
    TITLE_UPDATED = "title_updated"
    ARCHIVED = "archived"
    UNARCHIVED = "unarchived"
    REUSED = "reused"


IMAGE_ASSET_KINDS: frozenset[MediaAssetKind] = frozenset(
    {MediaAssetKind.KEYFRAME_IMAGE, MediaAssetKind.THUMBNAIL_IMAGE}
)
VIDEO_ASSET_KINDS: frozenset[MediaAssetKind] = frozenset(
    {MediaAssetKind.VIDEO_CLIP, MediaAssetKind.FINAL_VIDEO}
)
INTERMEDIATE_GATE_ASSET_KINDS: frozenset[MediaAssetKind] = frozenset(
    {MediaAssetKind.KEYFRAME_IMAGE, MediaAssetKind.VIDEO_CLIP}
)

REUSE_ROLE_ALLOWED_KINDS: dict[MediaAssetReuseRole, frozenset[MediaAssetKind]] = {
    MediaAssetReuseRole.KEYFRAME_REFERENCE: IMAGE_ASSET_KINDS,
    MediaAssetReuseRole.MOTION_REFERENCE: VIDEO_ASSET_KINDS,
    MediaAssetReuseRole.SOURCE_VIDEO: VIDEO_ASSET_KINDS,
}

GATE_TO_ASSET_KINDS: dict[str, tuple[MediaAssetKind, ...]] = {
    "keyframe": (MediaAssetKind.KEYFRAME_IMAGE,),
    "clip": (MediaAssetKind.VIDEO_CLIP,),
}


class MediaAssetError(Exception):
    code: str = "MEDIA_ASSET_INVALID"


class MediaAssetNotFoundError(MediaAssetError):
    code = "MEDIA_ASSET_NOT_FOUND"


class MediaAssetInvalidCursorError(MediaAssetError):
    code = "MEDIA_ASSET_INVALID_CURSOR"


class MediaAssetReviewNotPassedError(MediaAssetError):
    code = "MEDIA_ASSET_REVIEW_NOT_PASSED"


class MediaAssetRightsBlockedError(MediaAssetError):
    code = "MEDIA_ASSET_RIGHTS_BLOCKED"


class MediaAssetArchivedError(MediaAssetError):
    code = "MEDIA_ASSET_ARCHIVED"


class MediaAssetUnavailableError(MediaAssetError):
    code = "MEDIA_ASSET_UNAVAILABLE"


class MediaAssetReuseIncompatibleError(MediaAssetError):
    code = "MEDIA_ASSET_REUSE_INCOMPATIBLE"


class MediaAssetValidationError(MediaAssetError):
    code = "MEDIA_ASSET_INVALID"


@dataclass(frozen=True, slots=True)
class ReusedAssetSelection:
    asset_id: UUID
    role: MediaAssetReuseRole


@dataclass(frozen=True, slots=True)
class StepRenditionDescriptor:
    rendition_role: AssetRenditionRole
    object_key: str
    mime_type: str
    sha256: str | None = None
    size_bytes: int | None = None
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    video_codec: str | None = None
    has_audio: bool | None = None
    is_primary: bool = False


@dataclass(frozen=True, slots=True)
class StepAssetDescriptor:
    asset_kind: MediaAssetKind
    step_key: str
    artifact_index: int
    object_key: str
    mime_type: str
    title: str
    sha256: str | None = None
    size_bytes: int | None = None
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    has_audio: bool | None = None
    provider: str | None = None
    model: str | None = None
    storage_status: MediaAssetStorageStatus = MediaAssetStorageStatus.AVAILABLE
    extra_renditions: tuple[StepRenditionDescriptor, ...] = ()


def is_valid_sha256(value: object) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.match(value))


def compute_file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize_tags(tags: Iterable[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        tag = raw.strip().lower()
        if not tag:
            continue
        if len(tag) > MAX_TAG_LENGTH:
            raise MediaAssetValidationError(
                f"Tag '{tag[:20]}...' exceeds maximum length of {MAX_TAG_LENGTH} characters."
            )
        if tag in seen:
            continue
        seen.add(tag)
        normalized.append(tag)
    if len(normalized) > MAX_TAGS_COUNT:
        raise MediaAssetValidationError(
            f"At most {MAX_TAGS_COUNT} tags are allowed per media asset."
        )
    return normalized


def effective_rights_status(
    rights_status: MediaAssetRightsStatus | str,
    rights_expires_at: datetime | None,
    *,
    now: datetime | None = None,
) -> MediaAssetRightsStatus:
    status = (
        rights_status
        if isinstance(rights_status, MediaAssetRightsStatus)
        else MediaAssetRightsStatus(rights_status)
    )
    if status is MediaAssetRightsStatus.AUTHORIZED and rights_expires_at is not None:
        current = now or datetime.now(UTC)
        expires = (
            rights_expires_at.replace(tzinfo=UTC)
            if rights_expires_at.tzinfo is None
            else rights_expires_at
        )
        if expires <= current:
            return MediaAssetRightsStatus.EXPIRED
    return status


def check_asset_downloadable(
    *,
    storage_status: MediaAssetStorageStatus | str,
    review_verdict: MediaAssetReviewVerdict | str,
    rights_status: MediaAssetRightsStatus | str,
    rights_expires_at: datetime | None,
    now: datetime | None = None,
) -> tuple[bool, str | None]:
    storage = (
        storage_status
        if isinstance(storage_status, MediaAssetStorageStatus)
        else MediaAssetStorageStatus(storage_status)
    )
    if storage is MediaAssetStorageStatus.MISSING_ARTIFACT:
        return False, "MEDIA_ASSET_UNAVAILABLE"
    verdict = (
        review_verdict
        if isinstance(review_verdict, MediaAssetReviewVerdict)
        else MediaAssetReviewVerdict(review_verdict)
    )
    if verdict is not MediaAssetReviewVerdict.PASSED:
        return False, "MEDIA_ASSET_REVIEW_NOT_PASSED"
    effective_rights = effective_rights_status(rights_status, rights_expires_at, now=now)
    if effective_rights is not MediaAssetRightsStatus.AUTHORIZED:
        return False, "MEDIA_ASSET_RIGHTS_BLOCKED"
    return True, None


def check_asset_reusable(
    *,
    asset_kind: MediaAssetKind | str,
    storage_status: MediaAssetStorageStatus | str,
    review_verdict: MediaAssetReviewVerdict | str,
    rights_status: MediaAssetRightsStatus | str,
    rights_expires_at: datetime | None,
    archived_at: datetime | None,
    role: MediaAssetReuseRole | None = None,
    now: datetime | None = None,
) -> tuple[bool, str | None]:
    if archived_at is not None:
        return False, "MEDIA_ASSET_ARCHIVED"
    kind = (
        asset_kind
        if isinstance(asset_kind, MediaAssetKind)
        else MediaAssetKind(asset_kind)
    )
    if role is not None:
        allowed_kinds = REUSE_ROLE_ALLOWED_KINDS.get(role, frozenset())
        if kind not in allowed_kinds:
            return False, "MEDIA_ASSET_REUSE_INCOMPATIBLE"
    else:
        if kind not in (IMAGE_ASSET_KINDS | VIDEO_ASSET_KINDS):
            return False, "MEDIA_ASSET_REUSE_INCOMPATIBLE"
    return check_asset_downloadable(
        storage_status=storage_status,
        review_verdict=review_verdict,
        rights_status=rights_status,
        rights_expires_at=rights_expires_at,
        now=now,
    )


def default_reuse_role_for_kind(
    asset_kind: MediaAssetKind | str,
) -> MediaAssetReuseRole | None:
    kind = (
        asset_kind
        if isinstance(asset_kind, MediaAssetKind)
        else MediaAssetKind(asset_kind)
    )
    if kind in IMAGE_ASSET_KINDS:
        return MediaAssetReuseRole.KEYFRAME_REFERENCE
    if kind in VIDEO_ASSET_KINDS:
        return MediaAssetReuseRole.MOTION_REFERENCE
    return None


@dataclass(frozen=True, slots=True)
class MediaAssetAvailability:
    downloadable: bool
    download_block_reason: str | None
    reusable: bool
    reuse_block_reason: str | None
    default_reuse_role: MediaAssetReuseRole | None


def resolve_media_asset_availability(
    *,
    asset_kind: MediaAssetKind | str,
    storage_status: MediaAssetStorageStatus | str,
    review_verdict: MediaAssetReviewVerdict | str,
    rights_status: MediaAssetRightsStatus | str,
    rights_expires_at: datetime | None,
    archived_at: datetime | None,
    now: datetime | None = None,
    waiver_blocked: bool = False,
) -> MediaAssetAvailability:
    """Single shared availability & block-reason projection for media_assets and studio routes (OBS-07)."""
    downloadable, download_block = check_asset_downloadable(
        storage_status=storage_status,
        review_verdict=review_verdict,
        rights_status=rights_status,
        rights_expires_at=rights_expires_at,
        now=now,
    )
    default_role = default_reuse_role_for_kind(asset_kind)
    reusable, reuse_block = check_asset_reusable(
        asset_kind=asset_kind,
        storage_status=storage_status,
        review_verdict=review_verdict,
        rights_status=rights_status,
        rights_expires_at=rights_expires_at,
        archived_at=archived_at,
        role=default_role,
        now=now,
    )
    if waiver_blocked:
        downloadable = False
        download_block = download_block or "ARTIFACT_WAIVED_NOT_DELIVERABLE"
        reusable = False
        reuse_block = reuse_block or "ARTIFACT_WAIVED_NOT_DELIVERABLE"
    return MediaAssetAvailability(
        downloadable=downloadable,
        download_block_reason=download_block,
        reusable=reusable,
        reuse_block_reason=reuse_block,
        default_reuse_role=default_role,
    )


def _storage_status_from_sync(value: object) -> MediaAssetStorageStatus:
    if value == "local_only_degraded":
        return MediaAssetStorageStatus.LOCAL_ONLY_DEGRADED
    return MediaAssetStorageStatus.AVAILABLE


def _opt_str(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _opt_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _opt_float(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _opt_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _valid_sha_or_none(value: object) -> str | None:
    if isinstance(value, str) and is_valid_sha256(value):
        return value
    return None


def _safe_title(project_title: str, suffix: str) -> str:
    base = project_title.strip() or "未命名项目"
    full = f"{base} · {suffix}"
    encoded = full.encode("utf-8")
    if len(encoded) <= 500:
        return full
    return encoded[:497].decode("utf-8", errors="ignore") + "..."


def extract_step_asset_descriptors(
    project: VideoProject,
    step: VideoProjectStep,
    output: dict[str, Any],
) -> list[StepAssetDescriptor]:
    """Extract canonical media asset descriptors from a completed step output.

    Shared by both online VideoProjectWorker registration and the offline
    tools/ops/backfill_media_assets.py CLI so both paths stay 100% consistent.
    """
    data = output.get("data")
    if not isinstance(data, dict):
        return []
    provider = _opt_str(output.get("provider"))
    model = _opt_str(output.get("model"))
    storage_status = _storage_status_from_sync(data.get("storage_sync"))
    step_key = step.key.value
    descriptors: list[StepAssetDescriptor] = []

    if step.key in {StepKey.KEYFRAME_IMAGES, StepKey.THUMBNAIL_IMAGES}:
        images = data.get("images")
        if not isinstance(images, list):
            return []
        kind = (
            MediaAssetKind.KEYFRAME_IMAGE
            if step.key is StepKey.KEYFRAME_IMAGES
            else MediaAssetKind.THUMBNAIL_IMAGE
        )
        label = "关键帧" if kind is MediaAssetKind.KEYFRAME_IMAGE else "封面缩略图"
        for idx, item in enumerate(images):
            if not isinstance(item, dict):
                continue
            storage_path = _opt_str(item.get("storage_path"))
            if storage_path is None:
                continue
            descriptors.append(
                StepAssetDescriptor(
                    asset_kind=kind,
                    step_key=step_key,
                    artifact_index=idx,
                    object_key=storage_path,
                    mime_type=_opt_str(item.get("mime_type")) or "image/png",
                    title=_safe_title(project.title, f"{label} #{idx + 1}"),
                    sha256=_valid_sha_or_none(item.get("sha256")),
                    size_bytes=_opt_int(item.get("size_bytes")),
                    width=_opt_int(item.get("width")),
                    height=_opt_int(item.get("height")),
                    provider=provider,
                    model=model,
                    storage_status=_storage_status_from_sync(
                        item.get("storage_sync", data.get("storage_sync"))
                    ),
                )
            )
        return descriptors

    if step.key is StepKey.TTS_AUDIO:
        storage_path = _opt_str(data.get("storage_path"))
        if storage_path is None:
            return []
        descriptors.append(
            StepAssetDescriptor(
                asset_kind=MediaAssetKind.VOICEOVER_AUDIO,
                step_key=step_key,
                artifact_index=0,
                object_key=storage_path,
                mime_type=_opt_str(data.get("mime_type")) or "audio/mpeg",
                title=_safe_title(project.title, "配音音频"),
                sha256=_valid_sha_or_none(data.get("sha256")),
                size_bytes=_opt_int(data.get("size_bytes")),
                duration_seconds=_opt_float(data.get("duration_seconds")),
                has_audio=True,
                provider=provider,
                model=model,
                storage_status=storage_status,
            )
        )
        return descriptors

    if step.key is StepKey.SEEDANCE_CLIPS:
        storage_path = _opt_str(data.get("storage_path"))
        if storage_path is None:
            return []
        descriptors.append(
            StepAssetDescriptor(
                asset_kind=MediaAssetKind.VIDEO_CLIP,
                step_key=step_key,
                artifact_index=0,
                object_key=storage_path,
                mime_type=_opt_str(data.get("mime_type")) or "video/mp4",
                title=_safe_title(project.title, "视频片段"),
                sha256=_valid_sha_or_none(data.get("sha256")),
                size_bytes=_opt_int(data.get("size_bytes")),
                duration_seconds=_opt_float(data.get("duration_seconds")),
                width=_opt_int(data.get("width")),
                height=_opt_int(data.get("height")),
                has_audio=_opt_bool(data.get("has_audio")),
                provider=provider,
                model=model,
                storage_status=storage_status,
            )
        )
        return descriptors

    if step.key is StepKey.ASSEMBLE_FINAL:
        final_path = _opt_str(data.get("storage_path"))
        subtitle_path = _opt_str(data.get("subtitle_path"))
        subtitle_sha = _valid_sha_or_none(data.get("subtitle_sha256"))
        subtitle_size = _opt_int(data.get("subtitle_size_bytes"))
        extra_renditions: list[StepRenditionDescriptor] = []
        if subtitle_path is not None:
            extra_renditions.append(
                StepRenditionDescriptor(
                    rendition_role=AssetRenditionRole.SUBTITLE_SIDECAR,
                    object_key=subtitle_path,
                    mime_type="application/x-subrip",
                    sha256=subtitle_sha,
                    size_bytes=subtitle_size,
                    is_primary=False,
                )
            )
        if final_path is not None:
            descriptors.append(
                StepAssetDescriptor(
                    asset_kind=MediaAssetKind.FINAL_VIDEO,
                    step_key=step_key,
                    artifact_index=0,
                    object_key=final_path,
                    mime_type="video/mp4",
                    title=_safe_title(project.title, "最终成片"),
                    sha256=_valid_sha_or_none(data.get("sha256")),
                    size_bytes=_opt_int(data.get("size_bytes")),
                    duration_seconds=_opt_float(data.get("duration_seconds")),
                    width=_opt_int(data.get("width")),
                    height=_opt_int(data.get("height")),
                    has_audio=_opt_bool(data.get("has_audio")),
                    provider=provider,
                    model=model,
                    storage_status=storage_status,
                    extra_renditions=tuple(extra_renditions),
                )
            )
        if subtitle_path is not None:
            descriptors.append(
                StepAssetDescriptor(
                    asset_kind=MediaAssetKind.SUBTITLE_TRACK,
                    step_key=step_key,
                    artifact_index=0,
                    object_key=subtitle_path,
                    mime_type="application/x-subrip",
                    title=_safe_title(project.title, "字幕轨"),
                    sha256=subtitle_sha,
                    size_bytes=subtitle_size,
                    provider=provider,
                    model=model,
                    storage_status=storage_status,
                )
            )
        return descriptors

    return descriptors
