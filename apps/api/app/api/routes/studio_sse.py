"""PostgreSQL-backed SSE progress stream route (B3 / ADR 0021 / Req #1)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from app.adapters.db.session import get_db_session
from app.adapters.db.video_project_repository import VideoProjectRepository
from app.api.account_context import AccountContextDependency
from app.api.auth import extract_client_ip
from app.api.problems import ApiProblem, get_request_id
from app.application.studio_limits import (
    RateLimitExceededError,
    acquire_sse_connection_lease,
)
from app.application.studio_sse import iter_project_sse_events, parse_last_event_id
from app.domain.identity.hashing import hash_ip, resolve_identity_hash_key
from app.settings import settings

router = APIRouter(tags=["event_stream"])
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]


@router.get("/api/v1/video-projects/{project_id}/events/stream")
async def stream_project_events(
    project_id: UUID,
    request: Request,
    session: SessionDependency,
    account_context: AccountContextDependency,
    after_sequence: Annotated[int | None, Query(ge=0)] = None,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    principal = getattr(request.state, "auth_principal", None)
    session_id: UUID | None = getattr(principal, "session_id", None)
    if session_id is None:
        raise ApiProblem(
            status=401,
            code="WEB_SESSION_REQUIRED",
            title="Authentication required",
            detail="A valid web session is required to subscribe to progress events.",
        )

    project = await VideoProjectRepository(session, tenant_id=account_context.tenant_id).get(
        project_id
    )
    if project is None:
        raise ApiProblem(
            status=404,
            code="VIDEO_PROJECT_NOT_FOUND",
            title="Project not found",
            detail="The requested video project does not exist.",
        )

    hash_key = resolve_identity_hash_key(settings)
    client_ip_hash = hash_ip(hash_key, extract_client_ip(request))
    heartbeat_s = settings.studio_sse_heartbeat_seconds
    lease_ttl = max(5.0, heartbeat_s * 3.0)

    try:
        lease_id = await acquire_sse_connection_lease(
            session,
            tenant_id=account_context.tenant_id,
            project_id=project_id,
            session_id=session_id,
            client_ip_hash=client_ip_hash,
            max_concurrent=settings.studio_max_concurrent_sse_per_tenant,
            ttl_seconds=lease_ttl,
        )
        await session.commit()
    except RateLimitExceededError as exc:
        await session.rollback()
        raise ApiProblem(
            status=429,
            code=exc.code,
            title="Too many active streams",
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc

    resume_seq = max(parse_last_event_id(last_event_id), int(after_sequence or 0))
    req_id = get_request_id(request)

    # Bind to the request session's underlying engine/connection factory so tests using
    # savepoint-wrapped db_session share the exact same database visibility.
    override_opener = getattr(getattr(request.app, "state", None), "sse_session_opener", None)
    if override_opener is not None:
        session_opener = override_opener
    else:
        bind = session.bind
        if isinstance(bind, AsyncConnection):
            factory = async_sessionmaker(
                bind=bind,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            )
        else:
            factory = async_sessionmaker(bind=bind, expire_on_commit=False)

        def session_opener() -> AsyncSession:
            return factory()

    async def _body() -> AsyncIterator[str]:
        async for chunk in iter_project_sse_events(
            session_opener=session_opener,
            project_id=project_id,
            tenant_id=account_context.tenant_id,
            session_id=session_id,
            lease_id=lease_id,
            after_sequence=resume_seq,
            heartbeat_seconds=heartbeat_s,
            max_lifetime_seconds=settings.studio_sse_max_lifetime_seconds,
            poll_interval_seconds=settings.studio_sse_poll_interval_seconds,
            redis_url=settings.redis_url if settings.environment == "production" else None,
            is_disconnected=request.is_disconnected,
        ):
            if await request.is_disconnected():
                return
            yield chunk

    return StreamingResponse(
        _body(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Request-Id": req_id,
        },
    )
