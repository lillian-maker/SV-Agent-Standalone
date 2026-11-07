import json
from typing import Any

import httpx
import pytest

from app.adapters.providers.tokenhub_text import TokenHubTextProvider
from app.ports.text_provider import (
    TextBudgetExceeded,
    TextGenerationRequest,
    TextOutputInvalid,
    TextProviderRateLimited,
    TextProviderUnavailable,
)


def _provider(handler: Any) -> TokenHubTextProvider:
    return TokenHubTextProvider(
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        base_url="https://tokenhub.example/v1",
        api_key="test-secret",
    )


def _request() -> TextGenerationRequest:
    return TextGenerationRequest(
        model="gpt-5.5",
        system_prompt="Return JSON.",
        user_prompt="Write a strategy.",
        json_schema={
            "type": "object",
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
            "additionalProperties": False,
        },
    )


async def test_text_provider_sends_strict_json_and_parses_content() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"summary":"ok"}'}}],
                "usage": {"total_tokens": 42},
            },
        )

    result = await _provider(handler).generate(_request())

    assert captured["body"]["model"] == "gpt-5.5"
    assert captured["body"]["response_format"]["json_schema"]["strict"] is True
    assert result.content == '{"summary":"ok"}'
    assert result.usage == {"total_tokens": 42}


async def test_text_provider_sends_multimodal_content_for_keyframes() -> None:
    captured: dict[str, Any] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"summary":"ok"}'}}]},
        )

    request = _request().model_copy(
        update={"image_data_uris": ("data:image/jpeg;base64,abc",)}
    )
    await _provider(handler).generate(request)

    user_content = captured["body"]["messages"][1]["content"]
    assert user_content[0] == {"type": "text", "text": "Write a strategy."}
    assert user_content[1] == {
        "type": "image_url",
        "image_url": {"url": "data:image/jpeg;base64,abc"},
    }


async def test_text_provider_strips_a_markdown_fence() -> None:
    provider = _provider(
        lambda _request: httpx.Response(
            200,
            json={"choices": [{"message": {"content": '```json\n{"summary":"ok"}\n```'}}]},
        )
    )

    result = await provider.generate(_request())

    assert result.content == '{"summary":"ok"}'


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (402, TextBudgetExceeded),
        (429, TextProviderRateLimited),
        (500, TextProviderUnavailable),
    ],
)
async def test_text_errors_are_mapped(status_code: int, expected: type[Exception]) -> None:
    provider = _provider(
        lambda _request: httpx.Response(status_code, json={"error": {"message": "nope"}})
    )

    with pytest.raises(expected):
        await provider.generate(_request())


async def test_empty_content_is_invalid() -> None:
    provider = _provider(
        lambda _request: httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})
    )

    with pytest.raises(TextOutputInvalid):
        await provider.generate(_request())
