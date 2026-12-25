import logging
from uuid import uuid4

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

LOGGER = logging.getLogger("uvicorn.error")


class ApiProblem(Exception):
    def __init__(
        self,
        *,
        status: int,
        code: str,
        title: str,
        detail: str,
        reason: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.reason = reason
        self.headers = dict(headers) if headers else None


def _request_id(request: Request) -> str:
    candidate = request.headers.get("x-request-id", "")
    return candidate[:128] if candidate else str(uuid4())


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    title: str,
    detail: str,
    reason: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """RFC 9457 response for framework-level handlers outside route bodies."""
    content: dict[str, object] = {
        "type": f"https://reverse-engineer-mode.dev/problems/{code.lower()}",
        "title": title,
        "status": status,
        "detail": detail,
        "code": code,
        "request_id": _request_id(request),
    }
    if reason is not None:
        content["reason"] = reason
    return JSONResponse(
        status_code=status,
        media_type="application/problem+json",
        content=content,
        headers=headers,
    )


class InternalErrorMiddleware:
    """Catch-all 500 boundary that answers RFC 9457 and does not re-raise.

    Starlette's ServerErrorMiddleware always re-raises after an Exception
    handler produces a response, so the raised exception escapes the ASGI
    server instead of ending the exchange. This middleware sits inside that
    layer and terminates the exchange itself; unhandled exceptions are logged
    and answered with a stable problem+json body. Handlers registered on the
    ExceptionMiddleware (ApiProblem, SQLAlchemyError, HTTPException, request
    validation) still take precedence because they run inside this layer.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        response_started = False

        async def monitored_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self._app(scope, receive, monitored_send)
        except Exception:
            request = Request(scope)  # type: ignore[arg-type]
            LOGGER.exception(
                "unhandled exception on %s %s", request.method, request.url.path
            )
            if response_started:
                raise
            await problem_response(
                request,
                status=500,
                code="INTERNAL_ERROR",
                title="Internal server error",
                detail="The request failed unexpectedly.",
            )(scope, receive, send)


async def api_problem_handler(request: Request, exc: ApiProblem) -> JSONResponse:
    content: dict[str, object] = {
        "type": f"https://reverse-engineer-mode.dev/problems/{exc.code.lower()}",
        "title": exc.title,
        "status": exc.status,
        "detail": exc.detail,
        "code": exc.code,
        "request_id": _request_id(request),
    }
    if exc.reason is not None:
        content["reason"] = exc.reason
    return JSONResponse(
        status_code=exc.status,
        media_type="application/problem+json",
        content=content,
        headers=exc.headers,
    )


async def validation_problem_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        media_type="application/problem+json",
        content={
            "type": "https://reverse-engineer-mode.dev/problems/request-validation",
            "title": "Request validation failed",
            "status": 422,
            "detail": "The request body or parameters are invalid.",
            "code": "REQUEST_VALIDATION_FAILED",
            "request_id": _request_id(request),
            "errors": jsonable_encoder(exc.errors()),
        },
    )
