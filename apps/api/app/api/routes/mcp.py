"""`/mcp/v1` JSON-RPC 2.0, deliverable downloads, and `/.well-known/oauth-protected-resource` routes."""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.identity_repository import IdentityRepository
from app.adapters.db.session import get_db_session
from app.adapters.db.tenant_guard import tenant_scope
from app.adapters.mcp.audit import commit_mcp_audit_event
from app.adapters.mcp.auth import (
    CompositeMcpCredentialVerifier,
    DeliverableTokenError,
    McpAuthRefusal,
    extract_bearer_token,
    verify_deliverable_token,
)
from app.adapters.mcp.repository import McpCredentialRepository, McpQuoteRunRepository
from app.adapters.mcp.service import McpService, build_mcp_object_store
from app.adapters.media.ffmpeg_contact_sheet import FfmpegContactSheet
from app.adapters.sagepack.models import SagepackConfigurationError, SagepackError
from app.api.auth import extract_client_ip
from app.api.problems import get_request_id
from app.application.delivery_envelopes import (
    DeliveryContentHashMismatch,
    DeliveryEnvelopeNotReady,
    DeliveryEnvelopeService,
)
from app.application.outbox import publish_video_project_outbox
from app.application.points_ledger import (
    ArtifactWaivedNotDeliverableError,
    PointsLedgerService,
)
from app.application.studio_limits import (
    RateLimitExceededError,
    enforce_tenant_rate_limit_committed,
)
from app.application.video_project_reviews import (
    VideoProjectReviewNotFound,
    VideoProjectReviewService,
)
from app.domain.sage_contracts.error_codes import build_sage_error_payload
from app.domain.video.review import ReviewThresholds
from app.settings import settings
from app.worker.tasks import dispatch_video_project_step

LOGGER = logging.getLogger(__name__)
router = APIRouter(tags=["mcp"])

_NO_CACHE_HEADERS = {"Cache-Control": "no-store, no-cache, must-revalidate"}
_CORS_HEADERS = {
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": (
        "Authorization, Content-Type, X-Billing-Account, X-Request-Id, "
        "X-Sage-Desktop-Version, Idempotency-Key"
    ),
    "Access-Control-Max-Age": "600",
}
_READ_RATE_TOOLS: frozenset[str] = frozenset(
    {"sage_search", "sage_describe", "sage_get_run", "sage_balance"}
)


def _refusal_response(request: Request, code: str, status: int) -> JSONResponse:
    req_id = get_request_id(request)
    payload, out_status = build_sage_error_payload(code, status=status, request_id=req_id)
    return JSONResponse(
        status_code=out_status,
        media_type="application/json",
        content=payload,
        headers={"X-Request-Id": req_id},
    )


def _jsonrpc_rate_limit_response(request: Request, retry_after: int) -> JSONResponse:
    req_id = get_request_id(request)
    return JSONResponse(
        status_code=429,
        media_type="application/json",
        content={
            "jsonrpc": "2.0",
            "id": None,
            "error": {
                "code": -32029,
                "message": "Rate limit exceeded.",
                "data": {
                    "sage_code": "RATE_LIMITED",
                    "http_status": 429,
                    "retry_after_seconds": retry_after,
                },
            },
        },
        headers={"X-Request-Id": req_id, "Retry-After": str(retry_after)},
    )


@router.get(
    "/.well-known/oauth-protected-resource",
    operation_id="oauth_protected_resource_metadata_get",
)
@router.head(
    "/.well-known/oauth-protected-resource",
    operation_id="oauth_protected_resource_metadata_head",
)
@router.get(
    "/.well-known/oauth-protected-resource/{subpath:path}",
    operation_id="oauth_protected_resource_metadata_subpath_get",
)
@router.head(
    "/.well-known/oauth-protected-resource/{subpath:path}",
    operation_id="oauth_protected_resource_metadata_subpath_head",
)
async def oauth_protected_resource_metadata(
    request: Request,
    subpath: str = "",
) -> JSONResponse:
    req_id = get_request_id(request)
    base_url = str(request.base_url).rstrip("/")
    resource = f"{base_url}/{subpath}" if subpath else f"{base_url}/mcp/v1"
    issuer = settings.oauth_protected_resource_issuer.strip()
    body: dict[str, Any] = {
        "resource": resource,
        "authorization_servers": [issuer] if issuer else [],
        "scopes_supported": [
            "desktop.commerce.read",
            "desktop.store",
            "desktop.governance.write",
            "store.mcp",
        ],
        "bearer_methods_supported": ["header"],
        "request_id": req_id,
    }
    headers = {**_NO_CACHE_HEADERS, "X-Request-Id": req_id}
    return JSONResponse(status_code=200, content=body, headers=headers)


@router.options("/mcp/v1", operation_id="mcp_options_noslash")
@router.options("/mcp/v1/", operation_id="mcp_options_slash")
async def mcp_options(request: Request) -> Response:
    req_id = get_request_id(request)
    return Response(
        status_code=204,
        headers={**_CORS_HEADERS, "X-Request-Id": req_id},
    )


async def _enforce_mcp_rate_limits(
    session: object,
    *,
    tenant_id: UUID,
    key_id: str | None,
    is_write: bool,
) -> int | None:
    if not isinstance(session, AsyncSession):
        return None
    bucket_kind = "write" if is_write else "read"
    tenant_limit = (
        settings.mcp_write_rate_limit_per_minute
        if is_write
        else settings.mcp_read_rate_limit_per_minute
    )
    with tenant_scope(tenant_id):
        try:
            await enforce_tenant_rate_limit_committed(
                session,
                tenant_id=tenant_id,
                bucket_key=f"mcp:{bucket_kind}:{tenant_id}",
                limit=tenant_limit,
            )
            if key_id is not None:
                await enforce_tenant_rate_limit_committed(
                    session,
                    tenant_id=tenant_id,
                    bucket_key=f"mcp_key:{key_id}",
                    limit=settings.mcp_key_rate_limit_per_minute,
                )
        except RateLimitExceededError as exc:
            return exc.retry_after_seconds
    return None


@router.post("/mcp/v1", operation_id="mcp_dispatch_noslash")
@router.post("/mcp/v1/", operation_id="mcp_dispatch_slash")
async def mcp_dispatch(
    request: Request,
) -> JSONResponse:
    req_id = get_request_id(request)
    client_ip = extract_client_ip(request)
    token = extract_bearer_token(request)
    # OBS-03: Authenticate BEFORE acquiring a database session so missing credentials
    # always return 401 immediately even when PostgreSQL is unavailable.
    db_dep = request.app.dependency_overrides.get(get_db_session, get_db_session)
    if token is None:
        try:
            async for audit_session in db_dep():
                await commit_mcp_audit_event(
                    audit_session,
                    cfg=settings,
                    request_id=req_id,
                    actor_id=None,
                    credential_path="unauthenticated",
                    credential_id=None,
                    purpose=None,
                    account_id=None,
                    tenant_id=None,
                    action="mcp.auth",
                    workflow_slug=None,
                    run_id=None,
                    http_status=401,
                    result="refused",
                    error_code="desktop-bearer-required",
                    client_ip=client_ip,
                )
                break
        except (SQLAlchemyError, OSError) as exc:
            LOGGER.warning(
                "mcp_unauthenticated_audit_skipped",
                extra={"request_id": req_id, "error_type": type(exc).__name__},
            )
        return _refusal_response(request, "desktop-bearer-required", 401)

    db_gen = db_dep()
    try:
        session: AsyncSession = await db_gen.__anext__()
    except StopAsyncIteration as exc:
        raise RuntimeError("get_db_session yielded no session") from exc
    try:
        return await _mcp_dispatch_with_session(
            request=request,
            session=session,
            req_id=req_id,
            client_ip=client_ip,
            token=token,
        )
    finally:
        await db_gen.aclose()


async def _mcp_dispatch_with_session(
    *,
    request: Request,
    session: AsyncSession,
    req_id: str,
    client_ip: str,
    token: str,
) -> JSONResponse:
    verifier = CompositeMcpCredentialVerifier(settings)
    try:
        verified = await verifier.verify_request(request, token=token, session=session)
    except McpAuthRefusal as exc:
        result_label = "revoked" if exc.code == "desktop-token-revoked" else "refused"
        await commit_mcp_audit_event(
            session,
            cfg=settings,
            request_id=req_id,
            actor_id=exc.actor_id,
            credential_path=exc.credential_path,
            credential_id=exc.credential_id,
            purpose=exc.purpose,
            account_id=exc.account_id,
            tenant_id=exc.tenant_id,
            action="mcp.auth",
            workflow_slug=None,
            run_id=None,
            http_status=exc.status,
            result=result_label,
            error_code=exc.code,
            client_ip=client_ip,
        )
        return _refusal_response(request, exc.code, exc.status)

    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        await commit_mcp_audit_event(
            session,
            cfg=settings,
            request_id=req_id,
            actor_id=verified.principal.actor_id,
            credential_path=verified.credential_path,
            credential_id=verified.credential_id,
            purpose=verified.purpose,
            account_id=verified.account_context.account_id,
            tenant_id=verified.account_context.tenant_id,
            action="mcp.parse_error",
            workflow_slug=None,
            run_id=None,
            http_status=400,
            result="failed",
            error_code="INVALID_REQUEST",
            client_ip=client_ip,
        )
        return JSONResponse(
            status_code=400,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {
                    "code": -32700,
                    "message": "Parse error.",
                    "data": {"sage_code": "INVALID_REQUEST", "http_status": 400},
                },
            },
            headers={"X-Request-Id": req_id},
        )

    is_write_call = False
    if isinstance(body, dict) and body.get("method") == "tools/call":
        params = body.get("params")
        if isinstance(params, dict) and isinstance(params.get("name"), str):
            is_write_call = params["name"] not in _READ_RATE_TOOLS

    retry_after = await _enforce_mcp_rate_limits(
        session,
        tenant_id=verified.account_context.tenant_id,
        key_id=verified.principal.key_id,
        is_write=is_write_call,
    )
    if retry_after is not None:
        await commit_mcp_audit_event(
            session,
            cfg=settings,
            request_id=req_id,
            actor_id=verified.principal.actor_id,
            credential_path=verified.credential_path,
            credential_id=verified.credential_id,
            purpose=verified.purpose,
            account_id=verified.account_context.account_id,
            tenant_id=verified.account_context.tenant_id,
            action="mcp.rate_limit",
            workflow_slug=None,
            run_id=None,
            http_status=429,
            result="rate_limited",
            error_code="RATE_LIMITED",
            client_ip=client_ip,
        )
        return _jsonrpc_rate_limit_response(request, retry_after)

    # Clear autobegin read txn so service opens clean business unit-of-work.
    in_tx = getattr(session, "in_transaction", None)
    if callable(in_tx) and in_tx():
        await session.rollback()

    service = McpService(settings)
    if isinstance(session, AsyncSession):
        tx = await session.begin()
        try:
            with tenant_scope(verified.account_context.tenant_id):
                outcome = await service.execute_request(
                    body,
                    principal=verified.principal,
                    session=session,
                )
            if 200 <= outcome.http_status < 300:
                await tx.commit()
            else:
                await tx.rollback()
        except Exception:
            if tx.is_active:
                await tx.rollback()
            raise
    else:
        with tenant_scope(verified.account_context.tenant_id):
            outcome = await service.execute_request(
                body,
                principal=verified.principal,
                session=None,
            )

    if (
        isinstance(session, AsyncSession)
        and outcome.outbox_id is not None
        and 200 <= outcome.http_status < 300
    ):
        try:
            async with session.begin():
                with tenant_scope(verified.account_context.tenant_id):
                    await publish_video_project_outbox(
                        session,
                        dispatch_video_project_step,
                        outbox_id=outcome.outbox_id,
                    )
        except Exception:
            LOGGER.warning("immediate mcp outbox dispatch deferred", exc_info=True)

    await commit_mcp_audit_event(
        session,
        cfg=settings,
        request_id=req_id,
        actor_id=verified.principal.actor_id,
        credential_path=verified.credential_path,
        credential_id=verified.credential_id,
        purpose=verified.purpose,
        account_id=verified.account_context.account_id,
        tenant_id=verified.account_context.tenant_id,
        action=outcome.action,
        workflow_slug=outcome.workflow_slug,
        run_id=outcome.run_id,
        http_status=outcome.http_status,
        result=outcome.result_label,
        error_code=outcome.error_code,
        client_ip=client_ip,
    )
    return JSONResponse(
        status_code=outcome.http_status,
        content=outcome.payload,
        headers={"X-Request-Id": req_id},
    )


@router.get(
    "/mcp/v1/deliverables/{download_token}",
    operation_id="mcp_download_deliverable",
)
async def mcp_download_deliverable(
    download_token: str,
    request: Request,
) -> Response:
    req_id = get_request_id(request)
    client_ip = extract_client_ip(request)
    token = extract_bearer_token(request)
    # F-ACC-R2-004: Authenticate BEFORE acquiring a database session so missing
    # Bearer credentials always return 401 immediately even when PostgreSQL is unavailable.
    db_dep = request.app.dependency_overrides.get(get_db_session, get_db_session)
    if token is None:
        try:
            async for audit_session in db_dep():
                await commit_mcp_audit_event(
                    audit_session,
                    cfg=settings,
                    request_id=req_id,
                    actor_id=None,
                    credential_path="unauthenticated",
                    credential_id=None,
                    purpose=None,
                    account_id=None,
                    tenant_id=None,
                    action="mcp.deliverable.download",
                    workflow_slug=None,
                    run_id=None,
                    http_status=401,
                    result="refused",
                    error_code="desktop-bearer-required",
                    client_ip=client_ip,
                )
                break
        except (SQLAlchemyError, OSError) as exc:
            LOGGER.warning(
                "mcp_unauthenticated_audit_skipped",
                extra={"request_id": req_id, "error_type": type(exc).__name__},
            )
        return _refusal_response(request, "desktop-bearer-required", 401)

    db_gen = db_dep()
    try:
        session: AsyncSession = await db_gen.__anext__()
    except StopAsyncIteration as exc:
        raise RuntimeError("get_db_session yielded no session") from exc
    try:
        verifier = CompositeMcpCredentialVerifier(settings)
        try:
            verified = await verifier.verify_request(request, token=token, session=session)
        except McpAuthRefusal as exc:
            result_label = "revoked" if exc.code == "desktop-token-revoked" else "refused"
            await commit_mcp_audit_event(
                session,
                cfg=settings,
                request_id=req_id,
                actor_id=exc.actor_id,
                credential_path=exc.credential_path,
                credential_id=exc.credential_id,
                purpose=exc.purpose,
                account_id=exc.account_id,
                tenant_id=exc.tenant_id,
                action="mcp.deliverable.download",
                workflow_slug=None,
                run_id=None,
                http_status=exc.status,
                result=result_label,
                error_code=exc.code,
                client_ip=client_ip,
            )
            return _refusal_response(request, exc.code, exc.status)

        try:
            claims = verify_deliverable_token(settings, download_token)
        except DeliverableTokenError as exc:
            await commit_mcp_audit_event(
                session,
                cfg=settings,
                request_id=req_id,
                actor_id=verified.principal.actor_id,
                credential_path=verified.credential_path,
                credential_id=verified.credential_id,
                purpose=verified.purpose,
                account_id=verified.account_context.account_id,
                tenant_id=verified.account_context.tenant_id,
                action="mcp.deliverable.download",
                workflow_slug=None,
                run_id=None,
                http_status=exc.status,
                result="refused",
                error_code=exc.code,
                client_ip=client_ip,
            )
            return _refusal_response(request, exc.soul_code, exc.status)

        if claims.tenant_id != verified.account_context.tenant_id:
            await commit_mcp_audit_event(
                session,
                cfg=settings,
                request_id=req_id,
                actor_id=verified.principal.actor_id,
                credential_path=verified.credential_path,
                credential_id=verified.credential_id,
                purpose=verified.purpose,
                account_id=verified.account_context.account_id,
                tenant_id=verified.account_context.tenant_id,
                action="mcp.deliverable.download",
                workflow_slug=None,
                run_id=claims.run_id,
                http_status=403,
                result="refused",
                error_code="FORBIDDEN",
                client_ip=client_ip,
            )
            return _refusal_response(request, "FORBIDDEN", 403)

        # Re-check issuing key revocation status so revoking the issuing key immediately invalidates old tokens.
        if claims.key_id is not None:
            issued_key = await McpCredentialRepository(session).get_by_key_id_system(claims.key_id)
            if issued_key is None or issued_key.revoked_at is not None:
                await commit_mcp_audit_event(
                    session,
                    cfg=settings,
                    request_id=req_id,
                    actor_id=verified.principal.actor_id,
                    credential_path=verified.credential_path,
                    credential_id=verified.credential_id,
                    purpose=verified.purpose,
                    account_id=verified.account_context.account_id,
                    tenant_id=verified.account_context.tenant_id,
                    action="mcp.deliverable.download",
                    workflow_slug=None,
                    run_id=claims.run_id,
                    http_status=401,
                    result="revoked",
                    error_code="desktop-token-revoked",
                    client_ip=client_ip,
                )
                return _refusal_response(request, "desktop-token-revoked", 401)
            rev = await IdentityRepository(session).find_active_revocation(
                jti=claims.key_id,
                user_id=issued_key.created_by,
                issuer=None,
                subject_hash=None,
                iat=issued_key.created_at.timestamp(),
            )
            if rev is not None:
                await commit_mcp_audit_event(
                    session,
                    cfg=settings,
                    request_id=req_id,
                    actor_id=verified.principal.actor_id,
                    credential_path=verified.credential_path,
                    credential_id=verified.credential_id,
                    purpose=verified.purpose,
                    account_id=verified.account_context.account_id,
                    tenant_id=verified.account_context.tenant_id,
                    action="mcp.deliverable.download",
                    workflow_slug=None,
                    run_id=claims.run_id,
                    http_status=401,
                    result="revoked",
                    error_code="desktop-token-revoked",
                    client_ip=client_ip,
                )
                return _refusal_response(request, "desktop-token-revoked", 401)

        with tenant_scope(verified.account_context.tenant_id):
            run = await McpQuoteRunRepository(
                session, tenant_id=verified.account_context.tenant_id
            ).get_run(claims.run_id)
            if run is None:
                await commit_mcp_audit_event(
                    session,
                    cfg=settings,
                    request_id=req_id,
                    actor_id=verified.principal.actor_id,
                    credential_path=verified.credential_path,
                    credential_id=verified.credential_id,
                    purpose=verified.purpose,
                    account_id=verified.account_context.account_id,
                    tenant_id=verified.account_context.tenant_id,
                    action="mcp.deliverable.download",
                    workflow_slug=None,
                    run_id=claims.run_id,
                    http_status=404,
                    result="failed",
                    error_code="RUN_NOT_FOUND",
                    client_ip=client_ip,
                )
                return _refusal_response(request, "RUN_NOT_FOUND", 404)

            if run.status in {"failed", "cancelled"}:
                await commit_mcp_audit_event(
                    session,
                    cfg=settings,
                    request_id=req_id,
                    actor_id=verified.principal.actor_id,
                    credential_path=verified.credential_path,
                    credential_id=verified.credential_id,
                    purpose=verified.purpose,
                    account_id=verified.account_context.account_id,
                    tenant_id=verified.account_context.tenant_id,
                    action="mcp.deliverable.download",
                    workflow_slug=run.workflow_slug,
                    run_id=run.run_id,
                    http_status=409,
                    result="refused",
                    error_code="REVIEW_REQUIRED",
                    client_ip=client_ip,
                )
                return _refusal_response(request, "REVIEW_REQUIRED", 409)

            # Single authoritative deliverability gate (B4 / AD-6) + B5 envelope fingerprint recheck.
            ledger_svc = PointsLedgerService(
                session, tenant_id=verified.account_context.tenant_id
            )
            output_root, object_store = build_mcp_object_store(settings)
            review_svc = VideoProjectReviewService(
                session,
                output_root=output_root,
                thresholds=ReviewThresholds(
                    max_duration_deviation_seconds=settings.review_max_duration_deviation_seconds,
                    warn_silence_ratio=settings.review_warn_silence_ratio,
                    max_silence_ratio=settings.review_max_silence_ratio,
                    max_peak_db=settings.review_max_peak_db,
                    max_black_seconds=settings.review_max_black_seconds,
                    min_subtitle_cues=settings.review_min_subtitle_cues,
                ),
                contact_sheet=FfmpegContactSheet(
                    timeout_seconds=settings.media_contact_sheet_timeout_seconds
                ),
                object_store=object_store,
            )
            env_svc = DeliveryEnvelopeService(
                session,
                output_root=output_root,
                review_service=review_svc,
                object_store=object_store,
                tenant_id=verified.account_context.tenant_id,
            )
            try:
                await ledger_svc.assert_project_artifact_deliverable(claims.project_id)
                envelope, artifact_path = await env_svc.get_verified_latest(claims.project_id)
                if envelope.content_hash != claims.content_hash:
                    raise DeliveryContentHashMismatch("Deliverable hash changed since token issuance.")
                if claims.file_kind == "sagepack":
                    filename, bundle_bytes = await env_svc.build_delivery_bundle(
                        claims.project_id,
                        cfg=settings,
                    )
            except ArtifactWaivedNotDeliverableError as exc:
                await commit_mcp_audit_event(
                    session,
                    cfg=settings,
                    request_id=req_id,
                    actor_id=verified.principal.actor_id,
                    credential_path=verified.credential_path,
                    credential_id=verified.credential_id,
                    purpose=verified.purpose,
                    account_id=verified.account_context.account_id,
                    tenant_id=verified.account_context.tenant_id,
                    action="mcp.deliverable.download",
                    workflow_slug=run.workflow_slug,
                    run_id=run.run_id,
                    http_status=409,
                    result="refused",
                    error_code=exc.code,
                    client_ip=client_ip,
                )
                return _refusal_response(request, exc.code, 409)
            except (
                VideoProjectReviewNotFound,
                DeliveryEnvelopeNotReady,
                DeliveryContentHashMismatch,
                SagepackConfigurationError,
                SagepackError,
            ) as exc:
                err_status = 409 if isinstance(exc, DeliveryContentHashMismatch) else 404
                err_code = getattr(exc, "code", "DELIVERY_ENVELOPE_NOT_READY")
                soul = "PLAN_SNAPSHOT_MISMATCH" if err_status == 409 else "NOT_FOUND"
                await commit_mcp_audit_event(
                    session,
                    cfg=settings,
                    request_id=req_id,
                    actor_id=verified.principal.actor_id,
                    credential_path=verified.credential_path,
                    credential_id=verified.credential_id,
                    purpose=verified.purpose,
                    account_id=verified.account_context.account_id,
                    tenant_id=verified.account_context.tenant_id,
                    action="mcp.deliverable.download",
                    workflow_slug=run.workflow_slug,
                    run_id=run.run_id,
                    http_status=err_status,
                    result="failed",
                    error_code=err_code,
                    client_ip=client_ip,
                )
                return _refusal_response(request, soul, err_status)

        if session.in_transaction():
            await session.commit()

        await commit_mcp_audit_event(
            session,
            cfg=settings,
            request_id=req_id,
            actor_id=verified.principal.actor_id,
            credential_path=verified.credential_path,
            credential_id=verified.credential_id,
            purpose=verified.purpose,
            account_id=verified.account_context.account_id,
            tenant_id=verified.account_context.tenant_id,
            action="mcp.deliverable.download",
            workflow_slug=run.workflow_slug,
            run_id=run.run_id,
            http_status=200,
            result="succeeded",
            error_code=None,
            client_ip=client_ip,
        )
        if claims.file_kind == "sagepack":
            return Response(
                content=bundle_bytes,
                media_type="application/vnd.sage.sagepack+zip",
                headers={
                    "Content-Disposition": f'attachment; filename="{filename}"',
                    "X-Request-Id": req_id,
                    "Cache-Control": "no-store",
                },
            )
        return FileResponse(
            artifact_path,
            media_type="video/mp4",
            filename=f"{claims.project_id}{artifact_path.suffix or '.mp4'}",
            content_disposition_type="attachment",
            headers={"X-Request-Id": req_id, "Cache-Control": "no-store"},
        )
    finally:
        await db_gen.aclose()
