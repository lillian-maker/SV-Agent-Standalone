"""Liveness and comprehensive readiness endpoints (M3-5 / TECH-015 / DEC-M3-08).

- `/health/live`: process liveness only (used by container healthchecks so transient
  dependency outages do not trigger restart loops).
- `/health/ready`: concurrent dependency probes with single-flight coalescing and
  short TTL caching to prevent probe storms. Never leaks internal hosts, bucket
  names, credentials, or exception details.
- `alembic_head`: DB revision equal to OR newer than code head counts as ready
  (supports rolling back an image onto a forward-migrated database). Only behind,
  empty, or unparseable revisions fail readiness.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated
from uuid import uuid4

import redis as redis_client
from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.provider_credential_models import ProviderCredentialRecord
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import SYSTEM_QUERY_EXECUTION_OPTION
from app.adapters.media import ffmpeg_assembler
from app.adapters.storage.object_store import CosHttpObjectStore
from app.api.problems import get_request_id, problem_response
from app.application import direct_uploads
from app.application.provider_credential_factory import (
    build_platform_credential_service,
    build_provider_credential_service,
    credential_cipher,
)
from app.domain.common.product_identity import load_product_identity
from app.domain.providers.credentials import environment_key, provider_definition
from app.domain.providers.errors import CredentialEncryptionUnavailable
from app.domain.providers.model_routes import model_route
from app.observability.metrics import METRICS_REGISTRY
from app.settings import settings
from app.worker.celery_app import celery_app

router = APIRouter(tags=["health"])
LOGGER = logging.getLogger(__name__)
_DEFAULT_BUILD_PROVIDER_CREDENTIAL_SERVICE = build_provider_credential_service


class _ProbeMisconfiguredError(RuntimeError):
    """Raised when a dependency probe confirms configuration is missing/invalid."""

_REV_ASSIGN_RE = re.compile(r'^\s*revision\s*(?::\s*str)?\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)
_DOWN_REV_ASSIGN_RE = re.compile(
    r'^\s*down_revision\s*(?::[^=]+)?\s*=\s*(?:["\']([^"\']+)["\']|None)',
    re.MULTILINE,
)
_NUMERIC_PREFIX_RE = re.compile(r"^(\d+)_")

ProbeFn = Callable[[], Awaitable[str]]


@dataclass
class _ReadinessCacheState:
    expires_at: float = 0.0
    checks: dict[str, str] | None = None
    in_flight: asyncio.Task[dict[str, str]] | None = None


def _migrations_versions_dir() -> Path:
    return Path(__file__).resolve().parents[4] / "migrations" / "versions"


@functools.lru_cache(maxsize=1)
def load_alembic_revision_graph() -> tuple[str, frozenset[str]]:
    """Return (unique_code_head, all_known_revisions) parsed from migrations/versions/."""
    versions_dir = _migrations_versions_dir()
    revisions: set[str] = set()
    referenced_parents: set[str] = set()
    for path in sorted(versions_dir.glob("*.py")):
        if path.name.startswith("_"):
            continue
        source = path.read_text(encoding="utf-8")
        rev_match = _REV_ASSIGN_RE.search(source)
        if not rev_match:
            continue
        rev = rev_match.group(1)
        revisions.add(rev)
        down_match = _DOWN_REV_ASSIGN_RE.search(source)
        if down_match and down_match.group(1):
            referenced_parents.add(down_match.group(1))
    heads = sorted(revisions - referenced_parents)
    if len(heads) != 1:
        raise RuntimeError(f"Expected exactly 1 Alembic head in migrations, found: {heads}")
    return heads[0], frozenset(revisions)


def is_alembic_revision_compatible(
    db_revision: str | None,
    code_head: str,
    known_revisions: frozenset[str],
) -> bool:
    """Return True iff DB revision is equal to or newer than code_head.

    - Equal: `db_revision == code_head` -> True.
    - Known ancestor in repo history: behind code_head -> False.
    - Unknown revision with strictly higher numeric prefix -> True (forward-migrated DB).
    - Missing/empty/unrecognized -> False.
    """
    if not db_revision or not db_revision.strip():
        return False
    cleaned = db_revision.strip()
    if cleaned == code_head:
        return True
    if cleaned in known_revisions:
        return False
    db_num_match = _NUMERIC_PREFIX_RE.match(cleaned)
    head_num_match = _NUMERIC_PREFIX_RE.match(code_head)
    if db_num_match and head_num_match:
        return int(db_num_match.group(1)) > int(head_num_match.group(1))
    return False


def _redis_ping_sync(url: str) -> None:
    client = redis_client.Redis.from_url(
        url,
        socket_connect_timeout=1.5,
        socket_timeout=1.5,
    )
    try:
        client.ping()
    finally:
        client.close()


def _disk_write_probe_sync(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    probe = root / f".ready-probe-{uuid4().hex}"
    try:
        probe.write_bytes(b"ok")
    finally:
        probe.unlink(missing_ok=True)


def _celery_ping_sync() -> bool:
    replies = celery_app.control.ping(timeout=1.5)
    return bool(replies)


async def _has_configured_script_provider_route(session: AsyncSession) -> bool:
    """Check script provider route availability WITHOUT requiring a tenant context (F-ACC-006)."""
    route = model_route("script.generate")
    # Preserve monkeypatch compatibility for tests that override build_provider_credential_service.
    if build_provider_credential_service is not _DEFAULT_BUILD_PROVIDER_CREDENTIAL_SERVICE:
        return bool(await build_provider_credential_service(session).resolve_route(route))

    platform_svc = build_platform_credential_service(session)
    has_cipher = credential_cipher() is not None
    for candidate in route.candidates:
        # 1. Environment variable key for this route candidate.
        env_var = environment_key(provider_definition(candidate.provider_key))
        if os.environ.get(env_var, "").strip():
            return True
        # 2. Platform-managed credential (tenant-free).
        if await platform_svc.resolve(candidate.provider_key) is not None:
            return True
        # 3. Any enabled tenant-stored key in DB (system query; requires encryption key).
        if has_cipher:
            found = await session.scalar(
                select(ProviderCredentialRecord.provider_key)
                .where(
                    ProviderCredentialRecord.provider_key == candidate.provider_key.value,
                    ProviderCredentialRecord.enabled.is_(True),
                )
                .limit(1)
                .execution_options(**{SYSTEM_QUERY_EXECUTION_OPTION: True})
            )
            if found is not None:
                return True
    return False


def build_readiness_probes(session: AsyncSession) -> dict[str, ProbeFn]:
    """Construct the readiness dependency probe map (overridable in tests)."""

    async def probe_postgres() -> str:
        await session.execute(text("SELECT 1"))
        return "ok"

    async def probe_alembic_head() -> str:
        code_head, known = load_alembic_revision_graph()
        row = (await session.execute(text("SELECT version_num FROM alembic_version"))).scalar_one_or_none()
        db_rev = str(row) if row is not None else None
        if not is_alembic_revision_compatible(db_rev, code_head, known):
            raise RuntimeError("database schema revision is behind application head")
        return "ok"

    async def probe_redis() -> str:
        if not settings.health_ready_require_redis:
            return "skipped"
        await asyncio.to_thread(_redis_ping_sync, settings.redis_url)
        return "ok"

    async def probe_celery_worker() -> str:
        if not settings.health_ready_require_worker:
            return "skipped"
        alive = await asyncio.to_thread(_celery_ping_sync)
        if not alive:
            raise RuntimeError("no celery worker responded to ping")
        return "ok"

    async def probe_encryption_key() -> str:
        raw = (
            settings.credential_encryption_key.get_secret_value().strip()
            if settings.credential_encryption_key is not None
            else ""
        )
        if not raw:
            if settings.environment == "production":
                raise RuntimeError("credential encryption key is missing")
            return "skipped"
        Fernet(raw.encode("ascii"))
        return "ok"

    async def probe_disk_writable() -> str:
        output_dir = Path(settings.video_project_output_dir)
        await asyncio.to_thread(_disk_write_probe_sync, output_dir)
        return "ok"

    async def probe_object_store() -> str:
        bucket = settings.cos_bucket.strip()
        secret_id = settings.cos_secret_id.get_secret_value().strip() if settings.cos_secret_id else ""
        secret_key = (
            settings.cos_secret_key.get_secret_value().strip() if settings.cos_secret_key else ""
        )
        if not (bucket and secret_id and secret_key):
            return "skipped"
        store = CosHttpObjectStore(
            bucket=bucket,
            region=settings.cos_region,
            secret_id=secret_id,
            secret_key=secret_key,
            prefix=settings.cos_prefix,
            legacy_read_prefixes=settings.parsed_cos_legacy_read_prefixes(),
            default_presign_ttl_seconds=settings.cos_presign_ttl_seconds,
            endpoint_url=settings.cos_endpoint_url,
        )
        await store.check_health(timeout=2.0)
        return "ok"

    async def probe_script_provider_route() -> str:
        if settings.script_provider != "openai_compatible":
            return "skipped"
        try:
            resolved = await _has_configured_script_provider_route(session)
        except CredentialEncryptionUnavailable as exc:
            raise _ProbeMisconfiguredError("credential encryption unavailable") from exc
        if not resolved:
            raise _ProbeMisconfiguredError("No script provider route has a configured API key.")
        return "ok"

    async def probe_subtitle_fonts() -> str:
        if settings.environment != "production":
            return "skipped"
        await asyncio.to_thread(ffmpeg_assembler.verify_chinese_subtitle_font_sync)
        return "ok"

    async def probe_direct_upload_signing_secret() -> str:
        if settings.environment != "production":
            return "skipped"
        direct_uploads.validate_direct_upload_signing_secret(settings)
        return "ok"

    async def probe_ffprobe() -> str:
        if settings.environment != "production":
            return "skipped"
        if shutil.which("ffprobe") is None:
            raise RuntimeError("ffprobe binary is missing")
        return "ok"

    return {
        "postgres": probe_postgres,
        "alembic_head": probe_alembic_head,
        "redis": probe_redis,
        "celery_worker": probe_celery_worker,
        "encryption_key": probe_encryption_key,
        "disk_writable": probe_disk_writable,
        "object_store": probe_object_store,
        "script_provider_route": probe_script_provider_route,
        "subtitle_fonts": probe_subtitle_fonts,
        "direct_upload_signing_secret": probe_direct_upload_signing_secret,
        "ffprobe": probe_ffprobe,
    }


async def _run_probe(name: str, fn: ProbeFn, timeout_seconds: float) -> tuple[str, str]:
    try:
        result = await asyncio.wait_for(fn(), timeout=timeout_seconds)
        return name, "skipped" if result == "skipped" else "ok"
    except _ProbeMisconfiguredError as exc:
        LOGGER.warning(
            "readiness dependency probe misconfigured",
            extra={
                "event": "readiness_probe_misconfigured",
                "dependency": name,
                "error_type": type(exc).__name__,
            },
        )
        return name, "misconfigured"
    except Exception as exc:  # noqa: BLE001 — readiness probes must map any failure to 503
        LOGGER.warning(
            "readiness dependency probe failed",
            extra={
                "event": "readiness_probe_failed",
                "dependency": name,
                "error_type": type(exc).__name__,
            },
        )
        return name, "failed"


async def _execute_all_probes(session: AsyncSession) -> dict[str, str]:
    probes = build_readiness_probes(session)
    timeouts: dict[str, float] = {
        "postgres": 2.0,
        "alembic_head": 2.0,
        "redis": 1.5,
        "celery_worker": 3.0,
        "encryption_key": 0.5,
        "disk_writable": 1.0,
        "object_store": 2.0,
        "script_provider_route": 1.5,
        "subtitle_fonts": 2.0,
        "direct_upload_signing_secret": 0.5,
        "ffprobe": 0.5,
    }
    # DB-backed probes share one AsyncSession (asyncpg forbids concurrent ops on a single
    # connection), while independent I/O probes run concurrently alongside them.
    db_probe_names = ("postgres", "alembic_head", "script_provider_route")
    db_keys = [k for k in db_probe_names if k in probes]
    other_keys = [k for k in probes if k not in db_probe_names]

    async def _run_db_probes() -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for key in db_keys:
            out.append(await _run_probe(key, probes[key], timeouts.get(key, 2.0)))
        return out

    db_results: list[tuple[str, str]]
    other_results: list[tuple[str, str]]
    gathered = await asyncio.gather(
        _run_db_probes(),
        *[_run_probe(key, probes[key], timeouts.get(key, 2.0)) for key in other_keys],
    )
    db_results = gathered[0]  # type: ignore[assignment]
    other_results = gathered[1:]  # type: ignore[assignment]
    checks: dict[str, str] = dict(db_results)
    for name, state in other_results:
        checks[name] = state
    return checks


def _get_cache_state(request: Request) -> _ReadinessCacheState:
    state: _ReadinessCacheState | None = getattr(request.app.state, "readiness_cache", None)
    if state is None:
        state = _ReadinessCacheState()
        request.app.state.readiness_cache = state
    return state


@router.get("/health/live")
async def liveness(request: Request, response: Response) -> dict[str, str]:
    req_id = get_request_id(request)
    response.headers["X-Request-Id"] = req_id
    return {
        "status": "ok",
        "service": load_product_identity().service_name,
        "request_id": req_id,
    }


@router.get("/health/ready", response_model=None)
async def readiness(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> dict[str, object] | JSONResponse:
    req_id = get_request_id(request)
    ttl = float(settings.health_ready_cache_ttl_seconds)
    cache = _get_cache_state(request)
    now = time.monotonic()

    if ttl > 0 and cache.checks is not None and now < cache.expires_at:
        checks = cache.checks
    elif ttl > 0 and cache.in_flight is not None:
        checks = await cache.in_flight
    elif ttl > 0:
        task = asyncio.create_task(_execute_all_probes(session))
        cache.in_flight = task
        try:
            checks = await task
            cache.checks = checks
            cache.expires_at = time.monotonic() + ttl
        finally:
            if cache.in_flight is task:
                cache.in_flight = None
    else:
        checks = await _execute_all_probes(session)

    failed = sorted(name for name, state in checks.items() if state == "failed")
    misconfigured = sorted(name for name, state in checks.items() if state == "misconfigured")
    unhealthy = sorted(set(failed) | set(misconfigured))
    ready = len(unhealthy) == 0
    METRICS_REGISTRY.record_readiness(ready=ready, checks=checks)

    if not ready:
        if misconfigured == ["script_provider_route"] and not failed:
            return problem_response(
                request,
                status=503,
                code="PROVIDER_MISCONFIGURED",
                title="Service Misconfigured",
                detail="No script provider route has a configured API key.",
            )
        return problem_response(
            request,
            status=503,
            code="DEPENDENCY_UNAVAILABLE",
            title="Service Unavailable",
            detail=(
                "One or more required dependencies are unavailable: "
                + ", ".join(unhealthy)
                + "."
            ),
        )

    response.headers["X-Request-Id"] = req_id
    return {"status": "ok", "request_id": req_id, "checks": checks}
