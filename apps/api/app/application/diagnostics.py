"""User-initiated, locally redacted diagnostic bundle export (D-83 / TECH-023 / TODO-P2-04).

Strictly enforces:
- Zero outbound HTTP calls during export (reads cached status for remote probes).
- Strict top-level field whitelist aligned with Q1=A (Soul §8 core + 4 server extensions).
- `config_presence` emits strictly booleans (never configuration values).
- Tenant-scoped `error_codes` (24h aggregates) and `recent_events` (<=100 event_type + timestamp only).
- Full validation through M1-6 `assert_safe_projection_value`.
- Temp ZIP cleanup on every error path (TECH-020 discipline).
"""

from __future__ import annotations

import json
import os
import platform
import re
import tempfile
import zipfile
from collections import Counter
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import (
    JobEventRecord,
    JobRecord,
    OutboxEventRecord,
)
from app.adapters.db.video_project_models import (
    VideoProjectEventRecord,
    VideoProjectOutboxEventRecord,
    VideoProjectRecord,
    WorkerDeadLetterRecord,
)
from app.api.health import _ReadinessCacheState, load_alembic_revision_graph
from app.application.provider_credential_factory import build_provider_credential_service
from app.domain.common.safe_projection import assert_safe_projection_value
from app.domain.providers.errors import CredentialEncryptionUnavailable
from app.domain.providers.model_routes import model_route
from app.settings import Settings

SCHEMA_VERSION = "sv-agent-diagnostic-bundle-v1"
HealthState = Literal["ok", "unavailable", "skipped"]

DIAGNOSTIC_BUNDLE_TOP_LEVEL_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "generated_at",
        "app_version",
        "build_id",
        "os",
        "alembic_version",
        "config_presence",
        "dependency_health",
        "error_codes",
        "recent_events",
        "attestation",
    }
)

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_MAX_RECENT_EVENTS = 100
_ERROR_WINDOW = timedelta(hours=24)


def _safe_token(raw: object, *, fallback: str) -> str:
    if not isinstance(raw, str):
        return fallback
    cleaned = raw.strip()
    if _SAFE_TOKEN_RE.fullmatch(cleaned):
        return cleaned
    return fallback


def _is_secret_set(value: SecretStr | None) -> bool:
    return value is not None and bool(value.get_secret_value().strip())


def _is_str_set(value: str | None) -> bool:
    return value is not None and bool(value.strip())


def _build_config_presence(cfg: Settings) -> dict[str, bool]:
    """Return strictly boolean flags; NEVER emit raw configuration values."""
    return {
        "credential_encryption_key_set": _is_secret_set(cfg.credential_encryption_key),
        "cos_configured": bool(
            cfg.cos_bucket.strip()
            and _is_secret_set(cfg.cos_secret_id)
            and _is_secret_set(cfg.cos_secret_key)
        ),
        "redis_configured": _is_str_set(cfg.redis_url),
        "oidc_configured": bool(
            _is_str_set(cfg.sage_desktop_oidc_issuer)
            and _is_str_set(cfg.sage_desktop_oidc_jwks_uri)
            and _is_str_set(cfg.sage_desktop_oidc_audience)
        ),
        "paid_calls_enabled": bool(cfg.paid_calls_enabled),
        "live_charge_enabled": bool(cfg.store_workflow_live_charge_enabled),
        "break_glass_enabled": bool(cfg.break_glass_access_enabled),
        "sagepack_signing_configured": bool(
            _is_str_set(cfg.sagepack_signing_key_id)
            and _is_str_set(cfg.sagepack_signing_private_key_file)
            and _is_str_set(cfg.sagepack_public_key_ring_file)
        ),
        "metrics_token_set": _is_secret_set(cfg.metrics_scrape_token),
        "settings_write_token_set": _is_secret_set(cfg.settings_write_token),
        "identity_hash_key_set": _is_secret_set(cfg.identity_hash_key),
        "resource_ticket_secret_set": _is_secret_set(cfg.resource_ticket_secret),
        "platform_managed_credentials_enabled": bool(cfg.platform_managed_credentials_enabled),
    }


def _map_cached_health(raw: str | None) -> HealthState:
    if raw == "ok":
        return "ok"
    if raw == "failed":
        return "unavailable"
    return "skipped"


async def _collect_dependency_health(
    session: AsyncSession,
    cfg: Settings,
    *,
    readiness_cache: _ReadinessCacheState | None,
    current_db_rev: str | None,
    head_rev: str,
) -> dict[str, HealthState]:
    """Collect local/DB/cached health snapshot with ZERO outbound HTTP requests."""
    health: dict[str, HealthState] = {}

    try:
        await session.execute(text("SELECT 1"))
        health["postgres"] = "ok"
    except Exception:  # noqa: BLE001
        health["postgres"] = "unavailable"

    health["alembic_head"] = (
        "ok" if (current_db_rev is not None and current_db_rev == head_rev) else "unavailable"
    )

    if not _is_secret_set(cfg.credential_encryption_key):
        health["encryption_key"] = "unavailable" if cfg.environment == "production" else "skipped"
    else:
        try:
            assert cfg.credential_encryption_key is not None
            Fernet(cfg.credential_encryption_key.get_secret_value().strip().encode("ascii"))
            health["encryption_key"] = "ok"
        except Exception:  # noqa: BLE001
            health["encryption_key"] = "unavailable"

    output_dir = Path(cfg.video_project_output_dir)
    probe_file = output_dir / f".diag-write-probe-{os.getpid()}"
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        probe_file.write_bytes(b"ok")
        health["disk_writable"] = "ok"
    except OSError:
        health["disk_writable"] = "unavailable"
    finally:
        with suppress(OSError):
            probe_file.unlink(missing_ok=True)

    if cfg.script_provider != "openai_compatible":
        health["script_provider_route"] = "skipped"
    else:
        try:
            resolved = await build_provider_credential_service(session).resolve_route(
                model_route("script.generate")
            )
            health["script_provider_route"] = "ok" if resolved else "unavailable"
        except CredentialEncryptionUnavailable:
            health["script_provider_route"] = "unavailable"
        except Exception:  # noqa: BLE001
            health["script_provider_route"] = "unavailable"

    cached = readiness_cache.checks if readiness_cache is not None else None
    for remote_key in ("redis", "celery_worker", "object_store"):
        health[remote_key] = _map_cached_health(cached.get(remote_key) if cached else None)

    return health


async def _collect_alembic_version(
    session: AsyncSession,
) -> tuple[dict[str, object], str | None, str]:
    try:
        head_rev, _known = load_alembic_revision_graph()
    except Exception:  # noqa: BLE001
        head_rev = "unknown"
    try:
        row = (
            await session.execute(text("SELECT version_num FROM alembic_version"))
        ).scalar_one_or_none()
        raw_rev = str(row).strip() if row is not None else None
    except Exception:  # noqa: BLE001
        raw_rev = None
    safe_current = _safe_token(raw_rev, fallback="unknown") if raw_rev else None
    safe_head = _safe_token(head_rev, fallback="unknown")
    info: dict[str, object] = {
        "current_revision": safe_current,
        "head_revision": safe_head,
        "is_at_head": bool(safe_current is not None and safe_current == safe_head),
    }
    return info, safe_current, safe_head


async def _collect_error_codes(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    since: datetime,
) -> list[dict[str, object]]:
    counts: Counter[str] = Counter()
    last_seen: dict[str, datetime] = {}

    def _record(code: object, count: int, seen_at: datetime | None) -> None:
        if count <= 0:
            return
        safe_code = _safe_token(code, fallback="UNKNOWN")
        counts[safe_code] += count
        if seen_at is not None:
            prev = last_seen.get(safe_code)
            if prev is None or seen_at > prev:
                last_seen[safe_code] = seen_at

    job_rows = await session.execute(
        select(
            JobRecord.error_code,
            func.count(JobRecord.id),
            func.max(func.coalesce(JobRecord.finished_at, JobRecord.created_at)),
        )
        .where(
            JobRecord.tenant_id == tenant_id,
            JobRecord.error_code.is_not(None),
            func.coalesce(JobRecord.finished_at, JobRecord.created_at) >= since,
        )
        .group_by(JobRecord.error_code)
    )
    for code, cnt, max_ts in job_rows.all():
        _record(code, int(cnt), max_ts)

    wdl_rows = await session.execute(
        select(
            WorkerDeadLetterRecord.error_code,
            func.count(WorkerDeadLetterRecord.id),
            func.max(WorkerDeadLetterRecord.dead_lettered_at),
        )
        .where(
            WorkerDeadLetterRecord.tenant_id == tenant_id,
            WorkerDeadLetterRecord.dead_lettered_at >= since,
        )
        .group_by(WorkerDeadLetterRecord.error_code)
    )
    for code, cnt, max_ts in wdl_rows.all():
        _record(code, int(cnt), max_ts)

    outbox_rows = await session.execute(
        select(
            OutboxEventRecord.last_error_code,
            func.count(OutboxEventRecord.id),
            func.max(OutboxEventRecord.created_at),
        )
        .where(
            OutboxEventRecord.tenant_id == tenant_id,
            OutboxEventRecord.last_error_code.is_not(None),
            OutboxEventRecord.created_at >= since,
        )
        .group_by(OutboxEventRecord.last_error_code)
    )
    for code, cnt, max_ts in outbox_rows.all():
        _record(code, int(cnt), max_ts)

    vp_outbox_rows = await session.execute(
        select(
            VideoProjectOutboxEventRecord.last_error_code,
            func.count(VideoProjectOutboxEventRecord.id),
            func.max(VideoProjectOutboxEventRecord.created_at),
        )
        .where(
            VideoProjectOutboxEventRecord.tenant_id == tenant_id,
            VideoProjectOutboxEventRecord.last_error_code.is_not(None),
            VideoProjectOutboxEventRecord.created_at >= since,
        )
        .group_by(VideoProjectOutboxEventRecord.last_error_code)
    )
    for code, cnt, max_ts in vp_outbox_rows.all():
        _record(code, int(cnt), max_ts)

    result: list[dict[str, object]] = []
    for code in sorted(counts):
        ts = last_seen.get(code)
        result.append(
            {
                "code": code,
                "count": counts[code],
                "last_seen_at": ts.astimezone(UTC).isoformat() if ts is not None else None,
            }
        )
    return result


async def _collect_recent_events(
    session: AsyncSession,
    *,
    tenant_id: UUID,
) -> list[dict[str, str]]:
    job_events = await session.execute(
        select(JobEventRecord.event_type, JobEventRecord.created_at)
        .join(JobRecord, JobRecord.id == JobEventRecord.job_id)
        .where(JobRecord.tenant_id == tenant_id)
        .order_by(JobEventRecord.created_at.desc())
        .limit(_MAX_RECENT_EVENTS)
    )
    vp_events = await session.execute(
        select(VideoProjectEventRecord.event_type, VideoProjectEventRecord.created_at)
        .join(VideoProjectRecord, VideoProjectRecord.id == VideoProjectEventRecord.project_id)
        .where(VideoProjectRecord.tenant_id == tenant_id)
        .order_by(VideoProjectEventRecord.created_at.desc())
        .limit(_MAX_RECENT_EVENTS)
    )
    combined: list[tuple[datetime, str]] = []
    for event_type, created_at in (*job_events.all(), *vp_events.all()):
        ts = created_at.astimezone(UTC)
        combined.append((ts, _safe_token(event_type, fallback="unknown")))
    combined.sort(key=lambda item: item[0], reverse=True)
    return [
        {"event_type": event_type, "occurred_at": ts.isoformat()}
        for ts, event_type in combined[:_MAX_RECENT_EVENTS]
    ]


def _build_readme(payload: dict[str, Any]) -> str:
    attestation = payload["attestation"]
    lines = [
        "Local Redacted Diagnostic Bundle (D-83)",
        "=======================================",
        f"Schema: {payload['schema_version']}",
        f"Generated At: {payload['generated_at']}",
        f"App Version: {payload['app_version']}",
        f"Build ID: {payload['build_id']}",
        "",
        "What this bundle proves:",
        *[f"- {item}" for item in attestation["proves"]],
        "",
        "What this bundle does NOT prove:",
        *[f"- {item}" for item in attestation["does_not_prove"]],
        "",
        "Zero-telemetry notice:",
        attestation["zero_telemetry_notice"],
        "",
    ]
    return "\n".join(lines)


class DiagnosticBundleService:
    def __init__(
        self,
        session: AsyncSession,
        cfg: Settings,
        *,
        readiness_cache: _ReadinessCacheState | None = None,
    ) -> None:
        self._session = session
        self._cfg = cfg
        self._readiness_cache = readiness_cache

    async def build_payload(self, *, tenant_id: UUID) -> dict[str, Any]:
        now = datetime.now(UTC)
        since = now - _ERROR_WINDOW
        alembic_info, current_rev, head_rev = await _collect_alembic_version(self._session)
        dep_health = await _collect_dependency_health(
            self._session,
            self._cfg,
            readiness_cache=self._readiness_cache,
            current_db_rev=current_rev,
            head_rev=head_rev,
        )
        error_codes = await _collect_error_codes(
            self._session,
            tenant_id=tenant_id,
            since=since,
        )
        recent_events = await _collect_recent_events(
            self._session,
            tenant_id=tenant_id,
        )
        build_id = _safe_token(
            os.environ.get("REM_IMAGE_TAG") or os.environ.get("GIT_SHA") or "unknown",
            fallback="unknown",
        )
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": now.isoformat(),
            "app_version": _safe_token(self._cfg.app_version, fallback="unknown"),
            "build_id": build_id,
            "os": {
                "system": _safe_token(platform.system(), fallback="unknown"),
                "release": _safe_token(platform.release(), fallback="unknown"),
                "machine": _safe_token(platform.machine(), fallback="unknown"),
            },
            "alembic_version": alembic_info,
            "config_presence": _build_config_presence(self._cfg),
            "dependency_health": dep_health,
            "error_codes": error_codes,
            "recent_events": recent_events,
            "attestation": {
                "proves": [
                    "Service version, sanitized build identifier, and OS family/architecture at export time.",
                    "Current Alembic database revision relative to the application head.",
                    "Boolean presence of required runtime configuration keys (no values included).",
                    "Local dependency health snapshot and cached status of remote probes without outbound HTTP calls.",
                    "Caller tenant's aggregated error code counts over the past 24 hours and last 100 event types/timestamps.",
                ],
                "does_not_prove": [
                    "Does not prove production acceptance, deployment health over time, or SLA compliance.",
                    "Does not verify external provider reachability, billing accuracy, or live COS permissions.",
                    "Does not contain or prove correctness of business content, prompts, scripts, or media outputs.",
                    "Does not reflect any other tenant's errors or events.",
                ],
                "zero_telemetry_notice": (
                    "Generated strictly on explicit user request and downloaded locally. "
                    "No diagnostic data is transmitted to any external endpoint."
                ),
            },
        }
        assert_safe_projection_value(
            payload,
            message="diagnostic-bundle.json contains a sensitive value",
        )
        return payload

    async def export_zip(self, *, tenant_id: UUID) -> Path:
        payload = await self.build_payload(tenant_id=tenant_id)
        readme_text = _build_readme(payload)
        assert_safe_projection_value(
            readme_text,
            message="README.txt contains a sensitive value",
        )
        serialized_json = json.dumps(payload, ensure_ascii=False, indent=2)
        descriptor, zip_path = tempfile.mkstemp(
            prefix="diagnostic-bundle-",
            suffix=".zip",
        )
        fd_open = True
        try:
            os.close(descriptor)
            fd_open = False
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("diagnostic-bundle.json", serialized_json)
                archive.writestr("README.txt", readme_text)
            return Path(zip_path)
        except BaseException:
            if fd_open:
                with suppress(OSError):
                    os.close(descriptor)
            with suppress(FileNotFoundError, OSError):
                os.unlink(zip_path)
            raise
