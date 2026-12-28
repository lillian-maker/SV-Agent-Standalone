"""Scoped short-lived direct uploads (local HMAC-signed PUT & COS presigned PUT) (B3 / AD-4)."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import shutil
import time
from collections.abc import AsyncIterator, Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.db.studio_models import DirectUploadRecord
from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION
from app.adapters.media.ffprobe import FfprobeMediaProbe
from app.adapters.media.magic import (
    sniff_video_container,
    validate_video_dimensions,
    validate_video_magic,
)
from app.adapters.storage.object_store import DualWriteObjectStore
from app.domain.identity.web_session import resolve_web_session_secrets
from app.ports.media_intake import DownloadedMedia, MediaProbeError
from app.settings import Settings, settings

LOGGER = logging.getLogger(__name__)

UPLOAD_EXPIRES_HEADER = "X-Upload-Expires"
UPLOAD_SIGNATURE_HEADER = "X-Upload-Signature"
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_EPHEMERAL_UPLOAD_SECRET: bytes = secrets.token_bytes(32)

IMAGE_MIME_TYPES: frozenset[str] = frozenset({"image/png", "image/jpeg", "image/webp"})
VIDEO_MIME_TYPES: frozenset[str] = frozenset({"video/mp4", "video/quicktime", "video/webm"})

_SUFFIX_BY_VIDEO_MIME: dict[str, str] = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
}
_EXPECTED_CONTAINER_BY_VIDEO_MIME: dict[str, str] = {
    "video/mp4": "isobmff",
    "video/quicktime": "isobmff",
    "video/webm": "ebml",
}


class DirectUploadError(Exception):
    def __init__(self, code: str, status: int, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.status = status
        self.detail = detail


@dataclass(frozen=True, slots=True)
class UploadInitResult:
    upload_id: UUID
    upload_url: str
    method: str
    required_headers: dict[str, str]
    max_size_bytes: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class UploadCompleteResult:
    upload_id: UUID
    verified: bool
    mime_type: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class DirectUploadCleanupResult:
    scanned: int
    expired_count: int
    deleted_files: int


@dataclass(frozen=True, slots=True)
class ReferenceVideoPurgeResult:
    scanned: int
    purged_count: int
    deferred_count: int
    timed_out_jobs: int
    deleted_files: int
    failed_deletes: int = 0


@dataclass(frozen=True, slots=True)
class StorageDeleteOutcome:
    ok: bool
    deleted_any: bool
    reason: str | None = None


def has_configured_upload_signing_secret(cfg: Settings | None = None) -> bool:
    """Return True when a durable signing secret is configured (session or resource ticket)."""
    target_cfg = settings if cfg is None else cfg
    if resolve_web_session_secrets(target_cfg):
        return True
    if target_cfg.resource_ticket_secret is not None:
        return bool(target_cfg.resource_ticket_secret.get_secret_value().strip())
    return False


def validate_direct_upload_signing_secret(cfg: Settings | None = None) -> None:
    """Fail closed in production when no persistent direct-upload signing secret is configured."""
    target_cfg = settings if cfg is None else cfg
    if target_cfg.environment == "production" and not has_configured_upload_signing_secret(
        target_cfg
    ):
        raise RuntimeError(
            "Direct upload signing secret is missing in production: configure "
            "REM_WEB_SESSION_SECRET or REM_RESOURCE_TICKET_SECRET."
        )


def _upload_signing_keys() -> tuple[bytes, ...]:
    secrets_list = resolve_web_session_secrets(settings)
    if secrets_list:
        return tuple(
            hmac.new(item, b"sv-studio:direct-upload:v1", hashlib.sha256).digest()
            for item in secrets_list
        )
    if settings.resource_ticket_secret is not None:
        raw = settings.resource_ticket_secret.get_secret_value().strip()
        if raw:
            return (
                hmac.new(
                    raw.encode("utf-8"),
                    b"sv-studio:direct-upload:v1",
                    hashlib.sha256,
                ).digest(),
            )
    validate_direct_upload_signing_secret(settings)
    return (_EPHEMERAL_UPLOAD_SECRET,)


def _sign_upload_payload(
    key: bytes,
    *,
    upload_id: UUID,
    tenant_id: UUID,
    object_key: str,
    content_type: str,
    max_size_bytes: int,
    expires_ts: int,
    nonce: str,
) -> str:
    msg = (
        f"upload:v1:{upload_id}:{tenant_id}:{object_key}:"
        f"{content_type.lower()}:{max_size_bytes}:{expires_ts}:{nonce}"
    ).encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def verify_upload_signature(
    record: DirectUploadRecord,
    *,
    expires_header: str | None,
    signature_header: str | None,
    now_ts: int | None = None,
) -> None:
    if not expires_header or not signature_header:
        raise DirectUploadError(
            "UPLOAD_SIGNATURE_INVALID",
            401,
            "Missing upload signature headers.",
        )
    try:
        expires_ts = int(expires_header.strip())
    except ValueError as exc:
        raise DirectUploadError(
            "UPLOAD_SIGNATURE_INVALID",
            401,
            "Invalid upload expiry header.",
        ) from exc

    presented = signature_header.strip().encode("utf-8")
    valid_sig = False
    for key in _upload_signing_keys():
        expected = _sign_upload_payload(
            key,
            upload_id=record.id,
            tenant_id=record.tenant_id,
            object_key=record.object_key,
            content_type=record.declared_content_type,
            max_size_bytes=record.max_size_bytes,
            expires_ts=expires_ts,
            nonce=record.signature_nonce,
        ).encode("utf-8")
        valid_sig = hmac.compare_digest(presented, expected) or valid_sig
    if not valid_sig:
        raise DirectUploadError(
            "UPLOAD_SIGNATURE_INVALID",
            401,
            "Upload signature is invalid.",
        )
    current = int(time.time()) if now_ts is None else now_ts
    if expires_ts < current or record.expires_at <= datetime.fromtimestamp(current, tz=UTC):
        raise DirectUploadError(
            "UPLOAD_EXPIRED",
            422,
            "Upload ticket has expired.",
        )


def _sanitize_filename(raw: str) -> str:
    base = Path(raw).name.strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        return "upload.bin"
    return cleaned[:120]


def sniff_image_mime(header: bytes) -> str | None:
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    return None


def _allowed_mime_and_cap(purpose: str, content_type: str) -> int:
    ct = content_type.strip().lower()
    if purpose == "product_image":
        if ct not in IMAGE_MIME_TYPES:
            raise DirectUploadError(
                "UPLOAD_TYPE_UNSUPPORTED",
                422,
                "Only PNG, JPEG, and WebP images are supported for product photos.",
            )
        return settings.studio_upload_image_max_bytes
    if purpose == "reference_video":
        if ct not in VIDEO_MIME_TYPES:
            raise DirectUploadError(
                "UPLOAD_TYPE_UNSUPPORTED",
                422,
                "Only MP4, MOV, and WebM videos are supported.",
            )
        return settings.studio_upload_video_max_bytes
    if purpose == "shot_media":
        if ct in IMAGE_MIME_TYPES:
            return settings.studio_upload_image_max_bytes
        if ct in VIDEO_MIME_TYPES:
            return settings.studio_upload_video_max_bytes
        raise DirectUploadError(
            "UPLOAD_TYPE_UNSUPPORTED",
            422,
            "Unsupported media type for shot upload.",
        )
    raise DirectUploadError(
        "UPLOAD_TYPE_UNSUPPORTED",
        422,
        "Unsupported upload purpose.",
    )


async def initiate_direct_upload(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    filename: str,
    content_type: str,
    size_bytes: int,
    purpose: str,
    object_store: DualWriteObjectStore,
    now: datetime | None = None,
) -> UploadInitResult:
    norm_ct = content_type.strip().lower()
    max_bytes = _allowed_mime_and_cap(purpose, norm_ct)
    if size_bytes < 1 or size_bytes > max_bytes:
        raise DirectUploadError(
            "UPLOAD_TOO_LARGE",
            413,
            f"Declared file size ({size_bytes} bytes) exceeds limit ({max_bytes} bytes).",
        )

    current = now or datetime.now(UTC)
    ttl = settings.studio_upload_ttl_seconds
    expires_at = current + timedelta(seconds=ttl)
    upload_id = uuid4()
    safe_name = _sanitize_filename(filename)
    object_key = f"tenants/{tenant_id}/uploads/{upload_id}/{safe_name}"
    nonce = secrets.token_hex(16)
    backend = "cos" if object_store.remote_enabled and object_store._remote is not None else "local"

    record = DirectUploadRecord(
        id=upload_id,
        tenant_id=tenant_id,
        object_key=object_key,
        filename=safe_name,
        declared_content_type=norm_ct,
        declared_size_bytes=size_bytes,
        max_size_bytes=max_bytes,
        purpose=purpose,
        storage_backend=backend,
        signature_nonce=nonce,
        status="initiated",
        expires_at=expires_at,
        created_at=current,
        updated_at=current,
    )
    session.add(record)
    await session.flush()

    if backend == "cos" and object_store._remote is not None:
        upload_url = object_store._remote.presign_put(
            object_key,
            content_type=norm_ct,
            ttl_seconds=ttl,
            raw_key=True,
        )
        headers = {"Content-Type": norm_ct}
    else:
        exp_ts = int(expires_at.timestamp())
        sig = _sign_upload_payload(
            _upload_signing_keys()[0],
            upload_id=upload_id,
            tenant_id=tenant_id,
            object_key=object_key,
            content_type=norm_ct,
            max_size_bytes=max_bytes,
            expires_ts=exp_ts,
            nonce=nonce,
        )
        upload_url = f"/api/v1/uploads/{upload_id}/content"
        headers = {
            "Content-Type": norm_ct,
            UPLOAD_EXPIRES_HEADER: str(exp_ts),
            UPLOAD_SIGNATURE_HEADER: sig,
        }

    return UploadInitResult(
        upload_id=upload_id,
        upload_url=upload_url,
        method="PUT",
        required_headers=headers,
        max_size_bytes=max_bytes,
        expires_at=expires_at,
    )


WRITABLE_UPLOAD_STATUSES: frozenset[str] = frozenset({"initiated", "uploaded"})


async def get_upload_for_signature_put(
    session: AsyncSession,
    upload_id: UUID,
    *,
    for_update: bool = False,
) -> DirectUploadRecord | None:
    """System-scoped lookup for self-guarded PUT endpoint (signature proves ownership)."""
    stmt = (
        select(DirectUploadRecord)
        .where(DirectUploadRecord.id == upload_id)
        .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
    )
    if for_update:
        stmt = stmt.with_for_update()
    return await session.scalar(stmt)


async def get_verified_upload_for_tenant(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    upload_id: UUID,
) -> DirectUploadRecord | None:
    """Return a direct upload strictly when owned by tenant_id and status=='verified'."""
    return await session.scalar(
        select(DirectUploadRecord).where(
            DirectUploadRecord.id == upload_id,
            DirectUploadRecord.tenant_id == tenant_id,
            DirectUploadRecord.status == "verified",
        )
    )


async def stage_local_upload_stream(
    record: DirectUploadRecord,
    *,
    body_stream: AsyncIterator[bytes],
    declared_content_type: str | None,
    output_root: Path,
) -> tuple[Path, Path, int]:
    """Stream upload body into a unique temp file without touching the final target path."""
    norm_header_ct = (declared_content_type or "").split(";", 1)[0].strip().lower()
    if norm_header_ct != record.declared_content_type:
        raise DirectUploadError(
            "UPLOAD_CONTENT_MISMATCH",
            422,
            "Content-Type header does not match declared upload type.",
        )

    expected_prefix = f"tenants/{record.tenant_id}/uploads/{record.id}/"
    if not record.object_key.startswith(expected_prefix):
        raise DirectUploadError(
            "UPLOAD_OBJECT_KEY_FORBIDDEN",
            403,
            "Upload object key violates tenant isolation boundary.",
        )

    resolved_root = output_root.resolve()
    target = (resolved_root / record.object_key).resolve()
    if not target.is_relative_to(resolved_root):
        raise DirectUploadError(
            "UPLOAD_OBJECT_KEY_FORBIDDEN",
            403,
            "Upload object key escapes storage root.",
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".tmp-{uuid4().hex}"
    received = 0
    try:
        with tmp_path.open("wb") as sink:
            async for chunk in body_stream:
                if not chunk:
                    continue
                received += len(chunk)
                if received > record.max_size_bytes:
                    raise DirectUploadError(
                        "UPLOAD_TOO_LARGE",
                        413,
                        f"Uploaded payload exceeds limit ({record.max_size_bytes} bytes).",
                    )
                sink.write(chunk)
        if received < 1:
            raise DirectUploadError(
                "UPLOAD_CONTENT_MISSING",
                422,
                "Uploaded body cannot be empty.",
            )
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path, target, received


def commit_staged_local_upload(tmp_path: Path, target_path: Path) -> None:
    """Atomically promote a staged temp file into place while caller holds FOR UPDATE lock."""
    tmp_path.replace(target_path)


async def _delete_upload_object_strict(
    record: DirectUploadRecord,
    *,
    object_store: DualWriteObjectStore | None,
    output_root: Path,
) -> StorageDeleteOutcome:
    """Delete remote (COS) first, then local cached object; reports failures explicitly."""
    if record.status == "verified":
        return StorageDeleteOutcome(ok=False, deleted_any=False, reason="still_verified")
    expected_prefix = f"tenants/{record.tenant_id}/uploads/{record.id}/"
    if not record.object_key.startswith(expected_prefix):
        return StorageDeleteOutcome(ok=False, deleted_any=False, reason="invalid_object_key")

    deleted = False
    remote = object_store._remote if object_store is not None and object_store.remote_enabled else None
    if remote is not None:
        key = remote.object_key(record.object_key, raw_key=True)
        uri_path = "/" + quote(key, safe="/-_.~")
        authorization, _ = remote._sign("delete", uri_path, ttl_seconds=120)
        headers = {"Host": remote.host, "Authorization": authorization}
        url = f"{remote.base_url}{uri_path}"
        try:
            if remote._client is not None:
                response = await remote._client.delete(url, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
                    response = await client.delete(url, headers=headers)
            if response.status_code in {200, 204, 404}:
                deleted = True
            else:
                LOGGER.warning(
                    "direct upload remote delete returned HTTP %s upload_id=%s",
                    response.status_code,
                    record.id,
                )
                return StorageDeleteOutcome(
                    ok=False,
                    deleted_any=False,
                    reason=f"cos_http_{response.status_code}",
                )
        except httpx.HTTPError as exc:
            LOGGER.warning(
                "direct upload remote delete failed upload_id=%s error_type=%s",
                record.id,
                type(exc).__name__,
            )
            return StorageDeleteOutcome(
                ok=False,
                deleted_any=False,
                reason=f"cos_{type(exc).__name__}",
            )

    resolved_root = output_root.resolve()
    target = (resolved_root / record.object_key).resolve()
    if target.is_relative_to(resolved_root):
        if target.is_file():
            try:
                target.unlink(missing_ok=True)
                deleted = True
            except OSError as exc:
                LOGGER.warning(
                    "direct upload local delete failed upload_id=%s error_type=%s",
                    record.id,
                    type(exc).__name__,
                )
                return StorageDeleteOutcome(
                    ok=False,
                    deleted_any=deleted,
                    reason=f"local_{type(exc).__name__}",
                )
        if target.parent.is_dir() and record.status in {"rejected", "expired", "purging", "purged"}:
            for leftover in target.parent.glob(".tmp-*"):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                target.parent.rmdir()
            except OSError:
                pass

    return StorageDeleteOutcome(ok=True, deleted_any=deleted)


async def _delete_upload_object(
    record: DirectUploadRecord,
    *,
    object_store: DualWriteObjectStore | None,
    output_root: Path,
) -> bool:
    """Delete a rejected or expired upload object. Never deletes a verified upload."""
    outcome = await _delete_upload_object_strict(
        record,
        object_store=object_store,
        output_root=output_root,
    )
    return outcome.deleted_any


async def _reject_and_delete(
    session: AsyncSession,
    record: DirectUploadRecord,
    *,
    status_value: str,
    current: datetime,
    object_store: DualWriteObjectStore | None,
    output_root: Path,
) -> None:
    record.status = status_value
    record.updated_at = current
    await session.flush()
    await _delete_upload_object(
        record,
        object_store=object_store,
        output_root=output_root,
    )


async def cleanup_expired_direct_uploads(
    session: AsyncSession,
    *,
    output_root: Path,
    object_store: DualWriteObjectStore | None = None,
    now: datetime | None = None,
    batch_size: int = 100,
) -> DirectUploadCleanupResult:
    """Mark expired incomplete uploads and delete their storage objects (commit-free).

    Strictly ignores rows with ``status == 'verified'``.
    """
    current = now or datetime.now(UTC)
    stmt = (
        select(DirectUploadRecord)
        .where(
            DirectUploadRecord.status.in_(("initiated", "uploaded")),
            DirectUploadRecord.expires_at <= current,
        )
        .order_by(DirectUploadRecord.expires_at.asc())
        .limit(max(1, batch_size))
        .with_for_update(skip_locked=True)
        .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
    )
    rows = list(await session.scalars(stmt))
    expired_count = 0
    deleted_files = 0
    for record in rows:
        if record.status == "verified":
            continue
        rec_id = record.id
        rec_tenant_id = record.tenant_id
        rec_object_key = record.object_key
        updated_id = await session.scalar(
            update(DirectUploadRecord)
            .where(
                DirectUploadRecord.id == rec_id,
                DirectUploadRecord.status.in_(("initiated", "uploaded")),
            )
            .values(status="expired", updated_at=current)
            .returning(DirectUploadRecord.id)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        if updated_id is None:
            continue
        expired_count += 1
        # Keep the SQLAlchemy ORM row clean so commit never triggers single-tenant before_flush.
        detached = DirectUploadRecord(
            id=rec_id,
            tenant_id=rec_tenant_id,
            object_key=rec_object_key,
            status="expired",
        )
        if await _delete_upload_object(
            detached,
            object_store=object_store,
            output_root=output_root,
        ):
            deleted_files += 1
    return DirectUploadCleanupResult(
        scanned=len(rows),
        expired_count=expired_count,
        deleted_files=deleted_files,
    )


async def reconcile_expired_direct_uploads(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    output_root: Path | None = None,
    object_store: DualWriteObjectStore | None = None,
    now: datetime | None = None,
    batch_size: int = 100,
) -> DirectUploadCleanupResult:
    """Transactional entrypoint for worker reconciler and operator cleanup CLI."""
    root = (output_root or Path(settings.video_project_output_dir)).resolve()
    async with session_factory() as session, session.begin():
        return await cleanup_expired_direct_uploads(
            session,
            output_root=root,
            object_store=object_store,
            now=now,
            batch_size=batch_size,
        )


_RAW_FINGERPRINT_KEYS: frozenset[str] = frozenset(
    {"raw_transcript", "raw_ocr", "ocr_text", "normalized_hint", "summary", "text_segments"}
)


async def _scrub_purged_job_raw_fields(
    session: AsyncSession,
    *,
    upload_id: UUID,
    current: datetime,
) -> None:
    """Remove any residual raw text keys from job.source_fingerprints while keeping hashes."""
    from app.adapters.db.viral_replication_models import ViralReplicationJobRecord

    jobs = list(
        await session.scalars(
            select(ViralReplicationJobRecord)
            .where(ViralReplicationJobRecord.reference_upload_id == upload_id)
            .with_for_update(skip_locked=True)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
    )
    for job in jobs:
        fps = dict(job.source_fingerprints or {})
        changed = False
        for key in list(fps.keys()):
            if key in _RAW_FINGERPRINT_KEYS:
                fps.pop(key, None)
                changed = True
        candidates = fps.get("claim_candidates")
        if isinstance(candidates, list):
            cleaned_candidates = []
            for item in candidates:
                if isinstance(item, dict) and any(k in item for k in _RAW_FINGERPRINT_KEYS):
                    cleaned_candidates.append(
                        {k: v for k, v in item.items() if k not in _RAW_FINGERPRINT_KEYS}
                    )
                    changed = True
                else:
                    cleaned_candidates.append(item)
            fps["claim_candidates"] = cleaned_candidates
        if changed:
            await session.execute(
                update(ViralReplicationJobRecord)
                .where(ViralReplicationJobRecord.id == job.id)
                .values(source_fingerprints=fps, updated_at=current)
                .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            )


async def _prepare_one_reference_purge(
    session: AsyncSession,
    *,
    rec_id: UUID,
    current: datetime,
    defer_hours: int,
) -> tuple[str, DirectUploadRecord | None, int]:
    """Lock one due reference_video upload, handle defer/timeout with skip_locked, mark purging.

    Returns (outcome, detached_record_for_delete, timed_out_job_count).
    outcome in {"skip", "deferred", "ready"}.
    """
    from app.adapters.db.tenant_guard import tenant_scope
    from app.adapters.db.viral_replication_models import ViralReplicationJobRecord
    from app.application.points_ledger import PointsLedgerService

    record = await session.scalar(
        select(DirectUploadRecord)
        .where(
            DirectUploadRecord.id == rec_id,
            DirectUploadRecord.purpose == "reference_video",
            DirectUploadRecord.status.in_(("verified", "purging")),
            DirectUploadRecord.purge_after.is_not(None),
            DirectUploadRecord.purge_after <= current,
        )
        .with_for_update(skip_locked=True)
        .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
    )
    if record is None:
        return "skip", None, 0

    assert record.purge_after is not None
    rec_tenant_id = record.tenant_id
    rec_object_key = record.object_key
    rec_purge_after = record.purge_after

    active_ids = list(
        await session.scalars(
            select(ViralReplicationJobRecord.id)
            .where(
                ViralReplicationJobRecord.reference_upload_id == rec_id,
                ViralReplicationJobRecord.status == "decomposing",
            )
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
    )
    max_deadline = rec_purge_after + timedelta(hours=max(1, defer_hours))
    if active_ids and current < max_deadline:
        await session.execute(
            update(DirectUploadRecord)
            .where(DirectUploadRecord.id == rec_id)
            .values(purge_deferred_until=max_deadline, updated_at=current)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        return "deferred", None, 0

    timed_out_jobs = 0
    if active_ids:
        active_jobs = list(
            await session.scalars(
                select(ViralReplicationJobRecord)
                .where(
                    ViralReplicationJobRecord.reference_upload_id == rec_id,
                    ViralReplicationJobRecord.status == "decomposing",
                )
                .with_for_update(skip_locked=True)
                .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            )
        )
        if len(active_jobs) < len(active_ids):
            # Another worker holds a job lock; skip without blocking the reconciler loop.
            return "skip", None, 0
        with tenant_scope(rec_tenant_id):
            ledger = PointsLedgerService(session, tenant_id=rec_tenant_id)
            for job in active_jobs:
                if job.decompose_reservation_id is not None:
                    try:
                        await ledger.release(
                            reservation_id=job.decompose_reservation_id,
                            outcome="released",
                            reason_code="REFERENCE_VIDEO_PURGED_TIMEOUT",
                        )
                    except Exception:
                        LOGGER.warning(
                            "purge timeout reservation release skipped job_id=%s",
                            job.id,
                            exc_info=True,
                        )
                await session.execute(
                    update(ViralReplicationJobRecord)
                    .where(ViralReplicationJobRecord.id == job.id)
                    .values(
                        status="failed",
                        error_code="REFERENCE_VIDEO_PURGED_TIMEOUT",
                        error_detail="Reference video exceeded max purge deferral while decomposing.",
                        updated_at=current,
                    )
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
                timed_out_jobs += 1

    await _scrub_purged_job_raw_fields(session, upload_id=rec_id, current=current)
    await session.execute(
        update(DirectUploadRecord)
        .where(
            DirectUploadRecord.id == rec_id,
            DirectUploadRecord.purpose == "reference_video",
            DirectUploadRecord.status.in_(("verified", "purging")),
        )
        .values(status="purging", updated_at=current)
        .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
    )
    detached = DirectUploadRecord(
        id=rec_id,
        tenant_id=rec_tenant_id,
        object_key=rec_object_key,
        status="purging",
    )
    return "ready", detached, timed_out_jobs


async def purge_expired_reference_videos(
    session: AsyncSession,
    *,
    output_root: Path,
    object_store: DualWriteObjectStore | None = None,
    now: datetime | None = None,
    batch_size: int = 100,
    max_defer_hours: int | None = None,
) -> ReferenceVideoPurgeResult:
    """Purge ONLY purpose='reference_video' uploads past retention (B7 / Q-C2).

    - Never touches product_image or shot_media uploads.
    - Defers purge while linked jobs are actively 'decomposing' up to max_defer_hours.
    - Uses skip_locked on job rows so active workers never block the reconciler loop.
    - Only transitions to 'purged' after storage deletion succeeds; failures stay 'verified'
      for retry and increment sv_agent_reference_video_purge_failures_total.
    """
    from app.observability.metrics import METRICS_REGISTRY

    current = now or datetime.now(UTC)
    defer_hours = (
        settings.reference_video_purge_max_defer_hours
        if max_defer_hours is None
        else max_defer_hours
    )
    candidate_ids = list(
        await session.scalars(
            select(DirectUploadRecord.id)
            .where(
                DirectUploadRecord.purpose == "reference_video",
                DirectUploadRecord.status.in_(("verified", "purging")),
                DirectUploadRecord.purge_after.is_not(None),
                DirectUploadRecord.purge_after <= current,
            )
            .order_by(DirectUploadRecord.purge_after.asc())
            .limit(max(1, batch_size))
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
    )
    purged_count = 0
    deferred_count = 0
    timed_out_jobs = 0
    deleted_files = 0
    failed_deletes = 0

    for rec_id in candidate_ids:
        outcome, detached, timed_out = await _prepare_one_reference_purge(
            session,
            rec_id=rec_id,
            current=current,
            defer_hours=defer_hours,
        )
        timed_out_jobs += timed_out
        if outcome == "skip":
            continue
        if outcome == "deferred":
            deferred_count += 1
            continue
        assert detached is not None
        del_outcome = await _delete_upload_object_strict(
            detached,
            object_store=object_store,
            output_root=output_root,
        )
        if not del_outcome.ok:
            await session.execute(
                update(DirectUploadRecord)
                .where(
                    DirectUploadRecord.id == rec_id,
                    DirectUploadRecord.status == "purging",
                )
                .values(status="verified", updated_at=current)
                .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            )
            METRICS_REGISTRY.inc_reference_video_purge_failure(
                reason=del_outcome.reason or "unknown"
            )
            failed_deletes += 1
            continue
        await session.execute(
            update(DirectUploadRecord)
            .where(
                DirectUploadRecord.id == rec_id,
                DirectUploadRecord.purpose == "reference_video",
                DirectUploadRecord.status == "purging",
            )
            .values(status="purged", purged_at=current, updated_at=current)
            .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
        )
        purged_count += 1
        if del_outcome.deleted_any:
            deleted_files += 1

    return ReferenceVideoPurgeResult(
        scanned=len(candidate_ids),
        purged_count=purged_count,
        deferred_count=deferred_count,
        timed_out_jobs=timed_out_jobs,
        deleted_files=deleted_files,
        failed_deletes=failed_deletes,
    )


async def reconcile_expired_reference_videos(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    output_root: Path | None = None,
    object_store: DualWriteObjectStore | None = None,
    now: datetime | None = None,
    batch_size: int = 100,
    max_defer_hours: int | None = None,
) -> ReferenceVideoPurgeResult:
    """Two-phase transactional entrypoint for worker reconciler and operator purge CLI.

    Phase 1 (Tx 1): commit 'purging' (and handle deferral/timeout with skip_locked).
    Outside Tx: delete remote (COS) then local object bytes.
    Phase 2 (Tx 2): mark 'purged' on success; revert to 'verified' and emit alert metric on failure.
    """
    from app.observability.metrics import METRICS_REGISTRY

    root = (output_root or Path(settings.video_project_output_dir)).resolve()
    current = now or datetime.now(UTC)
    defer_hours = (
        settings.reference_video_purge_max_defer_hours
        if max_defer_hours is None
        else max_defer_hours
    )

    async with session_factory() as session:
        candidate_ids = list(
            await session.scalars(
                select(DirectUploadRecord.id)
                .where(
                    DirectUploadRecord.purpose == "reference_video",
                    DirectUploadRecord.status.in_(("verified", "purging")),
                    DirectUploadRecord.purge_after.is_not(None),
                    DirectUploadRecord.purge_after <= current,
                )
                .order_by(DirectUploadRecord.purge_after.asc())
                .limit(max(1, batch_size))
                .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            )
        )

    purged_count = 0
    deferred_count = 0
    timed_out_jobs = 0
    deleted_files = 0
    failed_deletes = 0

    for rec_id in candidate_ids:
        async with session_factory() as session, session.begin():
            outcome, detached, timed_out = await _prepare_one_reference_purge(
                session,
                rec_id=rec_id,
                current=current,
                defer_hours=defer_hours,
            )
        timed_out_jobs += timed_out
        if outcome == "skip":
            continue
        if outcome == "deferred":
            deferred_count += 1
            continue
        assert detached is not None

        del_outcome = await _delete_upload_object_strict(
            detached,
            object_store=object_store,
            output_root=root,
        )
        async with session_factory() as session, session.begin():
            if not del_outcome.ok:
                await session.execute(
                    update(DirectUploadRecord)
                    .where(
                        DirectUploadRecord.id == rec_id,
                        DirectUploadRecord.status == "purging",
                    )
                    .values(status="verified", updated_at=current)
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
                METRICS_REGISTRY.inc_reference_video_purge_failure(
                    reason=del_outcome.reason or "unknown"
                )
                failed_deletes += 1
            else:
                await session.execute(
                    update(DirectUploadRecord)
                    .where(
                        DirectUploadRecord.id == rec_id,
                        DirectUploadRecord.purpose == "reference_video",
                        DirectUploadRecord.status == "purging",
                    )
                    .values(status="purged", purged_at=current, updated_at=current)
                    .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
                )
                purged_count += 1
                if del_outcome.deleted_any:
                    deleted_files += 1

    return ReferenceVideoPurgeResult(
        scanned=len(candidate_ids),
        purged_count=purged_count,
        deferred_count=deferred_count,
        timed_out_jobs=timed_out_jobs,
        deleted_files=deleted_files,
        failed_deletes=failed_deletes,
    )


async def complete_direct_upload(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    upload_id: UUID,
    expected_sha256: str | None,
    object_store: DualWriteObjectStore,
    output_root: Path,
    now: datetime | None = None,
) -> UploadCompleteResult:
    current = now or datetime.now(UTC)
    record = await session.scalar(
        select(DirectUploadRecord)
        .where(
            DirectUploadRecord.id == upload_id,
            DirectUploadRecord.tenant_id == tenant_id,
        )
        .with_for_update()
    )
    if record is None:
        raise DirectUploadError("UPLOAD_NOT_FOUND", 404, "Upload record was not found.")

    expected_prefix = f"tenants/{tenant_id}/uploads/{upload_id}/"
    if not record.object_key.startswith(expected_prefix):
        raise DirectUploadError(
            "UPLOAD_OBJECT_KEY_FORBIDDEN",
            403,
            "Upload object key violates tenant isolation boundary.",
        )

    if record.expires_at <= current and record.status != "verified":
        await _reject_and_delete(
            session,
            record,
            status_value="expired",
            current=current,
            object_store=object_store,
            output_root=output_root,
        )
        raise DirectUploadError("UPLOAD_EXPIRED", 422, "Upload ticket has expired.")

    if record.status == "verified" and record.sha256 and record.verified_mime_type and record.actual_size_bytes:
        return UploadCompleteResult(
            upload_id=record.id,
            verified=True,
            mime_type=record.verified_mime_type,
            size_bytes=int(record.actual_size_bytes),
            sha256=record.sha256,
        )

    materialized = await object_store.materialize(record.object_key)
    if materialized is None or not materialized.is_file():
        local_fallback = (output_root / record.object_key).resolve()
        if local_fallback.is_relative_to(output_root.resolve()) and local_fallback.is_file():
            materialized = local_fallback
        else:
            raise DirectUploadError(
                "UPLOAD_CONTENT_MISSING",
                422,
                "Uploaded object was not found in storage.",
            )

    actual_size = materialized.stat().st_size
    if actual_size < 1:
        await _reject_and_delete(
            session,
            record,
            status_value="rejected",
            current=current,
            object_store=object_store,
            output_root=output_root,
        )
        raise DirectUploadError("UPLOAD_CONTENT_MISSING", 422, "Uploaded file is empty.")
    if actual_size > record.max_size_bytes:
        await _reject_and_delete(
            session,
            record,
            status_value="rejected",
            current=current,
            object_store=object_store,
            output_root=output_root,
        )
        raise DirectUploadError(
            "UPLOAD_TOO_LARGE",
            413,
            f"Actual object size ({actual_size} bytes) exceeds limit ({record.max_size_bytes} bytes).",
        )

    digest = hashlib.sha256()
    header = b""
    with materialized.open("rb") as handle:
        header = handle.read(64)
        digest.update(header)
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    actual_sha = digest.hexdigest()

    if expected_sha256 is not None and not hmac.compare_digest(actual_sha, expected_sha256.lower()):
        await _reject_and_delete(
            session,
            record,
            status_value="rejected",
            current=current,
            object_store=object_store,
            output_root=output_root,
        )
        raise DirectUploadError(
            "UPLOAD_CONTENT_MISMATCH",
            422,
            "Uploaded file checksum does not match expected_sha256.",
        )

    declared_ct = record.declared_content_type
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None

    if declared_ct in IMAGE_MIME_TYPES:
        detected = sniff_image_mime(header)
        if detected != declared_ct:
            await _reject_and_delete(
                session,
                record,
                status_value="rejected",
                current=current,
                object_store=object_store,
                output_root=output_root,
            )
            raise DirectUploadError(
                "UPLOAD_CONTENT_MISMATCH",
                422,
                "Actual image content does not match declared MIME type.",
            )
    elif declared_ct in VIDEO_MIME_TYPES:
        expected_container = _EXPECTED_CONTAINER_BY_VIDEO_MIME[declared_ct]
        detected_container = sniff_video_container(header)
        if detected_container != expected_container:
            await _reject_and_delete(
                session,
                record,
                status_value="rejected",
                current=current,
                object_store=object_store,
                output_root=output_root,
            )
            raise DirectUploadError(
                "UPLOAD_CONTENT_MISMATCH",
                422,
                "Actual video container does not match declared format.",
            )
        suffix = _SUFFIX_BY_VIDEO_MIME[declared_ct]
        try:
            validate_video_magic(suffix, header)
        except ValueError as exc:
            await _reject_and_delete(
                session,
                record,
                status_value="rejected",
                current=current,
                object_store=object_store,
                output_root=output_root,
            )
            raise DirectUploadError("UPLOAD_CONTENT_MISMATCH", 422, str(exc)) from exc
        if shutil.which("ffprobe") is not None:
            try:
                probed = await FfprobeMediaProbe().probe(
                    DownloadedMedia(
                        path=materialized,
                        sha256=actual_sha,
                        size_bytes=actual_size,
                        mime_type=declared_ct,
                    )
                )
                validate_video_dimensions(
                    width=probed.width,
                    height=probed.height,
                    fps=None,
                )
                width = probed.width
                height = probed.height
                duration_seconds = probed.duration_seconds
            except (MediaProbeError, ValueError) as exc:
                await _reject_and_delete(
                    session,
                    record,
                    status_value="rejected",
                    current=current,
                    object_store=object_store,
                    output_root=output_root,
                )
                raise DirectUploadError("UPLOAD_CONTENT_MISMATCH", 422, str(exc)) from exc
        elif settings.environment == "production":
            raise DirectUploadError(
                "DEPENDENCY_UNAVAILABLE",
                503,
                "Video verification requires ffprobe in production.",
            )
    else:
        await _reject_and_delete(
            session,
            record,
            status_value="rejected",
            current=current,
            object_store=object_store,
            output_root=output_root,
        )
        raise DirectUploadError(
            "UPLOAD_TYPE_UNSUPPORTED",
            422,
            "Unsupported declared media type.",
        )

    record.status = "verified"
    record.actual_size_bytes = actual_size
    record.verified_mime_type = declared_ct
    record.sha256 = actual_sha
    record.width = width
    record.height = height
    record.duration_seconds = duration_seconds
    record.verified_at = current
    if record.purpose == "reference_video":
        record.purge_after = current + timedelta(days=settings.reference_video_retention_days)
    record.updated_at = current
    await session.flush()
    return UploadCompleteResult(
        upload_id=record.id,
        verified=True,
        mime_type=declared_ct,
        size_bytes=actual_size,
        sha256=actual_sha,
    )


async def require_verified_uploads(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    upload_ids: Collection[UUID],
    allowed_purposes: frozenset[str] | None = None,
) -> list[DirectUploadRecord]:
    """Strictly require every referenced upload to belong to tenant and be status='verified'."""
    if not upload_ids:
        return []
    unique_ids = list(dict.fromkeys(upload_ids))
    records = list(
        await session.scalars(
            select(DirectUploadRecord).where(
                DirectUploadRecord.tenant_id == tenant_id,
                DirectUploadRecord.id.in_(unique_ids),
            )
        )
    )
    by_id = {rec.id: rec for rec in records}
    ordered: list[DirectUploadRecord] = []
    for uid in unique_ids:
        rec = by_id.get(uid)
        if rec is None or rec.status != "verified":
            raise DirectUploadError(
                "UPLOAD_NOT_VERIFIED",
                422,
                f"Upload {uid} is missing or has not passed verification.",
            )
        if allowed_purposes is not None and rec.purpose not in allowed_purposes:
            raise DirectUploadError(
                "UPLOAD_TYPE_UNSUPPORTED",
                422,
                f"Upload {uid} purpose ({rec.purpose}) is not allowed here.",
            )
        ordered.append(rec)
    return ordered
