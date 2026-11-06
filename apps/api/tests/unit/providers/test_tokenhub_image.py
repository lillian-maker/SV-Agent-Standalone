import json
from typing import Any

import httpx
import pytest

from app.adapters.providers.tokenhub_image import TokenHubImageProvider
from app.ports.image_provider import (
    ImageBudgetExceeded,
    ImageGenerationRequest,
    ImageInputUnsupported,
    ImageOutputInvalid,
    ImageProviderRateLimited,
    ImageProviderUnavailable,
)


def _provider(handler: Any) -> TokenHubImageProvider:
    return TokenHubImageProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
    )


def _request() -> ImageGenerationRequest:
    return ImageGenerationRequest(
        model="hy-image-v3.5-preview",
        prompt="A white baby bottle on a kitchen counter.",
        size="1024x1024",
        n=1,
        response_format="b64_json",
    )


async def test_image_generation_parses_base64_and_sends_openai_payload() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "b64_json": "aGVsbG8=",
                        "revised_prompt": "A cleaner prompt",
                    }
                ],
                "usage": {"total_tokens": 15000},
            },
        )

    result = await _provider(handler).generate(_request())

    assert captured["path"] == "/v1/images/generations"
    assert captured["body"]["model"] == "hy-image-v3.5-preview"
    assert captured["body"]["response_format"] == "b64_json"
    assert result.images[0].b64_json == "aGVsbG8="
    assert result.images[0].revised_prompt == "A cleaner prompt"
    assert result.usage == {"total_tokens": 15000}


async def test_image_generation_parses_url_response() -> None:
    provider = _provider(
        lambda _request: httpx.Response(200, json={"data": [{"url": "https://cdn.test/image.png"}]})
    )

    result = await provider.generate(_request().model_copy(update={"response_format": "url"}))

    assert result.images[0].url == "https://cdn.test/image.png"


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (402, ImageBudgetExceeded),
        (429, ImageProviderRateLimited),
        (400, ImageInputUnsupported),
        (500, ImageProviderUnavailable),
    ],
)
async def test_image_errors_are_mapped(status_code: int, expected: type[Exception]) -> None:
    provider = _provider(
        lambda _request: httpx.Response(status_code, json={"error": {"message": "nope"}})
    )

    with pytest.raises(expected):
        await provider.generate(_request())


async def test_empty_image_data_is_invalid() -> None:
    provider = _provider(lambda _request: httpx.Response(200, json={"data": []}))

    with pytest.raises(ImageOutputInvalid):
        await provider.generate(_request())
