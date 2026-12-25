import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import resolve_session_tenant
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.adapters.media.magic import validate_video_dimensions, validate_video_magic
from app.adapters.storage.tenant_paths import tenant_project_relative_prefix
from app.domain.video.assets import AssetKind, StorageSyncState, VideoProjectAsset
from app.ports.media_intake import (
    DownloadedMedia,
    MediaProbe,
    MediaProbeError,
)
from app.ports.object_store import ObjectStore, ObjectStoreError

_READ_CHUNK = 1024 * 1024
LOGGER = logging.getLogger(__name__)
_SUFFIX_MIME = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".m4v": "video/x-m4v",
}
_MIME_SUFFIX = {mime: suffix for suffix, mime in _SUFFIX_MIME.items()}


class VideoProjectAssetError(Exception):
    code = "VIDEO_PROJECT_ASSET_ERROR"


class VideoProjectAssetNotFound(VideoProjectAssetError):
    code = "VIDEO_PROJECT_ASSET_NOT_FOUND"


class VideoProjectAssetInvalid(VideoProjectAssetError):
    code = "MEDIA_ASSET_INVALID"


class VideoProjectAssetTooLarge(VideoProjectAssetError):
    code = "MEDIA_ASSET_TOO_LARGE"


class VideoProjectAssetTypeUnsupported(VideoProjectAssetError):
    code = "MEDIA_ASSET_TYPE_UNSUPPORTED"


class UploadReader(Protocol):
    async def read(self, size: int = -1) -> bytes: ...


class VideoProjectAssetService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        probe: MediaProbe,
        output_root: Path,
        max_bytes: int,
        object_store: ObjectStore | None = None,
    ) -> None:
        self._repository = VideoProjectRepository(session)
        self._tenant_id = resolve_session_tenant(session)
        self._probe = probe
        self._output_root = output_root.resolve()
        self._max_bytes = max_bytes
        self._object_store = object_store

    async def add(
        self,
        project_id: UUID,
        *,
        kind: AssetKind,
        upload: UploadReader,
        filename: str | None,
        content_type: str | None,
    ) -> VideoProjectAsset:
        project = await self._repository.get(project_id)
        if project is None:
            raise VideoProjectAssetNotFound("The video project does not exist.")
        suffix, mime_type = _accepted_media_type(filename, content_type)
        source_dir = (
            self._output_root
            / tenant_project_relative_prefix(self._tenant_id, project_id)
            / "source"
        )
        source_dir.mkdir(parents=True, exist_ok=True)
        temporary = source_dir / f".upload-{uuid4().hex}"
        hasher = hashlib.sha256()
        header = b""
        size_bytes = 0
        try:
            with temporary.open("wb") as handle:
                while True:
                    chunk = await upload.read(_READ_CHUNK)
                    if not chunk:
                        break
                    if len(header) < 64:
                        header += chunk[: 64 - len(header)]
                    size_bytes += len(chunk)
                    if size_bytes > self._max_bytes:
                        raise VideoProjectAssetTooLarge(
                            "The media asset exceeds the configured size limit."
                        )
                    hasher.update(chunk)
                    handle.write(chunk)
            if size_bytes == 0:
                raise VideoProjectAssetInvalid("The uploaded media asset is empty.")
            try:
                validate_video_magic(suffix, header)
            except ValueError as exc:
                raise VideoProjectAssetInvalid(
                    "The uploaded file content does not match its declared video format."
                ) from exc
            sha256 = hasher.hexdigest()
            existing = await self._repository.find_asset_by_digest(
                project_id,
                kind,
                sha256,
            )
            if existing is not None:
                return existing
            try:
                probe = await self._probe.probe(
                    DownloadedMedia(
                        path=temporary,
                        sha256=sha256,
                        size_bytes=size_bytes,
                        mime_type=mime_type,
                    )
                )
            except MediaProbeError as exc:
                raise VideoProjectAssetInvalid(
                    "The uploaded file is not a readable video."
                ) from exc
            try:
                validate_video_dimensions(width=probe.width, height=probe.height)
            except ValueError as exc:
                raise VideoProjectAssetInvalid(str(exc)) from exc
            asset_id = uuid4()
            final_path = source_dir / f"{asset_id}{suffix}"
            temporary.replace(final_path)
            relative_storage_path = str(final_path.relative_to(self._output_root))
            storage_sync: StorageSyncState = "local_only"
            if self._object_store is not None:
                try:
                    await self._object_store.put_file(
                        relative_storage_path,
                        final_path,
                        content_type=mime_type,
                    )
                    storage_sync = (
                        "synced"
                        if getattr(self._object_store, "remote_enabled", True)
                        else "local_only"
                    )
                except ObjectStoreError as exc:
                    storage_sync = "local_only_degraded"
                    LOGGER.warning(
                        "asset object store sync failed; storage_sync=local_only_degraded",
                        extra={
                            "event": "object_store_sync_degraded",
                            "storage_sync": "local_only_degraded",
                            "project_id": str(project_id),
                            "asset_id": str(asset_id),
                            "relative_path": relative_storage_path,
                            "error_code": exc.code,
                            "error_detail": str(exc)[:500],
                        },
                    )
                    await self._repository.append_event(
                        project_id,
                        "video.project.storage_degraded",
                        {
                            "asset_id": str(asset_id),
                            "relative_path": relative_storage_path,
                            "storage_sync": "local_only_degraded",
                            "error_code": exc.code,
                            "error_detail": str(exc)[:500],
                        },
                    )
            asset = VideoProjectAsset(
                id=asset_id,
                project_id=project_id,
                kind=kind,
                storage_path=relative_storage_path,
                sha256=sha256,
                mime_type=mime_type,
                size_bytes=size_bytes,
                duration_seconds=probe.duration_seconds,
                width=probe.width,
                height=probe.height,
                video_codec=probe.video_codec,
                has_audio=probe.has_audio,
                created_at=datetime.now(UTC),
                storage_sync=storage_sync,
            )
            await self._repository.add_asset(asset)
            await self._repository.append_event(
                project_id,
                "video.project.asset_added",
                {
                    "kind": asset.kind.value,
                    "sha256": asset.sha256,
                    "duration_seconds": asset.duration_seconds,
                    "width": asset.width,
                    "height": asset.height,
                    "has_audio": asset.has_audio,
                    "storage_sync": storage_sync,
                },
            )
            return asset
        finally:
            if temporary.exists():
                temporary.unlink()


def _accepted_media_type(
    filename: str | None,
    content_type: str | None,
) -> tuple[str, str]:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in _SUFFIX_MIME:
        suffix = _MIME_SUFFIX.get((content_type or "").lower(), "")
    if not suffix:
        raise VideoProjectAssetTypeUnsupported("Upload an MP4, MOV, WEBM or M4V video asset.")
    normalized_type = (content_type or "").lower()
    if normalized_type and not (
        normalized_type.startswith("video/") or normalized_type == "application/octet-stream"
    ):
        raise VideoProjectAssetTypeUnsupported("The uploaded asset must be a video file.")
    return suffix, _SUFFIX_MIME[suffix]
