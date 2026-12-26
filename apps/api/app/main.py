import logging

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.account_context import get_account_context
from app.api.auth import (
    AccessGuardMiddleware,
    DesktopPathAliasMiddleware,
    validate_startup_security,
)
from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.problems import (
    ApiProblem,
    InternalErrorMiddleware,
    api_problem_handler,
    problem_response,
    validation_problem_handler,
)
from app.api.routes.billing import router as billing_router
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
from app.api.routes.sv_agent import router as sv_agent_router
from app.api.routes.video_generations import router as video_generations_router
from app.api.routes.video_projects import router as video_projects_router
from app.settings import settings

LOGGER = logging.getLogger("uvicorn.error")


async def database_unavailable_handler(request: Request, exc: SQLAlchemyError) -> JSONResponse:
    return problem_response(
        request,
        status=503,
        code="DATABASE_UNAVAILABLE",
        title="Task database unavailable",
        detail="The authoritative database is unavailable.",
    )


def create_app() -> FastAPI:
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
    application.add_exception_handler(ApiProblem, api_problem_handler)  # type: ignore[arg-type]
    application.add_exception_handler(RequestValidationError, validation_problem_handler)  # type: ignore[arg-type]
    application.add_exception_handler(SQLAlchemyError, database_unavailable_handler)  # type: ignore[arg-type]
    tenant_deps = [Depends(get_account_context)]
    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(mcp_router)
    application.include_router(products_router, dependencies=tenant_deps)
    application.include_router(product_imports_router, dependencies=tenant_deps)
    application.include_router(provider_settings_router, dependencies=tenant_deps)
    application.include_router(billing_router, dependencies=tenant_deps)
    application.include_router(jobs_router, dependencies=tenant_deps)
    application.include_router(scripts_router, dependencies=tenant_deps)
    application.include_router(sv_agent_router, dependencies=tenant_deps)
    application.include_router(video_generations_router, dependencies=tenant_deps)
    application.include_router(video_projects_router, dependencies=tenant_deps)
    application.include_router(media_assets_router, dependencies=tenant_deps)
    application.include_router(sagepack_router, dependencies=tenant_deps)
    application.include_router(governance_router, dependencies=tenant_deps)
    application.include_router(embed_router, dependencies=tenant_deps)
    return application


app = create_app()
