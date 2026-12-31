import logging
from uuid import uuid4

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.domain.sage_contracts.error_codes import build_sage_error_payload

LOGGER = logging.getLogger("uvicorn.error")

SAGE_ERROR_ACCEPT_MEDIA_TYPE = "application/vnd.sage.error+json"
SAGE_ERROR_ENVELOPE_HEADER = "x-sage-error-envelope"
SAGE_AUTH_REASON_HEADER = "X-Sage-Auth-Reason"
_TRUTHY = frozenset({"1", "true", "yes"})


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
        extensions: dict[str, object] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.reason = reason
        self.headers = dict(headers) if headers else None
        self.extensions = dict(extensions) if extensions else None


def get_request_id(request: Request) -> str:
    """Return a bounded request id, stable across helpers within the same request."""
    cached = getattr(request.state, "request_id", None)
    if isinstance(cached, str) and cached:
        return cached
    candidate = request.headers.get("x-request-id", "").strip()
    req_id = candidate[:128] if candidate else str(uuid4())
    request.state.request_id = req_id
    return req_id


def _request_id(request: Request) -> str:
    return get_request_id(request)


def wants_sage_error_envelope(request: Request) -> bool:
    """Determine whether the response should use the Sage ErrorEnvelope/RefusedEnvelope.

    True for:
    - `/mcp/v1` and `/mcp/v1/`
    - valid `/api/desktop/v1/*` alias requests rewritten by M2-3's
      `DesktopPathAliasMiddleware`, which sets
      `scope["state"]["original_path_prefix"] = "/api/desktop"`
    - explicit opt-in via `Accept: application/vnd.sage.error+json` or
      `X-Sage-Error-Envelope: 1`
    Direct `/api/v1/*` requests (and pre-rewrite rejected `/api/desktop/*`
    traversal 404s) default to RFC 9457 Problem Details.
    """
    header_opt_in = request.headers.get(SAGE_ERROR_ENVELOPE_HEADER, "").strip().lower()
    if header_opt_in in _TRUTHY:
        return True
    accept = request.headers.get("accept", "").lower()
    if SAGE_ERROR_ACCEPT_MEDIA_TYPE in accept:
        return True
    path = request.url.path
    if path in {"/mcp/v1", "/mcp/v1/"}:
        return True
    return getattr(request.state, "original_path_prefix", None) == "/api/desktop"


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    title: str,
    detail: str,
    reason: str | None = None,
    headers: dict[str, str] | None = None,
    field: str | None = None,
    extensions: dict[str, object] | None = None,
) -> JSONResponse:
    """Dual-track error response (RFC 9457 default; Sage envelope on edge/desktop)."""
    req_id = get_request_id(request)
    merged_headers: dict[str, str] = {"X-Request-Id": req_id}
    if headers:
        merged_headers.update(headers)
    if wants_sage_error_envelope(request):
        if reason is not None:
            merged_headers[SAGE_AUTH_REASON_HEADER] = reason
        payload, out_status = build_sage_error_payload(
            code,
            status=status,
            request_id=req_id,
            field=field,
        )
        return JSONResponse(
            status_code=out_status,
            media_type="application/json",
            content=payload,
            headers=merged_headers,
        )
    content: dict[str, object] = {
        "type": f"/problems/{code.lower()}",
        "title": title,
        "status": status,
        "detail": detail,
        "code": code,
        "request_id": req_id,
    }
    if reason is not None:
        content["reason"] = reason
    if extensions:
        for k, v in extensions.items():
            if k not in {"type", "title", "status", "detail", "code", "request_id"}:
                content[k] = v
    return JSONResponse(
        status_code=status,
        media_type="application/problem+json",
        headers=merged_headers,
        content=content,
    )


class InternalErrorMiddleware:
    """Catch-all 500 boundary that answers RFC 9457 or Sage envelope and does not re-raise.

    Starlette's ServerErrorMiddleware always re-raises after an Exception
    handler produces a response, so the raised exception escapes the ASGI
    server instead of ending the exchange. This middleware sits inside that
    layer and terminates the exchange itself; unhandled exceptions are logged
    and answered with a stable problem+json (or Sage envelope) body. Handlers
    registered on the ExceptionMiddleware (ApiProblem, SQLAlchemyError,
    HTTPException, request validation) still take precedence because they run
    inside this layer.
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
    return problem_response(
        request,
        status=exc.status,
        code=exc.code,
        title=exc.title,
        detail=exc.detail,
        reason=exc.reason,
        headers=exc.headers,
        extensions=exc.extensions,
    )


async def validation_problem_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    req_id = get_request_id(request)
    headers = {"X-Request-Id": req_id}
    if wants_sage_error_envelope(request):
        first_errors = exc.errors()
        field_name: str | None = None
        if first_errors:
            loc = first_errors[0].get("loc")
            if isinstance(loc, (list, tuple)) and loc:
                field_name = ".".join(str(part) for part in loc if part != "body")
        payload, out_status = build_sage_error_payload(
            "REQUEST_VALIDATION_FAILED",
            status=422,
            request_id=req_id,
            field=field_name or None,
        )
        return JSONResponse(
            status_code=out_status,
            media_type="application/json",
            content=payload,
            headers=headers,
        )
    return JSONResponse(
        status_code=422,
        media_type="application/problem+json",
        headers=headers,
        content={
            "type": "/problems/request-validation",
            "title": "Request validation failed",
            "status": 422,
            "detail": "The request body or parameters are invalid.",
            "code": "REQUEST_VALIDATION_FAILED",
            "request_id": req_id,
            "errors": jsonable_encoder(exc.errors()),
        },
    )
