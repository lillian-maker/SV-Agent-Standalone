"""PostgreSQL-authoritative SSE event stream generator with heartbeat session checks (B3 / Req #1)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from uuid import UUID

import anyio
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.tenant_guard import bind_session_tenant
from app.adapters.db.web_session_repository import WebSessionRepository
from app.application.studio_limits import (
    refresh_sse_connection_lease,
    release_sse_connection_lease,
)
from app.application.video_stream_events import VideoStreamEventService
from app.domain.video.stream_events import assert_sanitized_event_payload

LOGGER = logging.getLogger(__name__)


def format_sse_frame(
    *,
    sequence: int,
    event_type: str,
    project_id: UUID,
    occurred_at: datetime,
    payload: dict[str, object],
) -> str:
    """Format one sanitized SSE frame matching docs/product/studio/event-stream-contract.md."""
    assert_sanitized_event_payload(event_type, payload)
    occurred_utc = occurred_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    envelope = {
        "sequence": int(sequence),
        "event_type": event_type,
        "project_id": str(project_id),
        "occurred_at": occurred_utc,
        "payload": payload,
    }
    data_str = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    return f"id: {int(sequence)}\nevent: {event_type}\nretry: 3000\ndata: {data_str}\n\n"


def parse_last_event_id(raw: str | None) -> int:
    if raw is None or not raw.strip():
        return 0
    try:
        val = int(raw.strip())
    except ValueError:
        return 0
    return max(0, val)


async def is_web_session_still_valid_for_tenant(
    session: AsyncSession,
    *,
    session_id: UUID,
    expected_tenant_id: UUID,
    now: datetime | None = None,
) -> bool:
    """Check web session liveness and tenant binding on every SSE heartbeat (Req #1)."""
    current = now or datetime.now(UTC)
    record = await WebSessionRepository(session).get_by_id(session_id)
    if record is None:
        return False
    if record.revoked_at is not None:
        return False
    if record.idle_expires_at <= current or record.absolute_expires_at <= current:
        return False
    return record.current_tenant_id == expected_tenant_id


async def _wait_or_disconnect(
    *,
    wait_time: float,
    is_disconnected: Callable[[], Awaitable[bool]] | None,
    pubsub: object | None = None,
) -> bool:
    """Sleep / poll Redis for up to wait_time, checking client disconnect promptly (F-ACC-007).

    Returns True if the client disconnected during the wait.
    """
    if is_disconnected is None:
        if pubsub is not None:
            try:
                await pubsub.get_message(ignore_subscribe_messages=True, timeout=wait_time)  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                await asyncio.sleep(wait_time)
        else:
            await asyncio.sleep(wait_time)
        return False

    deadline = time.monotonic() + wait_time
    while True:
        if await is_disconnected():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        slice_wait = min(remaining, 0.2)
        if pubsub is not None:
            try:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=slice_wait)  # type: ignore[attr-defined]
                if msg is not None:
                    return await is_disconnected()
            except Exception:  # noqa: BLE001
                await asyncio.sleep(slice_wait)
        else:
            await asyncio.sleep(slice_wait)


async def iter_project_sse_events(
    *,
    session_opener: Callable[[], AsyncSession],
    project_id: UUID,
    tenant_id: UUID,
    session_id: UUID,
    lease_id: UUID,
    after_sequence: int,
    heartbeat_seconds: float,
    max_lifetime_seconds: float,
    poll_interval_seconds: float,
    redis_url: str | None = None,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterator[str]:
    """Stream PG-backed monotonic events with heartbeats, liveness checks, and clean teardown."""
    last_seq = max(0, int(after_sequence))
    started = time.monotonic()
    last_heartbeat = started
    lease_ttl = max(5.0, heartbeat_seconds * 3.0)

    # Optional Redis pub/sub wake-up hint (never authoritative; failures fall back to PG polling).
    pubsub = None
    redis_client = None
    if redis_url:
        try:
            import redis.asyncio as aioredis

            redis_client = aioredis.from_url(
                redis_url,
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
            )
            pubsub = redis_client.pubsub()
            await pubsub.subscribe(f"sv:project_events:{project_id}")
        except Exception:  # noqa: BLE001
            LOGGER.debug("SSE Redis wake-up unavailable; falling back to PG polling")
            pubsub = None
            redis_client = None

    try:
        while True:
            if is_disconnected is not None and await is_disconnected():
                return

            # 1. Read any newly committed PG events strictly after last_seq.
            async with session_opener() as db_session:
                bind_session_tenant(db_session, tenant_id)
                events = await VideoStreamEventService(
                    db_session, tenant_id=tenant_id
                ).list_after(project_id, after_sequence=last_seq, limit=100)
                if db_session.in_transaction():
                    await db_session.rollback()

            for ev in events:
                if ev.sequence <= last_seq:
                    continue
                last_seq = ev.sequence
                yield format_sse_frame(
                    sequence=ev.sequence,
                    event_type=ev.event_type,
                    project_id=ev.project_id,
                    occurred_at=ev.occurred_at,
                    payload=ev.payload,
                )

            now_mono = time.monotonic()
            # 2. Enforce max connection lifetime so clients reconnect gracefully.
            if (now_mono - started) >= max_lifetime_seconds:
                yield "retry: 3000\n\n"
                return

            # 3. Periodic heartbeat + web session liveness & tenant binding check (Req #1).
            if (now_mono - last_heartbeat) >= heartbeat_seconds:
                async with session_opener() as hb_session:
                    bind_session_tenant(hb_session, tenant_id)
                    still_valid = await is_web_session_still_valid_for_tenant(
                        hb_session,
                        session_id=session_id,
                        expected_tenant_id=tenant_id,
                    )
                    if not still_valid:
                        if hb_session.in_transaction():
                            await hb_session.rollback()
                        return
                    await refresh_sse_connection_lease(
                        hb_session,
                        lease_id=lease_id,
                        tenant_id=tenant_id,
                        ttl_seconds=lease_ttl,
                    )
                    await hb_session.commit()
                last_heartbeat = time.monotonic()
                yield ": keep-alive\n\n"
                continue

            # 4. Wait briefly for either optional Redis wake-up or next PG poll tick.
            wait_time = min(
                poll_interval_seconds,
                max(0.01, heartbeat_seconds - (now_mono - last_heartbeat)),
                max(0.01, max_lifetime_seconds - (now_mono - started)),
            )
            if await _wait_or_disconnect(
                wait_time=wait_time,
                is_disconnected=is_disconnected,
                pubsub=pubsub,
            ):
                return
    finally:
        with anyio.move_on_after(5.0, shield=True):
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(f"sv:project_events:{project_id}")
                    await pubsub.close()
                except Exception:
                    LOGGER.debug("failed to close SSE Redis pubsub", exc_info=True)
            if redis_client is not None:
                try:
                    await redis_client.aclose()
                except Exception:
                    LOGGER.debug("failed to close SSE Redis client", exc_info=True)
            try:
                async with session_opener() as cleanup_session:
                    bind_session_tenant(cleanup_session, tenant_id)
                    await release_sse_connection_lease(
                        cleanup_session,
                        lease_id=lease_id,
                        tenant_id=tenant_id,
                    )
                    await cleanup_session.commit()
            except Exception:
                LOGGER.warning(
                    "failed to release SSE connection lease %s", lease_id, exc_info=True
                )


def format_batch_sse_frame(
    *,
    sequence: int,
    event_type: str,
    batch_id: UUID,
    occurred_at: datetime,
    payload: dict[str, object],
) -> str:
    """Format one batch-level SSE frame matching event-stream-contract.md §6."""
    occurred_utc = occurred_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    envelope = {
        "sequence": int(sequence),
        "event_type": event_type,
        "batch_id": str(batch_id),
        "occurred_at": occurred_utc,
        "payload": payload,
    }
    data_str = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
    return f"id: {int(sequence)}\nevent: {event_type}\nretry: 3000\ndata: {data_str}\n\n"


async def iter_batch_sse_events(
    *,
    session_opener: Callable[[], AsyncSession],
    batch_id: UUID,
    tenant_id: UUID,
    session_id: UUID,
    lease_id: UUID,
    after_sequence: int,
    heartbeat_seconds: float,
    max_lifetime_seconds: float,
    poll_interval_seconds: float,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterator[str]:
    """Stream PG-backed monotonic batch SSE events with heartbeat session checks."""
    from sqlalchemy import select

    from app.adapters.db.batch_quota_models import VideoBatchStreamEventRecord

    last_seq = max(0, int(after_sequence))
    started = time.monotonic()
    last_heartbeat = started
    lease_ttl = max(5.0, heartbeat_seconds * 3.0)

    try:
        while True:
            if is_disconnected is not None and await is_disconnected():
                return
            async with session_opener() as db_session:
                bind_session_tenant(db_session, tenant_id)
                events = list(
                    (
                        await db_session.scalars(
                            select(VideoBatchStreamEventRecord)
                            .where(
                                VideoBatchStreamEventRecord.batch_id == batch_id,
                                VideoBatchStreamEventRecord.sequence > last_seq,
                            )
                            .order_by(VideoBatchStreamEventRecord.sequence.asc())
                            .limit(100)
                        )
                    ).all()
                )
                if db_session.in_transaction():
                    await db_session.rollback()

            for ev in events:
                if ev.sequence <= last_seq:
                    continue
                last_seq = ev.sequence
                yield format_batch_sse_frame(
                    sequence=ev.sequence,
                    event_type=ev.event_type,
                    batch_id=ev.batch_id,
                    occurred_at=ev.occurred_at,
                    payload=dict(ev.payload or {}),
                )

            now_mono = time.monotonic()
            if (now_mono - started) >= max_lifetime_seconds:
                yield "retry: 3000\n\n"
                return

            if (now_mono - last_heartbeat) >= heartbeat_seconds:
                async with session_opener() as hb_session:
                    bind_session_tenant(hb_session, tenant_id)
                    still_valid = await is_web_session_still_valid_for_tenant(
                        hb_session,
                        session_id=session_id,
                        expected_tenant_id=tenant_id,
                    )
                    if not still_valid:
                        if hb_session.in_transaction():
                            await hb_session.rollback()
                        return
                    await refresh_sse_connection_lease(
                        hb_session,
                        lease_id=lease_id,
                        tenant_id=tenant_id,
                        ttl_seconds=lease_ttl,
                    )
                    await hb_session.commit()
                last_heartbeat = time.monotonic()
                yield ": keep-alive\n\n"
                continue

            wait_time = min(
                poll_interval_seconds,
                max(0.01, heartbeat_seconds - (now_mono - last_heartbeat)),
                max(0.01, max_lifetime_seconds - (now_mono - started)),
            )
            if await _wait_or_disconnect(
                wait_time=wait_time,
                is_disconnected=is_disconnected,
            ):
                return
    finally:
        with anyio.move_on_after(5.0, shield=True):
            try:
                async with session_opener() as cleanup_session:
                    bind_session_tenant(cleanup_session, tenant_id)
                    await release_sse_connection_lease(
                        cleanup_session,
                        lease_id=lease_id,
                        tenant_id=tenant_id,
                    )
                    await cleanup_session.commit()
            except Exception:
                LOGGER.warning(
                    "failed to release batch SSE connection lease %s", lease_id, exc_info=True
                )
