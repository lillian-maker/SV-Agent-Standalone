"""Internal Prometheus /metrics endpoint protected by a dedicated scrape token."""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Request, Response
from fastapi.responses import PlainTextResponse

from app.api.problems import problem_response
from app.observability.metrics import METRICS_REGISTRY, render_metrics
from app.settings import settings

router = APIRouter(tags=["observability"])

METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
METRICS_TOKEN_HEADER = "X-Metrics-Token"


def _extract_scrape_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            candidate = parts[1].strip()
            return candidate or None
        return None
    header_token = request.headers.get(METRICS_TOKEN_HEADER.lower(), "").strip()
    return header_token or None


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(request: Request) -> Response:
    expected_secret = settings.metrics_scrape_token
    expected = expected_secret.get_secret_value().strip() if expected_secret is not None else ""
    if not expected:
        return problem_response(
            request,
            status=403,
            code="ACCESS_GUARD_MISCONFIGURED",
            title="Metrics unavailable",
            detail="Metrics scrape token is not configured.",
        )

    presented = _extract_scrape_token(request)
    if not presented or not hmac.compare_digest(
        presented.encode("utf-8"), expected.encode("utf-8")
    ):
        return problem_response(
            request,
            status=401,
            code="ACCESS_TOKEN_INVALID",
            title="Authentication required",
            detail="Valid metrics scrape token is required.",
        )

    METRICS_REGISTRY.set_paid_calls_enabled(settings.paid_calls_enabled)
    return PlainTextResponse(
        content=render_metrics(),
        status_code=200,
        media_type=METRICS_CONTENT_TYPE,
        headers={"Cache-Control": "no-store"},
    )
