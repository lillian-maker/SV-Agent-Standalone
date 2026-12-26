"""TDD red-phase tests for M3-5 JSON structured logging and authenticated /metrics."""

from __future__ import annotations

import io
import json
import logging

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.main import create_app
from app.observability.logging import (
    JsonLogFormatter,
    bind_log_context,
    clear_log_context,
)
from app.settings import settings


def test_json_logging_outputs_correlation_ids_and_redacts_secrets_and_prompts() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter(service="product-video-workbench-api", component="api"))

    logger = logging.getLogger("test.m35.redaction")
    logger.handlers.clear()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    fake_api_key = "sk-m35-secret-api-key-9876543210"
    fake_bearer = "Bearer eyJhbGciOiJSUzI1NiJ9.m35payload.m35sig"
    fake_presigned = (
        "https://bucket.cos.example.com/clip.mp4"
        "?q-ak=AKIDTESTM35&q-signature=deadbeefcafebabe"
    )
    fake_prompt = "CONFIDENTIAL_USER_PROMPT_SAMPLE_M35"

    bind_log_context(
        request_id="req-m35-001",
        tenant_id="11111111-1111-4111-8111-111111111111",
        project_id="22222222-2222-4222-8222-222222222222",
    )
    try:
        logger.info(
            "outbound call api_key=%s auth=%s url=%s",
            fake_api_key,
            fake_bearer,
            fake_presigned,
            extra={
                "event": "provider_request_debug",
                "prompt": fake_prompt,
                "authorization": fake_bearer,
            },
        )
    finally:
        clear_log_context()

    raw_output = stream.getvalue().strip()
    assert raw_output, "Expected JSON log line"
    lines = raw_output.splitlines()
    parsed_lines = [json.loads(line) for line in lines]

    record = parsed_lines[0]
    assert record["request_id"] == "req-m35-001"
    assert record["tenant_id"] == "11111111-1111-4111-8111-111111111111"
    assert record["project_id"] == "22222222-2222-4222-8222-222222222222"
    assert record["service"] == "product-video-workbench-api"
    assert record["component"] == "api"
    assert record["event"] == "provider_request_debug"

    for forbidden in (
        fake_api_key,
        "m35payload",
        "AKIDTESTM35",
        "deadbeefcafebabe",
        fake_prompt,
    ):
        assert forbidden not in raw_output, f"Sensitive material leaked into JSON log: {forbidden}"


async def test_metrics_endpoint_requires_token_and_exposes_prometheus_format(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scrape_token = "m35-metrics-scrape-token-secret"
    monkeypatch.setattr(settings, "metrics_scrape_token", SecretStr(scrape_token))

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        unauth = await client.get("/metrics")
        assert unauth.status_code in {401, 403}

        wrong = await client.get(
            "/metrics",
            headers={"Authorization": "Bearer wrong-metrics-token"},
        )
        assert wrong.status_code in {401, 403}

        ok = await client.get(
            "/metrics",
            headers={"Authorization": f"Bearer {scrape_token}"},
        )
        assert ok.status_code == 200
        assert ok.headers["content-type"].startswith("text/plain")
        assert "sv_agent_readiness_status" in ok.text
        assert "sv_agent_paid_calls_enabled" in ok.text


async def test_observability_middleware_emits_redacted_json_access_log() -> None:
    import io

    app = create_app()
    fake_tok = "m35-super-secret-query-token"
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(JsonLogFormatter(service="product-video-workbench-api", component="api"))
    uv_logger = logging.getLogger("uvicorn.error")
    old_level = uv_logger.level
    uv_logger.addHandler(handler)
    uv_logger.setLevel(logging.INFO)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                f"/health/live?token={fake_tok}",
                headers={"X-Request-Id": "req-m35-mw-01", "Authorization": f"Bearer {fake_tok}"},
            )
    finally:
        uv_logger.removeHandler(handler)
        uv_logger.setLevel(old_level)
    assert resp.status_code == 200
    matching = [
        json.loads(line)
        for line in buf.getvalue().splitlines()
        if line.strip() and json.loads(line).get("event") == "http_request_completed"
    ]
    assert len(matching) >= 1
    entry = matching[-1]
    assert entry["request_id"] == "req-m35-mw-01"
    assert entry["status_code"] == 200
    serialized = json.dumps(entry)
    assert fake_tok not in serialized
