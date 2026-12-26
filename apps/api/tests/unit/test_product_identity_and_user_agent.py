from __future__ import annotations

import json

import httpx
import pytest

from app.adapters.providers.tencent_cloud import (
    TencentCloudCredentials,
    tencent_cloud_headers,
)
from app.adapters.providers.tokenhub_text import TokenHubTextProvider
from app.adapters.providers.tokenhub_video import TokenHubVideoProvider
from app.domain.common.product_identity import load_product_identity
from app.main import create_app
from app.ports.text_provider import TextGenerationRequest
from app.ports.video_provider import VideoGenerationRequest
from app.settings import settings


def test_product_identity_drives_app_name_openapi_and_default_ua() -> None:
    identity = load_product_identity()
    assert identity.display_name_zh == "商品短视频工作台"
    assert identity.display_name_en == "Product Video Workbench"
    assert identity.slug == "product-video-workbench"
    assert settings.app_name == "Product Video Workbench API"
    assert settings.provider_user_agent == "product-video-workbench/0.1.0"

    schema = create_app().openapi()
    assert schema["info"]["title"] == "Product Video Workbench API"
    assert not any("/sv-agent/" in path for path in schema["paths"])
    assert "/api/v1/tasks" in schema["paths"]


def test_tencent_cloud_headers_use_configured_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "provider_user_agent", "custom-workbench/2.3.4")
    headers = tencent_cloud_headers(
        credentials=TencentCloudCredentials(secret_id="sid", secret_key="skey"),
        service="mps",
        host="mps.tencentcloudapi.com",
        action="DescribeTaskDetail",
        payload=b"{}",
        version="2019-06-12",
        timestamp=1_700_000_000,
    )
    assert headers["User-Agent"] == "custom-workbench/2.3.4"
    assert "Magpie" not in headers["User-Agent"]


async def test_tokenhub_text_provider_uses_configured_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["ua"] = request.headers["user-agent"]
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps({"ok": True})}}],
            },
        )

    monkeypatch.setattr(settings, "provider_user_agent", "neutral-text/1.2.3")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TokenHubTextProvider(
            client=client,
            base_url="https://tokenhub.example/v1",
            api_key="test-key",
        )
        await provider.generate(
            TextGenerationRequest(
                model="test-model",
                system_prompt="sys",
                user_prompt="hi",
            )
        )
    assert captured["ua"] == "neutral-text/1.2.3"


async def test_tokenhub_video_provider_uses_configured_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["ua"] = request.headers["user-agent"]
        return httpx.Response(200, json={"code": 0, "message": "SUCCEED", "data": {"id": "kling-1"}})

    monkeypatch.setattr(settings, "provider_user_agent", "neutral-video/4.5.6")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = TokenHubVideoProvider(
            client=client,
            base_url="https://tokenhub.example/v1",
            api_key="test-key",
        )
        await provider.submit(
            VideoGenerationRequest(
                model="kling-video-v3",
                prompt="product shot",
                duration_seconds=5,
                resolution="1080p",
                aspect_ratio="9:16",
                idempotency_key="idem-ua-test",
            )
        )
    assert captured["ua"] == "neutral-video/4.5.6"
