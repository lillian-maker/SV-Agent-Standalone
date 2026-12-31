import logging
import time

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.account_context import get_account_context
from app.api.auth import (
    AccessGuardMiddleware,
    DesktopPathAliasMiddleware,
    validate_startup_security,
)
from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.metrics import router as metrics_router
from app.api.problems import (
    ApiProblem,
    InternalErrorMiddleware,
    api_problem_handler,
    get_request_id,
    problem_response,
    validation_problem_handler,
)
from app.api.routes.billing import router as billing_router
from app.api.routes.delivery import router as delivery_router
from app.api.routes.diagnostics import router as diagnostics_router
from app.api.routes.embed import router as embed_router
from app.api.routes.governance import router as governance_router
from app.api.routes.jobs import router as jobs_router
from app.api.routes.mcp import router as mcp_router
from app.api.routes.media_assets import router as media_assets_router
from app.api.routes.product_imports import router as product_imports_router
from app.api.routes.products import router as products_router
from app.api.routes.provider_settings import router as provider_settings_router
from app.api.routes.sagepack import router as sagepack_router
from app.api.routes.scripts import router as scripts_router
from app.api.routes.studio import router as studio_router
from app.api.routes.studio_avatar_dubbing import router as studio_avatar_dubbing_router
from app.api.routes.studio_batches import router as studio_batches_router
from app.api.routes.studio_credits import router as studio_credits_router
from app.api.routes.studio_quotas import router as studio_quotas_router
from app.api.routes.studio_sse import router as studio_sse_router
from app.api.routes.studio_storyboards import router as studio_storyboards_router
from app.api.routes.studio_uploads import (
    content_router as studio_uploads_content_router,
)
from app.api.routes.studio_uploads import router as studio_uploads_router
from app.api.routes.sv_agent import router as sv_agent_router
from app.api.routes.video_generations import router as video_generations_router
from app.api.routes.video_projects import router as video_projects_router
from app.api.routes.viral_replication import router as viral_replication_router
from app.api.web_auth import router as web_auth_router
from app.observability.logging import bind_log_context, clear_log_context, configure_logging
from app.observability.metrics import METRICS_REGISTRY
from app.settings import settings

LOGGER = logging.getLogger("uvicorn.error")


class ObservabilityMiddleware:
    """Bind request_id log context and emit low-cardinality HTTP metrics & access logs."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request = Request(scope)
        req_id = get_request_id(request)
        bind_log_context(request_id=req_id)
        method = request.method.upper()
        start = time.monotonic()
        status_code = 500

        async def _send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self._app(scope, receive, _send_wrapper)
        finally:
            duration_s = max(0.0, time.monotonic() - start)
            route_obj = scope.get("route")
            route_label = getattr(route_obj, "path", None) or "unmatched"
            METRICS_REGISTRY.record_http_request(
                method=method,
                route=route_label,
                status_code=status_code,
                duration_seconds=duration_s,
            )
            LOGGER.info(
                "http request completed",
                extra={
                    "event": "http_request_completed",
                    "method": method,
                    "route": route_label,
                    "status_code": status_code,
                    "duration_ms": round(duration_s * 1000.0, 2),
                },
            )
            clear_log_context()


async def database_integrity_error_handler(request: Request, exc: IntegrityError) -> JSONResponse:
    LOGGER.warning(
        "unhandled database integrity conflict",
        extra={"event": "database_integrity_conflict", "error_type": type(exc).__name__},
    )
    return problem_response(
        request,
        status=409,
        code="IDEMPOTENCY_CONFLICT",
        title="Resource conflict",
        detail="The request conflicted with the current state of the resource. Please refresh and retry.",
    )


async def database_unavailable_handler(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    return problem_response(
        request,
        status=503,
        code="DATABASE_UNAVAILABLE",
        title="Task database unavailable",
        detail="The authoritative database is unavailable.",
    )


def create_app() -> FastAPI:
    configure_logging(component="api")
    validate_startup_security(settings)
    is_production = settings.environment == "production"
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url=None if is_production else "/docs",
        redoc_url=None if is_production else "/redoc",
        openapi_url=None if is_production else "/openapi.json",
    )
    application.add_middleware(AccessGuardMiddleware)
    application.add_middleware(InternalErrorMiddleware)
    # Outermost middleware (LIFO): rewrite /api/desktop/v1/* -> /api/v1/* (DEC-M2-15).
    application.add_middleware(DesktopPathAliasMiddleware)
    application.add_middleware(ObservabilityMiddleware)
    application.add_exception_handler(ApiProblem, api_problem_handler)  # type: ignore[arg-type]
    application.add_exception_handler(RequestValidationError, validation_problem_handler)  # type: ignore[arg-type]
    application.add_exception_handler(IntegrityError, database_integrity_error_handler)  # type: ignore[arg-type]
    application.add_exception_handler(SQLAlchemyError, database_unavailable_handler)  # type: ignore[arg-type]
    tenant_deps = [Depends(get_account_context)]
    application.include_router(health_router)
    application.include_router(metrics_router)
    application.include_router(auth_router)
    application.include_router(web_auth_router)
    application.include_router(mcp_router)
    application.include_router(products_router, dependencies=tenant_deps)
    application.include_router(product_imports_router, dependencies=tenant_deps)
    application.include_router(provider_settings_router, dependencies=tenant_deps)
    application.include_router(billing_router, dependencies=tenant_deps)
    application.include_router(diagnostics_router, dependencies=tenant_deps)
    application.include_router(jobs_router, dependencies=tenant_deps)
    application.include_router(scripts_router, dependencies=tenant_deps)
    application.include_router(sv_agent_router, dependencies=tenant_deps)
    application.include_router(video_generations_router, dependencies=tenant_deps)
    application.include_router(video_projects_router, dependencies=tenant_deps)
    application.include_router(media_assets_router, dependencies=tenant_deps)
    application.include_router(sagepack_router, dependencies=tenant_deps)
    application.include_router(delivery_router, dependencies=tenant_deps)
    application.include_router(governance_router, dependencies=tenant_deps)
    application.include_router(embed_router, dependencies=tenant_deps)
    application.include_router(studio_router, dependencies=tenant_deps)
    application.include_router(studio_avatar_dubbing_router, dependencies=tenant_deps)
    application.include_router(studio_batches_router, dependencies=tenant_deps)
    application.include_router(studio_credits_router, dependencies=tenant_deps)
    application.include_router(studio_quotas_router, dependencies=tenant_deps)
    application.include_router(studio_sse_router, dependencies=tenant_deps)
    application.include_router(studio_storyboards_router, dependencies=tenant_deps)
    application.include_router(studio_uploads_router, dependencies=tenant_deps)
    application.include_router(viral_replication_router, dependencies=tenant_deps)
    # Signed local direct-upload PUT authenticates via HMAC headers, not tenant_deps.
    application.include_router(studio_uploads_content_router)
    return application


app = create_app()
