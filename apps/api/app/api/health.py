from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.session import get_db_session
from app.api.problems import get_request_id, problem_response
from app.application.provider_credential_factory import build_provider_credential_service
from app.domain.common.product_identity import load_product_identity
from app.domain.providers.errors import CredentialEncryptionUnavailable
from app.domain.providers.model_routes import model_route
from app.settings import settings

router = APIRouter(tags=["health"])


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
) -> dict[str, str] | JSONResponse:
    req_id = get_request_id(request)
    try:
        await session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return problem_response(
            request,
            status=503,
            code="DEPENDENCY_UNAVAILABLE",
            title="Service Unavailable",
            detail="PostgreSQL dependency is unavailable.",
        )
    if settings.script_provider == "openai_compatible":
        try:
            resolved = await build_provider_credential_service(session).resolve_route(
                model_route("script.generate")
            )
        except CredentialEncryptionUnavailable:
            resolved = []
        if not resolved:
            return problem_response(
                request,
                status=503,
                code="PROVIDER_MISCONFIGURED",
                title="Service Misconfigured",
                detail="No script provider route has a configured API key.",
            )
    response.headers["X-Request-Id"] = req_id
    return {"status": "ok", "request_id": req_id}
